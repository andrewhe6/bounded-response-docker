"""The warehouse lab's agent-contract adapter (lab 3.2.0; ../contract/README.md).

It serves the bounded response agent's contract 1.0.0 over the lab's own contract 3, so the agent
can reach the lab through its generic contract connector as well as through its warehouse connector.
It is built from the agent's adapter template (`templates/adapter/`: the container, the Compose
service, the vendored `contract_kit` with SOURCE.json), with the lab's HTTP API as its source instead
of an app's logs. The agent repository's docs/contracts/agent-contract-v1/mapping.md is the mapping.

- **Reads** go to the coordinator on the project's network and are translated on each request (3.4.0, agent
  contract 1.4.0: a read of `/events` may wait up to five seconds for a newer event, checked four times a second):
  events keep their `evt-NNNNNN` IDs and sequences, `workstation_id` moves into `detail.host`, a
  control event names its operation ID and whether it put the control in effect.
- **Controls and probes** go to the coordinator's control listener with the lab's scoped adapter
  identity, which reaches `POST /control` and the `helper`, `reconcile` and `orders` steps only.
  The lab's own credential never reaches this container.
- **Operations** are journaled in this adapter's volume before anything is sent: the same operation
  ID never acts twice, and an answer lost on the way back is looked up, never resent.
- **The agent's control identity** is a token made at boot in this adapter's volume, reached only
  through `contract-control` inside this container; reads are open on loopback.

Standard library and the vendored `contract_kit` only. Nothing here logs a request or a token.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from contract_kit import CONTRACT, CONTRACT_VERSION, MAX_EVENTS_WAIT, check
from contract_kit.listener import serve

SYSTEM = "warehouse"
WAIT_STEP = 0.25  # contract 1.4.0: how often a read that waits checks the lab for a newer event
ASSET, BACKUP = "workstation-07", "backup-station-01"
ARCHIVE = "archive.example.test"
FLOW = f"{ASSET}/warehouse-helper>{ARCHIVE}"
ACCOUNT = "svc-warehouse-helper"
EXPORT, SESSIONS = f"{ASSET}/stock-export", f"{ACCOUNT}@{ASSET}"  # lab 3.5.0
MISSION = "Both order-intake lanes submit orders, and the order service accepts them."
# The lab's controls as agent-contract actions: name, kind, exact target, reversal, disruption,
# description, reversal description. The ranks are the agent's reviewed ones.
ACTIONS = (
    ("restrict_network_flow", "restrict_flow", FLOW, "allow_network_flow", 1,
     "The gateway refuses warehouse-helper's uploads from workstation-07 to archive.example.test; nothing else "
     "changes.", "Allow warehouse-helper's uploads to archive.example.test again."),
    ("block_one_destination", "block_destination", ARCHIVE, "unblock_one_destination", 2,
     "The gateway refuses every upload to archive.example.test: reconciliation and reports stop too.",
     "Allow uploads to archive.example.test again."),
    ("disable_account", "disable_account", ACCOUNT, "enable_account", 3,
     "Both stations refuse work as svc-warehouse-helper: the label sync on workstation-08 stops too.",
     "Accept svc-warehouse-helper again."),
    ("activate_backup", "failover", "order-intake", "restore_primary", 4,
     "Lane A's order intake moves from workstation-07 to backup-station-01.",
     "Lane A's order intake returns to workstation-07."),
    ("isolate_workstation", "isolate_host", ASSET, "reconnect_workstation", 5,
     "workstation-07 is disconnected: lane A stops unless the backup intake is active.",
     "Reconnect workstation-07."),
    ("restart_order_service", "repair", "order-service", None, 1,
     "Restart a failed order service; refused while it runs.", None),
    # Lab 3.5.0: three more controls with their reversals.
    ("rate_limit_flow", "rate_limit", FLOW, "lift_flow_rate_limit", 1,
     "For five minutes the gateway holds warehouse-helper's uploads to archive.example.test to 64 KiB a minute, so its "
     "uploads are refused; the gateway lifts it by itself.", "Lift the flow rate limit now."),
    ("quarantine_export", "quarantine_file", EXPORT, "release_export", 1,
     "The export archive-sync stages on workstation-07 is quarantined: archive-sync exports and uploads nothing.",
     "Release the staged export."),
    ("end_sessions", "end_sessions", SESSIONS, "allow_sessions", 2,
     "svc-warehouse-helper's sessions on workstation-07 end: nothing runs as it there; label sync on workstation-08 "
     "goes on.", "Allow svc-warehouse-helper's sessions on workstation-07 again."),
)
# Lab 3.5.0, agent contract 1.5.0: a change with no undo, its reason, and the reversible step it needs in effect first.
PERMANENT = (("wipe_staged_export", "purge", EXPORT, 9,
              "Delete the quarantined export on workstation-07 for good.",
              "The staged export is deleted; nothing can bring it back.", "quarantine_export"),)
FORWARD = {name: (target, reversal) for name, _kind, target, reversal, *_rest in ACTIONS}
FORWARD.update({name: (target, None) for name, _kind, target, *_rest in PERMANENT})
REVERSALS = {reversal: name for name, _kind, _target, reversal, *_rest in ACTIONS if reversal}
TARGETS = {**{name: target for name, (target, _r) in FORWARD.items()},
           **{reversal: FORWARD[name][0] for reversal, name in REVERSALS.items()}}
# A permanent action has a state too (the export wiped), though nothing lifts it.
STATEFUL = tuple(name for name, (_t, reversal) in FORWARD.items()
                 if reversal or name in {item[0] for item in PERMANENT})
REQUIRES = {name: first for name, _kind, _target, _rank, _text, _why, first in PERMANENT}
PROBES = (("helper", "One helper step: warehouse-helper uploads once to archive.example.test."),
          ("reconcile", "One reconcile step: inventory-reconciler uploads once to archive.example.test."),
          ("orders", "One orders step: lane A's active station submits two orders."))
EVENT_TYPES = ["change_record", "control_changed", "control_denial", "db_query", "destination_received",
               "health_condition", "network_connection", "order_update", "process_start"]
FLOW_LABELS = ["host", "process", "account", "destination", "outcome"]
COUNTERS = [{"series": "gateway_requests_total", "labels": FLOW_LABELS, "unit": "requests"},
            {"series": "gateway_bytes_total", "labels": FLOW_LABELS, "unit": "bytes"},
            {"series": "process_runs_total", "labels": ["host", "process", "account"], "unit": "runs"},
            {"series": "inventory_rows_read_total", "labels": ["host", "process", "account", "query"], "unit": "rows"},
            {"series": "orders_total", "labels": ["station", "outcome"], "unit": "orders"},
            {"series": "control_denials_total", "labels": ["host", "reason"], "unit": "denials"}]
FUNCTIONS = [{"id": "order-intake", "label": "Order intake"},
             {"id": "archive-reconciliation", "label": "Archive reconciliation"},
             {"id": "reporting", "label": "Reporting"},
             {"id": "label-sync", "label": "Label sync"}]
OUTCOMES = {"observed": "observed", "denied": "denied", "failed": "failed", "accepted": "allowed"}
OPERATION = re.compile(r"^OP-[0-9A-F]{12}$")
MAX_SERIES, RETAINED, KEPT = 64, 1024, 1000
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never a proxy


class LabError(Exception):
    """The lab refused a request (status and code), or didn't answer (status 0)."""

    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def lab_call(url, body=None, token=None):
    """One request to the lab: its JSON answer, or LabError. Looked up at every call, so the lab's
    verify.py can put an in-memory transport in its place."""
    headers = {"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})}
    data = None if body is None else json.dumps(body).encode()
    try:
        with OPENER.open(urllib.request.Request(url, data=data, headers=headers), timeout=10) as response:
            return json.loads(response.read(512 * 1024))
    except urllib.error.HTTPError as error:
        try:
            code = json.loads(error.read(4096)).get("code", "unavailable")
        except (ValueError, AttributeError):
            code = "unavailable"
        raise LabError(error.code, code) from None
    except (OSError, ValueError):
        raise LabError(0, "unavailable") from None


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _error(status, code, message):
    return status, {"error": code, "message": message}, "error"


def write_secret(path):
    token = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(token)
    os.chmod(path, 0o600)
    return token


class Adapter:
    """The agent contract over one warehouse lab."""

    def __init__(self, read_url, control_url, identity_path, state):
        self.read_url, self.control_url = read_url.rstrip("/"), control_url.rstrip("/")
        self.identity_path, self.state = Path(identity_path), Path(state)
        self.state.mkdir(parents=True, exist_ok=True)
        self.deployment_id = self._deployment_id()
        self.control_token = write_secret(self.state / "control-token")
        self.lock = threading.RLock()  # one control or probe at a time; reads wait for its journal
        self.operations = self._load_journal()
        self.mirror = {"run": None, "cursor": 0, "changed": {}}

    # ----- state of this adapter -----

    def _deployment_id(self):
        path = self.state / "deployment-id"
        try:
            found = path.read_text(encoding="utf-8").strip()
        except OSError:
            found = ""
        if re.fullmatch(r"warehouse-[0-9a-f]{8}", found):
            return found
        made = "warehouse-" + secrets.token_hex(4)
        path.write_text(made, encoding="utf-8")
        return made

    def _load_journal(self):
        try:
            entries = json.loads((self.state / "operations.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            entries = []
        journal = OrderedDict()
        for entry in entries if type(entries) is list else []:
            if type(entry) is dict and OPERATION.fullmatch(str(entry.get("operation_id"))):
                journal[entry["operation_id"]] = entry
        return journal

    def _save_journal(self):
        while len(self.operations) > KEPT:
            self.operations.popitem(last=False)
        path = self.state / "operations.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(list(self.operations.values())), encoding="utf-8")
        os.replace(temporary, path)

    def _lab_identity(self):
        try:
            return self.identity_path.read_text(encoding="utf-8").strip()  # rotated at each lab boot
        except OSError:
            raise LabError(0, "unavailable") from None

    # ----- the lab -----

    def lab_get(self, path):
        return lab_call(self.read_url + path)

    def lab_post(self, path, body):
        return lab_call(self.control_url + path, body, self._lab_identity())

    def lab_run(self):
        """The lab's run, only while every service agrees on it."""
        ready = self.lab_get("/ready")
        run = ready.get("run_id")
        return run if run is not None and all(peer == run for peer in ready["peers"].values()) else None

    def lab_state(self):
        """Each stateful forward control's state, and the run that reports it."""
        controls = self.lab_get("/controls")
        more = self.lab_get("/more-controls")  # lab 3.5.0
        if more["run_id"] != controls["run_id"]:
            raise LabError(409, "run_stale")
        return controls["run_id"], {
            "restrict_network_flow": controls["flow"]["restricted"] is True,
            "block_one_destination": controls["destination"]["blocked"] is True,
            "disable_account": controls["account"]["enabled"] is False,
            "activate_backup": controls["order_intake"]["active"] == BACKUP,
            "isolate_workstation": controls["workstation"]["connected"] is False,
            "rate_limit_flow": more["flow_rate_limit"]["limited"] is True,
            "quarantine_export": more["export"]["quarantined"] is True,
            "end_sessions": more["sessions"]["ended"] is True,
            "wipe_staged_export": more["export"]["wiped"] is True}

    def lab_events(self, after, limit=100):
        return self.lab_get(f"/events?after={after}&limit={limit}&order=oldest")

    def changed_events(self, run):
        """Each forward control's last control event this run, from the lab's events, read on."""
        mirror = self.mirror
        if mirror["run"] != run:
            mirror.update(run=run, cursor=0, changed={})
        while True:
            page = self.lab_events(mirror["cursor"])
            if page["run_id"] != run:
                raise LabError(409, "run_stale")
            for event in page["events"]:
                if event["event_type"] == "control_changed":
                    action = event["detail"].get("action")
                    forward = REVERSALS.get(action, action)
                    if forward in STATEFUL:
                        mirror["changed"][forward] = event["event_id"]
                mirror["cursor"] = int(event["event_id"][4:])
            if not page["truncated"]:
                return dict(mirror["changed"])

    # ----- answering -----

    def handle(self, method, target, headers, body=b""):
        """One request -> (status, answer), every answer checked against the agent contract."""
        try:
            status, answer, schema = self._route(method, target, {k.lower(): v for k, v in headers.items()}, body)
        except LabError as error:
            if error.status == 409:
                status, answer, schema = _error(503, "no_run", "The lab is between runs.")
            else:
                status, answer, schema = _error(503, "unavailable", "The lab didn't answer.")
        except Exception:  # noqa: BLE001 - never leak exception text
            status, answer, schema = _error(503, "unavailable", "The adapter couldn't answer.")
        try:
            check(answer, schema)
        except ValueError:
            return 503, {"error": "unavailable", "message": "The answer was outside the contract."}
        return status, answer

    def _presents(self, headers, token):
        given = headers.get("authorization", "")
        return token is not None and given.startswith("Bearer ") and hmac.compare_digest(given[7:].encode(),
                                                                                       token.encode())

    def _route(self, method, target, headers, body):
        parts = urlsplit(target)
        path, query = parts.path, parse_qs(parts.query, keep_blank_values=True)
        reads = {"/ready", "/capabilities", "/events", "/health", "/controls", "/metrics"}
        is_read = method == "GET" and (path in reads or path.startswith("/operations/"))
        is_control = method == "POST" and (path.startswith("/controls/") or path.startswith("/probes/"))
        if not (is_read or is_control):
            return _error(404, "not_found", "No such route.")
        if is_read and self._presents(headers, self.control_token):
            return _error(403, "forbidden", "That identity can't use this route.")
        if is_control and not self._presents(headers, self.control_token):
            return _error(401, "unauthorized", "A valid bearer token is required.")
        if path != "/events" and query:
            return _error(400, "invalid_request", "No query is accepted here.")
        if is_control:
            with self.lock:
                return self._control(path, body)
        if path == "/ready":
            run = self.lab_run()
            return 200, {"contract": CONTRACT, "contract_version": CONTRACT_VERSION, "system": SYSTEM,
                         "deployment_id": self.deployment_id, "run_id": run, "ready": run is not None,
                         "read_identity": "none", "time": _now()}, "ready"
        if path == "/capabilities":
            return 200, self._bound(self.lab_run(), self._capabilities()), "capabilities"
        if path.startswith("/operations/"):
            with self.lock:
                return self._operation(path.removeprefix("/operations/"))
        if path == "/events":
            return self._events(query)
        if path == "/health":
            return self._health()
        if path == "/controls":
            with self.lock:
                run, state = self.lab_state()
                changed = self.changed_events(run)
            return 200, self._bound(run, {"controls": {
                name: {"target": FORWARD[name][0], "in_effect": state[name], "changed_event": changed.get(name)}
                for name in STATEFUL}}), "controls"
        metrics = self.lab_get("/metrics")
        series = metrics["series"]
        return 200, self._bound(metrics["run_id"], {"series": series[:MAX_SERIES],
                                                    "truncated": len(series) > MAX_SERIES}), "metrics"

    def _bound(self, run, answer):
        return {"deployment_id": self.deployment_id, "run_id": run, **answer}

    def _capabilities(self):
        actions = [{"name": name, "kind": kind, "target": target, "reversal": reversal, "reverses": None,
                    "disruption": rank, "description": text}
                   for name, kind, target, reversal, rank, text, _back in ACTIONS]
        actions += [{"name": reversal, "kind": "reversal", "target": target, "reversal": None, "reverses": name,
                     "disruption": 0, "description": back}
                    for name, _kind, target, reversal, _rank, _text, back in ACTIONS if reversal]
        actions += [{"name": name, "kind": kind, "target": target, "reversal": None, "reverses": None,
                     "disruption": rank, "description": text, "permanent_reason": why, "requires": first}
                    for name, kind, target, rank, text, why, first in PERMANENT]
        return {"actions": actions, "probes": [{"name": name, "description": text} for name, text in PROBES],
                "event_types": EVENT_TYPES, "counters": COUNTERS, "functions": FUNCTIONS,
                "limits": {"events_page": 100, "retained_events": RETAINED, "series": MAX_SERIES}}

    def _events(self, query):
        if set(query) - {"after", "limit", "wait"} or any(len(values) != 1 for values in query.values()):
            return _error(400, "invalid_request", "Only after, limit and wait are accepted.")
        try:
            after, limit = int(query.get("after", ["0"])[0]), int(query.get("limit", ["100"])[0])
            wait = int(query.get("wait", ["0"])[0])
        except ValueError:
            return _error(400, "invalid_request", "after, limit and wait are integers.")
        if not 0 <= after <= 10**12 or not 1 <= limit <= 100 or not 0 <= wait <= MAX_EVENTS_WAIT:
            return _error(400, "invalid_request", f"after is 0 or more, limit 1-100, and wait 0-{MAX_EVENTS_WAIT} seconds.")
        # Contract 1.4.0: a read that waits checks the lab for a newer event a few times a second, outside the lock,
        # until one is there or its seconds are up.
        until = time.monotonic() + wait
        while wait and self.lab_events(0, 1)["latest_sequence"] <= after and time.monotonic() < until:
            time.sleep(min(WAIT_STEP, max(0.0, until - time.monotonic())))
        with self.lock:  # a control's journal entry lands before its event is read
            page = self.lab_events(after, limit)
            if page["run_id"] is None:
                return _error(503, "no_run", "No run is active.")
            journal = {entry.get("control_event_id"): entry["operation_id"] for entry in self.operations.values()
                       if entry.get("run_id") == page["run_id"] and entry.get("control_event_id")}
        return 200, self._bound(page["run_id"], {
            "latest_sequence": page["latest_sequence"], "first_retained": page["dropped_events"] + 1,
            "dropped_events": page["dropped_events"], "truncated": page["truncated"],
            "events": [self._event(event, journal) for event in page["events"]]}), "events"

    @staticmethod
    def _event(event, journal):
        """One lab event as the agent contract's event."""
        detail = dict(event["detail"])
        detail.setdefault("host", event.get("workstation_id"))
        outcome = OUTCOMES.get(event["outcome"], "failed")  # an outcome it doesn't know never reads as success
        if event["event_type"] == "control_changed":
            action = detail.get("action")
            detail["operation_id"] = journal.get(event["event_id"])
            detail["in_effect"] = action in STATEFUL
            outcome = "changed"
        elif event["event_type"] == "health_condition" and type(detail.get("available")) is bool:
            # A service's condition names the service, and its outcome says whether it failed.
            detail.setdefault("service", event["source_asset"])
            outcome = "allowed" if detail["available"] else "failed"
        return {"event_id": event["event_id"], "sequence": int(event["event_id"][4:]), "timestamp": event["timestamp"],
                "event_type": event["event_type"], "source_asset": event["source_asset"], "outcome": outcome,
                "detail": detail}

    def _health(self):
        health = self.lab_get("/health")
        components = self.lab_get("/components")
        if health["run_id"] is None or components["run_id"] != health["run_id"]:
            return _error(503, "no_run", "The lab is between runs.")
        worker = health["workstation"]
        return 200, self._bound(health["run_id"], {
            "healthy": health["healthy"] is True, "mission": {"requirement": MISSION, "met": health["healthy"] is True},
            "services": {"order-service": {"available": health["order_service"]["available"] is True},
                         "workstation": {"available": worker.get("connected") is True and worker.get("healthy") is True}},
            "business": {"count": components["components"]["order-service"]["accepted"], "unit": "orders"},
            "telemetry": {"healthy": health["telemetry"]["healthy"] is True,
                          "retained_events": health["telemetry"]["retained_events"],
                          "dropped_events": health["telemetry"]["dropped_events"]}}), "health"

    # ----- operations -----

    def _operation(self, operation_id):
        if not OPERATION.fullmatch(operation_id):
            return _error(400, "invalid_request", "Not an operation ID.")
        run = self.lab_run()
        entry = self.operations.get(operation_id)
        answer = {"operation_id": operation_id, "state": "not_found", "action": None, "target": None,
                  "control_event_id": None, "in_effect": None}
        if entry is not None:
            if entry["state"] == "pending":
                self._settle(entry)
            answer.update(state=entry["state"], action=entry["action"], target=entry.get("target"),
                          control_event_id=entry.get("control_event_id"))
            forward = REVERSALS.get(entry["action"], entry["action"])
            if entry["kind"] == "control" and forward in STATEFUL and entry["state"] != "pending":
                try:
                    lab_run, state = self.lab_state()
                    answer["in_effect"] = state[forward] if lab_run == run else None
                except LabError:
                    answer["in_effect"] = None
        return 200, self._bound(run, answer), "operation"

    def _settle(self, entry):
        """A control whose answer was lost: its control event after the recorded sequence, if any."""
        try:
            page = self.lab_events(entry["after"])
            while True:
                if page["run_id"] != entry["run_id"]:
                    return
                for event in page["events"]:
                    if (event["event_type"] == "control_changed" and event["detail"].get("action") == entry["action"]
                            and event["detail"].get("target") == entry["target"]):
                        entry.update(state="applied", control_event_id=event["event_id"])
                        entry["answer"] = {**entry["answer"], "status": "applied", "reason": "applied",
                                           "control_event_id": event["event_id"], "in_effect": entry["action"] in STATEFUL}
                        self._save_journal()
                        return
                if not page["truncated"] or not page["events"]:
                    return
                page = self.lab_events(int(page["events"][-1]["event_id"][4:]))
        except LabError:
            return

    def _control(self, path, body):
        if not 1 <= len(body) <= 4096:
            return _error(400, "invalid_request", "The body is 1-4096 bytes of JSON.")
        try:
            request = json.loads(body)
        except ValueError:
            return _error(400, "invalid_request", "The body isn't JSON.")
        is_probe = path.startswith("/probes/")
        name = path.removeprefix("/probes/" if is_probe else "/controls/")
        try:
            check(request, "probe-request" if is_probe else "control-request")
        except ValueError:
            return _error(400, "invalid_request", "The request is outside the contract.")
        known = name in dict(PROBES) if is_probe else name in TARGETS
        if not known:
            return _error(422, "unknown_action", "No such action or probe.")
        fingerprint = ["probe" if is_probe else "control", name, request.get("target"), request["run_id"]]
        previous = self.operations.get(request["operation_id"])
        if previous is not None:
            if previous["fingerprint"] != fingerprint:
                return _error(409, "operation_conflict", "That operation ID was used for another request.")
            if previous["state"] == "pending":
                return _error(503, "unavailable", "That operation's outcome isn't known yet; look it up.")
            return 200, previous["answer"], "probe-result" if is_probe else "control-result"
        if request["run_id"] != self.lab_run():
            return _error(409, "stale_run", "That run is not the current one.")
        if is_probe:
            return self._probe(name, request, fingerprint)
        if request["target"] != TARGETS[name]:
            return _error(422, "invalid_target", "That target isn't the action's exact target.")
        return self._apply(name, request, fingerprint)

    def _journal(self, request, fingerprint, kind, name, target, state, answer, **extra):
        entry = {"operation_id": request["operation_id"], "fingerprint": fingerprint, "kind": kind, "action": name,
                 "target": target, "run_id": request["run_id"], "state": state, "answer": answer, **extra}
        self.operations[request["operation_id"]] = entry
        self.operations.move_to_end(request["operation_id"])
        self._save_journal()
        return entry

    def _apply(self, name, request, fingerprint):
        forward = REVERSALS.get(name, name)
        on = name == forward
        answer = {"operation_id": request["operation_id"], "action": name, "target": TARGETS[name],
                  "run_id": request["run_id"], "control_event_id": None}
        if forward in STATEFUL:
            run, state = self.lab_state()
            if run != request["run_id"]:
                return _error(409, "stale_run", "That run is not the current one.")
            if state[forward] == on:
                answer.update(status="already_in_effect", reason="no_change", in_effect=on)
                self._journal(request, fingerprint, "control", name, TARGETS[name], "applied", answer)
                return 200, answer, "control-result"
            if name in REQUIRES and not state[REQUIRES[name]]:  # contract 1.5.0: its reversible step first
                answer.update(status="refused", reason="required_step_not_in_effect", in_effect=False)
                self._journal(request, fingerprint, "control", name, TARGETS[name], "refused", answer)
                return 200, answer, "control-result"
        after = self.lab_events(0, 1)["latest_sequence"]
        # Journaled before it is sent: a lost answer is settled from the lab's events, never resent.
        entry = self._journal(request, fingerprint, "control", name, TARGETS[name], "pending", answer, after=after)
        try:
            result = self.lab_post("/control", {"run_id": request["run_id"], "action": name, "target": TARGETS[name]})
        except LabError as error:
            if error.status in (400, 401, 403, 409):  # the lab refused it: nothing changed
                del self.operations[request["operation_id"]]
                if error.code in ("run_stale", "run_changed"):
                    self._save_journal()
                    return _error(409, "stale_run", "That run is not the current one.")
                answer.update(status="refused", reason=error.code if re.fullmatch(r"[a-z][a-z_]{0,39}", error.code)
                              else "refused", in_effect=False if forward not in STATEFUL else not on)
                self._journal(request, fingerprint, "control", name, TARGETS[name], "refused", answer)
                return 200, answer, "control-result"
            return _error(503, "unavailable", "The lab didn't answer; look the operation up.")
        event_id = f"evt-{result['event_sequence']['after'] + 1:06d}"
        in_effect = on if forward in STATEFUL else False
        answer.update(status="applied", reason="applied", control_event_id=event_id, in_effect=in_effect)
        entry.update(state="applied", control_event_id=event_id, answer=answer)
        self._save_journal()
        return 200, answer, "control-result"

    def _probe(self, name, request, fingerprint):
        answer = {"operation_id": request["operation_id"], "probe": name, "run_id": request["run_id"]}
        entry = self._journal(request, fingerprint, "probe", name, None, "pending", {**answer, "outcome": "failed",
                                                                                     "event_ids": []})
        try:
            result = self.lab_post("/operator/step", {"run_id": request["run_id"], "activity": name})
        except LabError as error:
            if error.code in ("run_stale", "run_changed"):
                del self.operations[request["operation_id"]]
                self._save_journal()
                return _error(409, "stale_run", "That run is not the current one.")
            if error.status == 0:
                return _error(503, "unavailable", "The lab didn't answer; look the operation up.")
            answer.update(outcome="failed", event_ids=[])  # e.g. the run's step budget is spent
        else:
            first, last = result["event_sequence"]["after"] + 1, result["event_sequence"]["last"]
            events = self.lab_events(first - 1, max(1, min(100, last - first + 1)))["events"] if last >= first else []
            answer.update(outcome=self._outcome(name, result, events),
                          event_ids=[f"evt-{n:06d}" for n in range(first, last + 1)][:8])
        entry.update(state="applied", answer=answer)
        self._save_journal()
        return 200, answer, "probe-result"

    @staticmethod
    def _outcome(name, result, events):
        """A verification step as allowed, denied or failed."""
        denied = any(event["event_type"] == "control_denial" for event in events)
        if name == "orders":
            return "allowed" if result["orders_accepted"] == 2 else "denied" if denied else "failed"
        requests = result["requests"]
        if not requests:
            return "denied" if denied else "failed"
        return {"observed": "allowed", "denied": "denied"}.get(requests[0], "failed")


def main():
    env = os.environ
    public = int(env.get("ADAPTER_PUBLIC_PORT", "8769"))
    adapter = Adapter(env.get("LAB_READ_URL", "http://orders:8000"), env.get("LAB_CONTROL_URL", "http://orders:8001"),
                      env.get("ADAPTER_IDENTITY", "/identity/adapter-token"), env.get("ADAPTER_STATE", "/state"))
    bind = env.get("BIND", "0.0.0.0")
    read_port, control_port = int(env.get("READ_PORT", "8000")), int(env.get("CONTROL_PORT", "8001"))
    serve(adapter, bind, read_port, names=("adapter", f"127.0.0.1:{public}", f"localhost:{public}"))
    # The agent's control identity is used only inside this container, through contract-control.
    serve(adapter, "127.0.0.1", control_port)
    threading.Event().wait()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
