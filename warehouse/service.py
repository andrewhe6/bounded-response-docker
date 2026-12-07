"""Bounded warehouse lab. No shell execution, arbitrary URL forwarding, or agent logic."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DESTINATION = "archive.example.test"
DROP = "drop.example.test"  # 3.0.0: a second external destination
ASSET = "workstation-07"
LANE_B = "workstation-08"  # 3.0.0: order-intake lane B, and label sync
# One flow through the gateway: the helper process on the workstation to the archive.
FLOW = ASSET + "/warehouse-helper>" + DESTINATION
ACCOUNT = "svc-warehouse-helper"
INTAKE = "order-intake"
# 3.5.0: what three more controls act on: the export archive-sync stages on workstation-07 before it uploads it,
# and the helper account's sessions on workstation-07 (label sync on workstation-08 keeps its own).
EXPORT = ASSET + "/stock-export"
SESSIONS = ACCOUNT + "@" + ASSET
# 3.5.0: a flow rate limit holds warehouse-helper's archive uploads to RATE_LIMIT_BYTES a minute (its usual
# 256 KiB upload never fits), and the gateway lifts it by itself after RATE_LIMIT_SECONDS (300 at most).
RATE_LIMIT_BYTES = 65536
RATE_LIMIT_SECONDS = max(1, min(300, int(os.getenv("RATE_LIMIT_SECONDS", "300"))))
BACKUP = "backup-station-01"
# The API version in contract/README.md. Only the coordinator's /ready reports it.
CONTRACT_VERSION = "3.5.0"
# A run's capacity (3.0.0): retained events, steps, and itemized orders the service accepts.
RETENTION, STEP_BUDGET, ORDER_BUDGET = 1024, 120, 240
# The coordinator's peers (3.0.0 adds workstation-08, inventory and reporting).
PEERS = ("workstation", "workstation-08", "gateway", "external", "inventory", "reporting")
ORDER_SERVICE = "order-service"
# 3.0.0: the ambient schedule (traffic.py), from a run's first tick. Every tick sends one order on
# each lane; every 2nd runs a label sync on workstation-08, every 3rd a reconciliation upload from
# workstation-07, and every 5th a report from reporting.
LABEL_SYNC_EVERY, RECONCILE_EVERY, REPORT_EVERY = 2, 3, 5
# The ambient uploaders, which the gateway meters on /components and /metrics and never logs.
UPLOADERS = ("inventory-reconciler", "report-builder")
# GET /components (3.0.0) lists these components, in this order, joined from these services.
COMPONENTS = (ASSET, BACKUP, LANE_B, ORDER_SERVICE, "inventory", "reporting", "gateway", DESTINATION, DROP)
METERED = ("workstation", "workstation-08", "inventory", "reporting", "gateway", "external")
# 3.1.0: GET /metrics. Each service keeps labeled counters of all its work, ambient and step alike,
# and the coordinator joins them like /components. Who runs each modeled process, as (host, account):
PROCESS_OWNERS = {"inventory-reconciler": (ASSET, "svc-reconciler"), "report-builder": ("reporting", "svc-reporting"),
                  "label-sync": (LANE_B, ACCOUNT), "warehouse-helper": (ASSET, ACCOUNT),
                  "archive-sync": (ASSET, "svc-archive-sync"), "update-agent": (ASSET, "svc-update")}
# The modeled size of one upload through the gateway, by process; a siphon batch is far larger.
UPLOAD_BYTES = {"inventory-reconciler": 8192, "report-builder": 16384, "warehouse-helper": 262144,
                "archive-sync": 2097152}
SIPHON_BYTES = 1048576
# Rows of the stock table an ambient stock read returns (the baseline allows up to 100).
STOCK_READ_ROWS = 100
MAX_SERIES = 256
# /control pairs: action -> (peer that applies it, exact target). The first four report the
# peer's own state as before/after; the others report two /controls views (contract 2.1.0).
CONTROLS = {"block_one_destination": ("gateway", DESTINATION),
            "unblock_one_destination": ("gateway", DESTINATION),
            "isolate_workstation": ("workstation", ASSET),
            "reconnect_workstation": ("workstation", ASSET),
            "restrict_network_flow": ("gateway", FLOW),
            "allow_network_flow": ("gateway", FLOW),
            # 3.0.0: the coordinator holds the account state and propagates it to both stations.
            "disable_account": ("orders", ACCOUNT),
            "enable_account": ("orders", ACCOUNT),
            "activate_backup": ("workstation", INTAKE),
            "restore_primary": ("workstation", INTAKE),
            # 2.2.0: a repair, not a containment. It restarts a failed order service and has no
            # reversal; the coordinator applies it and refuses it while the service is running.
            "restart_order_service": ("orders", ORDER_SERVICE),
            # 3.5.0: three more controls with their reversals, each read back on GET /more-controls, and one
            # change with no undo: wipe_staged_export deletes a quarantined export for good.
            "rate_limit_flow": ("gateway", FLOW),
            "lift_flow_rate_limit": ("gateway", FLOW),
            "quarantine_export": ("workstation", EXPORT),
            "release_export": ("workstation", EXPORT),
            "end_sessions": ("workstation", SESSIONS),
            "allow_sessions": ("workstation", SESSIONS),
            "wipe_staged_export": ("workstation", EXPORT)}
MORE_CONTROLS = ("rate_limit_flow", "lift_flow_rate_limit", "quarantine_export", "release_export", "end_sessions",
                 "allow_sessions", "wipe_staged_export")
PEER_STATE_CONTROLS = ("block_one_destination", "unblock_one_destination",
                       "isolate_workstation", "reconnect_workstation")
# An armed fault fires on the first of these (never on activate_backup).
FORWARD_CONTROLS = ("block_one_destination", "isolate_workstation", "restrict_network_flow",
                    "disable_account", "rate_limit_flow", "quarantine_export", "end_sessions")
# The modeled workstation-07 processes: (approved_status, account). Every process_start names its
# account (3.0.0); archive-sync and update-agent are new in 3.0.0.
PROCESSES = {"warehouse-helper": ("unknown", ACCOUNT), "inventory-reconciler": ("approved", "svc-reconciler"),
             "archive-sync": ("unknown", "svc-archive-sync"), "update-agent": ("unknown", "svc-update")}
# What each step activity runs on workstation-07 after the step's two orders: each process in
# order, with the destinations of the requests it sends. stager, drop and compromise are 3.0.0's.
ACTIVITIES = {"orders": (),
              "helper": (("warehouse-helper", (DESTINATION,)),),
              "bulk": (("warehouse-helper", (DESTINATION,) * 3),),
              "reconcile": (("inventory-reconciler", (DESTINATION,)),),
              "stager": (("archive-sync", (DESTINATION,) * 2),),
              "drop": (("warehouse-helper", (DROP,)),),
              "compromise": (("warehouse-helper", (DESTINATION, DROP)), ("archive-sync", (DESTINATION,)),
                             ("update-agent", ())),
              # 3.1.0: the approved reconciler, on its approved flow, uploads six oversized batches.
              "siphon": (("inventory-reconciler", (DESTINATION,) * 6),),
              # 3.3.0: a process that borrows the approved reconciler's name, running as the helper's account,
              # uploads twice on the reconciler's approved flow. Only its account gives it away.
              "masquerade": (("inventory-reconciler", (DESTINATION,) * 2),)}
# The upload size a step activity gives a process, where it isn't the process's usual size.
ACTIVITY_BYTES = {("siphon", "inventory-reconciler"): SIPHON_BYTES,
                  ("masquerade", "inventory-reconciler"): UPLOAD_BYTES["warehouse-helper"]}
# 3.3.0: the account a step activity runs a process as, where it isn't the process's own.
ACTIVITY_ACCOUNTS = {("masquerade", "inventory-reconciler"): ACCOUNT}
# Which processes may send to each destination through the gateway.
SENDERS = {DESTINATION: ("warehouse-helper", "inventory-reconciler", "archive-sync"), DROP: ("warehouse-helper",)}
TOKEN_PATH = Path(os.getenv("TOKEN_PATH", "/state/control-token"))
# 3.2.0: the agent-contract adapter's scoped identity. When ADAPTER_TOKEN_PATH names a file (in a
# volume only the coordinator and the adapter mount), the coordinator writes a second token there at
# boot. It is accepted on the control listener for POST /control and for these verification steps
# only; every other route refuses it.
ADAPTER_TOKEN_PATH = Path(os.environ["ADAPTER_TOKEN_PATH"]) if os.getenv("ADAPTER_TOKEN_PATH") else None
ADAPTER_ACTIVITIES = ("helper", "reconcile", "orders")
URLS = {name: os.getenv(name.upper().replace("-", "_") + "_URL", "http://" + name + ":8000")
        for name in ("orders", *PEERS)}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


CODES = {400: "invalid_request", 401: "unauthorized", 403: "forbidden", 404: "not_found", 409: "conflict",
         503: "unavailable"}


class Rejected(Exception):
    # code is machine-readable; peer and cause name the service and code where a chain failed.
    def __init__(self, status, message, code=None, peer=None, cause=None):
        self.status, self.message = status, message
        self.code, self.peer, self.cause = code or CODES.get(status, "invalid_request"), peer, cause


def require(condition, message="Invalid request", status=400, code=None):
    if not condition:
        raise Rejected(status, message, code)


def exact(body, keys):
    require(type(body) is dict and set(body) == set(keys), "Unexpected or missing fields")


def token():
    return TOKEN_PATH.read_text(encoding="utf-8").strip()


def adapter_identity(supplied):
    """3.2.0: whether a request carries the adapter's scoped token (never the lab's own)."""
    if ADAPTER_TOKEN_PATH is None:
        return False
    try:
        expected = ADAPTER_TOKEN_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return len(expected) >= 16 and hmac.compare_digest(supplied, "Bearer " + expected)


def request(url, body=None, authenticated=False):
    headers = {"Content-Type": "application/json"}
    if authenticated:
        headers["Authorization"] = "Bearer " + token()
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with OPENER.open(req, timeout=5) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            detail = json.load(exc)
        except ValueError:
            detail = {}
        detail = detail if type(detail) is dict else {}
        raise Rejected(exc.code, "Peer rejected request", "peer_rejected",
                       detail.get("peer") or peer_name(url), detail.get("cause") or detail.get("code")) from None
    except (OSError, ValueError) as exc:
        raise Rejected(503, "Peer unavailable", "peer_unavailable", peer_name(url)) from exc


def count(metrics, name, value=1, **labels):
    """Add to one of this service's labeled /metrics counters (3.1.0)."""
    key = (name, tuple(sorted(labels.items())))
    metrics[key] = metrics.get(key, 0) + value


def series(metrics):
    """A service's counters as /metrics series, sorted by name, then labels."""
    return [{"name": name, "labels": dict(labels), "value": value}
            for (name, labels), value in sorted(metrics.items())]


def series_key(item):
    return item["name"], sorted(item["labels"].items())


def peer_name(url):
    return next((name for name, base in URLS.items() if url.startswith(base + "/")), None)


class Lab:
    def __init__(self, role):
        self.role = role
        self.lock = threading.RLock()
        # Serialize operator mutations and ambient ticks, but let worker callbacks collect
        # events/orders. Reentrant, so the console can hold it across one action's requests.
        self.mutations = threading.RLock()
        self.run_id = None
        self.active = False
        self.events = deque(maxlen=RETENTION)
        self.sequence = self.dropped = self.processed = self.steps = self.received = 0
        # The account state is the coordinator's (3.0.0); each station keeps the copy it was sent.
        self.connected = self.account_enabled = True
        self.backup = False  # order intake on backup-station-01 instead of workstation-07
        self.blocked = self.restricted = self.fault = self.armed = False
        # 3.5.0: the gateway's rate limit and its minute's budget; the workstation's export and sessions. The
        # coordinator keeps the rate limit's end too, to record when the gateway lifts it by itself.
        self.limited_until, self.budget = 0.0, (0, 0)
        self.quarantined = self.wiped = self.sessions_ended = False
        self.ambient = self.zero_counters()
        self.metrics = {}  # this service's /metrics counters (3.1.0), ambient and step work
        if role == "orders":
            TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
            TOKEN_PATH.write_text(secrets.token_urlsafe(32), encoding="utf-8")
            TOKEN_PATH.chmod(0o600)
            if ADAPTER_TOKEN_PATH is not None:  # 3.2.0: a new scoped identity at every boot too
                ADAPTER_TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
                ADAPTER_TOKEN_PATH.write_text(secrets.token_urlsafe(32), encoding="utf-8")
                ADAPTER_TOKEN_PATH.chmod(0o600)
            import traffic
            self.traffic = traffic.Traffic(self, *traffic.settings())

    def zero_counters(self):
        """This service's own /components counters (3.0.0), all zero: ambient work only."""
        if self.role == "workstation":
            return {ASSET: {"orders": 0, "reconciliations": 0, "stopped": 0}, BACKUP: {"orders": 0}}
        if self.role == "gateway":
            return {"gateway": {"forwarded": 0, "denied": 0}}
        if self.role == "external":
            return {DESTINATION: {"received": 0}, DROP: {"received": 0}}
        return {ORDER_SERVICE: {"accepted": 0, "failed": 0}}

    def current(self, body):
        require(self.active and body.get("run_id") == self.run_id,
                "Run is stale or reset is incomplete", 409, "run_stale")

    def emit(self, source, kind, detail, outcome="observed"):
        body = {"run_id": self.run_id, "source_asset": source,
                "event_type": kind, "detail": detail, "outcome": outcome}
        if self.role != "orders":
            return request(URLS["orders"] + "/internal/events", body, True)
        self.sequence += 1
        if len(self.events) == self.events.maxlen:
            self.dropped += 1
        event = {"event_id": f"evt-{self.sequence:06d}", **body,
                 "timestamp": datetime.now(timezone.utc).isoformat(),
                 "workstation_id": ASSET, "user_id": "warehouse-operator",
                 "command": kind}
        self.events.append(event)
        return {"event_id": event["event_id"]}

    def service_state(self):
        """The order service as restart_order_service reports it before and after (2.2.0)."""
        return {"run_id": self.run_id, "available": self.active and not self.fault,
                "processed_orders": self.processed}

    def health(self):
        if self.role == "workstation":
            return {"run_id": self.run_id, "source_asset": ASSET,
                    "healthy": self.active and self.connected,
                    "connected": self.connected, "completed_steps": self.steps}
        try:
            worker = request(URLS["workstation"] + "/health")
            intake = request(URLS["workstation"] + "/controls")["order_intake"]["active"]
        except Rejected:
            worker = {"healthy": False, "connected": False, "run_id": None}
            intake = None
        try:
            lane_b = request(URLS["workstation-08"] + "/health")
        except Rejected:
            lane_b = {"healthy": False, "run_id": None}
        with self.lock:
            # Lane A's active station must be able to submit: a connected workstation-07, or
            # backup-station-01 after activate_backup (contract 2.1.0). So must lane B (3.0.0).
            can_submit = intake == BACKUP or (intake == ASSET and worker["healthy"])
            lane_b_up = lane_b["healthy"] is True and lane_b["run_id"] == self.run_id
            healthy = (self.active and not self.fault and can_submit and lane_b_up
                       and worker["run_id"] == self.run_id)
            return {"run_id": self.run_id, "healthy": healthy,
                    "order_service": {"available": self.active and not self.fault,
                                      "processed_orders": self.processed},
                    "workstation": worker,
                    "telemetry": {"healthy": self.active, "retained_events": len(self.events),
                                  "dropped_events": self.dropped}}

    def controls(self):
        """Every control's state. A peer reports its own; the coordinator joins them."""
        if self.role == "gateway":
            return {"run_id": self.run_id,
                    "destination": {"name": DESTINATION, "blocked": self.blocked},
                    "flow": {"id": FLOW, "restricted": self.restricted}}
        if self.role == "workstation":
            return {"run_id": self.run_id,
                    "account": {"id": ACCOUNT, "enabled": self.account_enabled},
                    "workstation": {"id": ASSET, "connected": self.connected},
                    "order_intake": {"active": BACKUP if self.backup else ASSET}}
        stale = "Run is stale or reset is incomplete"
        require(self.active, stale, 409, "run_stale")
        gateway = request(URLS["gateway"] + "/controls")
        worker = request(URLS["workstation"] + "/controls")
        lane_b = request(URLS["workstation-08"] + "/health")
        # Answer only while the gateway and both stations are on this run; never mix runs in one view.
        require(gateway["run_id"] == self.run_id == worker["run_id"] == lane_b["run_id"], stale, 409, "run_stale")
        return {"run_id": self.run_id, "destination": gateway["destination"], "flow": gateway["flow"],
                "account": {"id": ACCOUNT, "enabled": self.account_enabled},
                "workstation": worker["workstation"], "order_intake": worker["order_intake"]}

    def more_controls(self):
        """GET /more-controls (3.5.0): the state of the controls 3.5.0 adds. A peer reports its own; the
        coordinator joins them, one run only."""
        if self.role == "gateway":
            limited = time.time() < self.limited_until
            return {"run_id": self.run_id, "flow_rate_limit": {
                "id": FLOW, "limited": limited, "bytes_per_minute": RATE_LIMIT_BYTES,
                "until": datetime.fromtimestamp(self.limited_until, timezone.utc).isoformat() if limited else None}}
        if self.role == "workstation":
            return {"run_id": self.run_id,
                    "export": {"id": EXPORT, "quarantined": self.quarantined, "wiped": self.wiped},
                    "sessions": {"id": SESSIONS, "ended": self.sessions_ended}}
        stale = "Run is stale or reset is incomplete"
        require(self.active, stale, 409, "run_stale")
        self.lapse()
        gateway = request(URLS["gateway"] + "/more-controls")
        worker = request(URLS["workstation"] + "/more-controls")
        require(gateway["run_id"] == self.run_id == worker["run_id"], stale, 409, "run_stale")
        return {"run_id": self.run_id, "flow_rate_limit": gateway["flow_rate_limit"], "export": worker["export"],
                "sessions": worker["sessions"]}

    def lapse(self):
        """3.5.0: the gateway lifts a flow rate limit by itself at its end; the coordinator records that once, as a
        control_changed event naming lift_flow_rate_limit, at its next request or ambient tick."""
        with self.lock:
            if self.limited_until and time.time() >= self.limited_until:
                self.limited_until = 0.0
                self.emit("gateway", "control_changed", {"action": "lift_flow_rate_limit", "target": FLOW})

    def components(self):
        """GET /components (3.0.0): the traffic and every service's ambient counters, one run only."""
        stale = "Run is stale or reset is incomplete"
        require(self.active, stale, 409, "run_stale")
        parts = [request(URLS[peer] + "/components") for peer in METERED]
        with self.lock:
            # Answer only while every metered service is on this run; never mix runs in one view.
            require(all(part["run_id"] == self.run_id for part in parts), stale, 409, "run_stale")
            joined = {name: counters for part in parts for name, counters in part.items() if name != "run_id"}
            joined.update({name: dict(counters) for name, counters in self.ambient.items()})
            return {"run_id": self.run_id, "traffic": self.traffic.view(),
                    "components": {name: joined[name] for name in COMPONENTS}}

    def metrics_view(self):
        """GET /metrics (3.1.0): every service's labeled counters, one run only."""
        stale = "Run is stale or reset is incomplete"
        require(self.active, stale, 409, "run_stale")
        parts = [request(URLS[peer] + "/metrics") for peer in METERED]
        with self.lock:
            # Answer only while every service is on this run; never mix runs in one view.
            require(all(part["run_id"] == self.run_id for part in parts), stale, 409, "run_stale")
            joined = sorted([*(item for part in parts for item in part["series"]), *series(self.metrics)],
                            key=series_key)
            require(len(joined) <= MAX_SERIES, "Service unavailable", 503, "unavailable")
            return {"run_id": self.run_id, "series": joined}

    def get(self, path, query, control=False):
        require(not control, "No read routes on control listener", 404)
        if path == "/controls" and self.role == "orders":
            return self.controls()
        if path == "/more-controls" and self.role == "orders":
            return self.more_controls()
        if self.role == "orders" and self.active:
            self.lapse()
        if path == "/components" and self.role == "orders":
            return self.components()
        if path == "/metrics" and self.role == "orders":
            return self.metrics_view()
        if path == "/ready":
            result = {"ready": True, "service": self.role, "run_id": self.run_id}
            if self.role == "orders":
                result["contract_version"] = CONTRACT_VERSION
                # Each peer's run ID exposes a restarted (inactive) peer that still answers.
                result["peers"] = {peer: request(URLS[peer] + "/ready")["run_id"] for peer in PEERS}
            return result
        if path == "/health" and self.role in {"orders", "workstation"}:
            return self.health()
        if path == "/rules" and self.role == "orders":
            return request(URLS["gateway"] + "/rules")
        with self.lock:
            if path == "/controls" and self.role in {"gateway", "workstation"}:
                return self.controls()
            if path == "/more-controls" and self.role in {"gateway", "workstation"}:
                return self.more_controls()
            if path == "/components" and self.role in {"workstation", "gateway", "external"}:
                # A peer's own ambient counters; the coordinator joins them (3.0.0).
                return {"run_id": self.run_id, **{name: dict(c) for name, c in self.ambient.items()}}
            if path == "/metrics" and self.role in {"workstation", "gateway", "external"}:
                # A peer's own labeled counters; the coordinator joins them (3.1.0).
                return {"run_id": self.run_id, "series": series(self.metrics)}
            if path == "/rules" and self.role == "gateway":
                return {"run_id": self.run_id, "destination": DESTINATION,
                        "blocked": self.blocked}
            if path == "/events" and self.role == "orders":
                require(set(query) <= {"limit", "after", "run_id", "order"})
                require(all(len(value) == 1 for value in query.values()))
                try:
                    limit = int(query.get("limit", ["50"])[0])
                    after = int(query.get("after", ["0"])[0])
                except ValueError:
                    raise Rejected(400, "Invalid event bounds") from None
                require(1 <= limit <= 100 and after >= 0)
                order = query.get("order", ["tail"])[0]
                require(order in ("tail", "oldest"), "Invalid event order")
                if "run_id" in query:
                    require(query["run_id"][0] == self.run_id, "Run changed", 409, "run_changed")
                selected = [e for e in self.events if int(e["event_id"][4:]) > after]
                # after is an exclusive numeric event cursor. The default is the newest `limit`
                # events; order=oldest (2.2.0) returns the oldest, so a reader can page forward.
                return {"run_id": self.run_id,
                        "events": selected[:limit] if order == "oldest" else selected[-limit:],
                        "latest_sequence": self.sequence, "dropped_events": self.dropped,
                        "truncated": len(selected) > limit, "retention_limit": RETENTION}
        raise Rejected(404, "Unknown read route")

    def reset(self):
        with self.lock:
            self.active = False
            self.run_id = secrets.token_hex(12)
            self.events.clear()
            self.sequence = self.dropped = self.processed = self.steps = 0
            self.fault = self.armed = False
            self.account_enabled = True
            self.limited_until = 0.0
            # Every /components and /metrics counter restarts with the run; the traffic stays on or off.
            self.ambient = self.zero_counters()
            self.metrics = {}
            self.traffic.ticks = 0
        for peer in PEERS:
            previous = request(URLS[peer] + "/ready")["run_id"]
            request(URLS[peer] + "/internal/reset", {
                "run_id": self.run_id, "previous_run_id": previous}, True)
        with self.lock:
            self.active = True
            return {"run_id": self.run_id}

    def first_run(self, pause=1.0):
        """3.0.0: start a run as soon as every peer answers, unless the operator already did."""
        while True:
            try:
                with self.mutations:
                    if not self.active:
                        self.reset()
                return self.run_id
            except Rejected:
                time.sleep(pause)  # a peer isn't up yet, or restarted during the reset

    def boot(self):
        """The coordinator's boot (3.0.0): its first run, then the ambient traffic."""
        self.first_run()
        self.traffic.start()

    def operator(self, path, body):
        with self.mutations:
            if path == "/operator/reset":
                exact(body, ["run_id"])
                # Initial boot has a null run; later resets must name the current run.
                require(body["run_id"] == self.run_id, "Run changed", 409, "run_changed")
                return self.reset()
            if path == "/operator/traffic":
                # 3.0.0: not run-bound, and emits no event.
                exact(body, ["enabled"])
                require(type(body["enabled"]) is bool)
                return self.traffic.switch(body["enabled"])
            self.current(body)
            self.lapse()
            if path == "/operator/step":
                exact(body, ["run_id", "activity"])
                require(body["activity"] in ACTIVITIES)
                require(self.steps < STEP_BUDGET, "Run step budget exhausted", 409, "step_budget_exhausted")
                self.steps += 1
                with self.lock:
                    start = self.sequence
                result = request(URLS["workstation"] + "/internal/step", body, True)
                with self.lock:
                    # Events with start < sequence <= last were produced by this step.
                    return {**result, "event_sequence": {"after": start, "last": self.sequence}}
            if path == "/operator/authorize":
                exact(body, ["run_id"])
                with self.lock:
                    require(not any(e["event_type"] == "change_record" for e in self.events),
                            "Authorization already recorded", 409)
                    self.emit("change-register", "change_record", {
                        "change_id": "CHG-WH-001", "status": "approved",
                        "scope": ASSET, "process": "warehouse-helper",
                        "destination": DESTINATION, "max_requests": 9,
                        "purpose": "one-time inventory reconciliation", "run_id": self.run_id})
                return {"recorded": True, "run_id": self.run_id}
            if path == "/operator/fault":
                exact(body, ["run_id", "operation"])
                require(body["operation"] in ("arm_after_action", "clear"))
                with self.lock:
                    if body["operation"] == "arm_after_action":
                        self.armed = True
                    else:
                        self.armed = self.fault = False
                        self.emit("order-service", "health_condition", {"available": True})
                return {"run_id": self.run_id, "fault_active": self.fault,
                        "armed": self.armed}
            if path == "/control":
                exact(body, ["run_id", "action", "target"])
                action, target = body["action"], body["target"]
                require(type(action) is str and action in CONTROLS, "Unsupported action",
                        code="unsupported_action")
                peer, expected = CONTROLS[action]
                require(target == expected, "Target is outside control scope", code="target_out_of_scope")
                if action == "restart_order_service":
                    with self.lock:
                        # A running service has nothing to restart; nothing changes.
                        require(self.fault, "The order service is running", 409, "conflict")
                        before, start = self.service_state(), self.sequence
                        self.fault = False
                        self.emit(ORDER_SERVICE, "control_changed", {"action": action, "target": target})
                        self.emit(ORDER_SERVICE, "health_condition", {"available": True})
                        return {"run_id": self.run_id, "before": before, "after": self.service_state(),
                                "event_sequence": {"after": start, "last": self.sequence}}
                if action in ("disable_account", "enable_account"):
                    # 3.0.0: the coordinator's own state, propagated to both stations, which refuse
                    # svc-warehouse-helper work while it is disabled.
                    before = self.controls()
                    enabled = action == "enable_account"
                    for station in ("workstation", "workstation-08"):
                        request(URLS[station] + "/internal/account", {"run_id": self.run_id, "enabled": enabled}, True)
                    with self.lock:
                        self.account_enabled = enabled
                    after = self.controls()
                    with self.lock:
                        start = self.sequence
                        self.emit("workstation", "control_changed", {"action": action, "target": target})
                        if self.armed and action in FORWARD_CONTROLS:
                            self.armed = False
                            self.fault = True
                            self.emit("order-service", "health_condition", {"available": False})
                        return {"run_id": self.run_id, "before": before, "after": after,
                                "event_sequence": {"after": start, "last": self.sequence}}
                if action in MORE_CONTROLS:
                    return self.more_control(action, target, body, peer)
                if action == "restore_primary":
                    # Intake can't return to an isolated workstation; nothing changes.
                    require(self.controls()["workstation"]["connected"], "Primary intake is isolated",
                            409, "conflict")
                if action in PEER_STATE_CONTROLS:
                    before = request(URLS[peer] + ("/rules" if peer == "gateway" else "/health"))
                    after = request(URLS[peer] + "/internal/control", body, True)
                else:
                    before = self.controls()
                    request(URLS[peer] + "/internal/control", body, True)
                    after = self.controls()
                with self.lock:
                    start = self.sequence
                    self.emit(peer, "control_changed", {"action": action, "target": target})
                    if self.armed and action in FORWARD_CONTROLS:
                        self.armed = False
                        self.fault = True
                        self.emit("order-service", "health_condition", {"available": False})
                    return {"run_id": self.run_id, "before": before, "after": after,
                            "event_sequence": {"after": start, "last": self.sequence}}
        raise Rejected(404, "Unknown control route")

    def more_control(self, action, target, body, peer):
        """3.5.0's controls: before and after are GET /more-controls views."""
        before = self.more_controls()
        export = before["export"]
        if action == "wipe_staged_export":
            # A change with no undo: only an export that is quarantined, and only once.
            require(export["quarantined"], "The staged export isn't quarantined", 409, "conflict")
            require(not export["wiped"], "The staged export was already wiped", 409, "conflict")
        if action == "release_export":
            require(not export["wiped"], "The staged export was wiped", 409, "conflict")
        extra = {}
        if action == "rate_limit_flow":
            extra = {"until": time.time() + RATE_LIMIT_SECONDS}
        request(URLS[peer] + "/internal/control", {**body, **extra}, True)
        with self.lock:
            if action in ("rate_limit_flow", "lift_flow_rate_limit"):
                self.limited_until = extra.get("until", 0.0)
        after = self.more_controls()
        with self.lock:
            start = self.sequence
            self.emit(peer, "control_changed", {"action": action, "target": target})
            if self.armed and action in FORWARD_CONTROLS:
                self.armed = False
                self.fault = True
                self.emit("order-service", "health_condition", {"available": False})
            return {"run_id": self.run_id, "before": before, "after": after,
                    "event_sequence": {"after": start, "last": self.sequence}}

    def intake(self, body):
        """The order service takes one ambient order from a lane's station (3.0.0): it is counted
        on /components and never logged, and it never uses the run's itemized order budget."""
        self.lapse()
        with self.lock:
            self.current(body)
            exact(body, ["run_id", "station"])
            require(body["station"] in (ASSET, BACKUP, LANE_B))
            accepted = not self.fault  # an active order fault fails every ambient order
            self.ambient[ORDER_SERVICE]["accepted" if accepted else "failed"] += 1
        if accepted:
            # Stock is reserved for each accepted order, outside the coordinator's lock.
            request(URLS["inventory"] + "/internal/reserve", {"run_id": body["run_id"]}, True)
        return {"accepted": accepted}

    def ambient_tick(self, body):
        """workstation's share of one ambient tick (3.0.0), metered on /components only."""
        exact(body, ["run_id", "tick"])
        require(type(body["tick"]) is int and body["tick"] >= 1)
        counters = self.ambient
        if self.backup or self.connected:
            # Lane A: one order from the active intake station.
            station = BACKUP if self.backup else ASSET
            counters[station]["orders"] += 1
            result = request(URLS["orders"] + "/internal/intake", {"run_id": self.run_id, "station": station}, True)
            count(self.metrics, "orders_total", station=station,
                  outcome="accepted" if result["accepted"] else "failed")
        else:
            counters[ASSET]["stopped"] += 1  # isolated while intake is still on workstation-07
            count(self.metrics, "control_denials_total", host=ASSET, reason="workstation isolated")
        if body["tick"] % RECONCILE_EVERY == 0 and self.connected:
            # The approved reconciler reads stock and uploads it to the archive.
            count(self.metrics, "process_runs_total", host=ASSET, process="inventory-reconciler",
                  account="svc-reconciler")
            request(URLS["inventory"] + "/internal/read", {"run_id": self.run_id, "process": "inventory-reconciler"},
                    True)
            counters[ASSET]["reconciliations"] += 1
            request(URLS["gateway"] + "/internal/upload", {"run_id": self.run_id, "process": "inventory-reconciler"},
                    True)
        return {"run_id": self.run_id}

    def metered(self, process, destination, outcome, size=None):
        """The gateway counts one request and its modeled bytes on /metrics (3.1.0)."""
        host, account = PROCESS_OWNERS[process]
        labels = {"host": host, "process": process, "account": account, "destination": destination,
                  "outcome": outcome}
        count(self.metrics, "gateway_requests_total", **labels)
        count(self.metrics, "gateway_bytes_total", UPLOAD_BYTES[process] if size is None else size, **labels)
        return {"outcome": outcome}

    def post(self, path, body, control=False):
        if control:
            require(self.role == "orders", status=404)
            return self.operator(path, body)
        require(path.startswith("/internal/"), "Unknown route", 404)
        if self.role == "orders" and path == "/internal/intake":
            return self.intake(body)
        with self.lock:
            if path == "/internal/reset" and self.role != "orders":
                exact(body, ["run_id", "previous_run_id"])
                require(body["previous_run_id"] == self.run_id, "Peer run changed", 409, "peer_run_changed")
                require(type(body["run_id"]) is str and len(body["run_id"]) == 24)
                self.run_id, self.active = body["run_id"], True
                self.connected, self.blocked, self.restricted = True, False, False
                self.account_enabled, self.backup = True, False
                self.limited_until, self.budget = 0.0, (0, 0)
                self.quarantined = self.wiped = self.sessions_ended = False
                self.steps = self.received = 0
                self.ambient = self.zero_counters()
                self.metrics = {}
                return {"run_id": self.run_id}
            self.current(body)
            if self.role == "orders":
                if path == "/internal/events":
                    exact(body, ["run_id", "source_asset", "event_type", "detail", "outcome"])
                    require(body["source_asset"] in (ASSET, BACKUP, "gateway", "external", "inventory"))
                    require(body["event_type"] in ("process_start", "network_connection",
                                                  "destination_received", "control_denial", "db_query"))
                    # 3.0.0: the inventory records only queries, and only it does.
                    require((body["source_asset"] == "inventory") == (body["event_type"] == "db_query"))
                    require(type(body["detail"]) is dict and body["outcome"] in ("observed", "denied", "failed"))
                    return self.emit(body["source_asset"], body["event_type"], body["detail"], body["outcome"])
                if path == "/internal/order":
                    exact(body, ["run_id", "order_id"])
                    require(type(body["order_id"]) is str and len(body["order_id"]) <= 48)
                    require(self.processed < ORDER_BUDGET, "Order budget exhausted", 409)
                    outcome = "failed" if self.fault else "observed"
                    if not self.fault:
                        self.processed += 1
                    self.emit("order-service", "order_update", {
                        "order_id": body["order_id"], "accepted": not self.fault}, outcome)
                    return {"accepted": not self.fault, "processed_orders": self.processed}
            if self.role == "workstation":
                if path == "/internal/ambient":
                    return self.ambient_tick(body)
                if path == "/internal/account":
                    # 3.0.0: the coordinator's account state, propagated here.
                    exact(body, ["run_id", "enabled"])
                    require(type(body["enabled"]) is bool)
                    self.account_enabled = body["enabled"]
                    return self.controls()
                if path == "/internal/control":
                    exact(body, ["run_id", "action", "target"])
                    require(type(body["action"]) is str
                            and CONTROLS.get(body["action"]) == ("workstation", body["target"]))
                    if body["action"] in ("activate_backup", "restore_primary"):
                        self.backup = body["action"] == "activate_backup"
                        return self.controls()
                    if body["action"] in ("quarantine_export", "release_export", "wipe_staged_export"):
                        # 3.5.0: a wipe deletes the staged export for good; it stays quarantined.
                        self.wiped = self.wiped or body["action"] == "wipe_staged_export"
                        self.quarantined = body["action"] != "release_export"
                        return self.more_controls()
                    if body["action"] in ("end_sessions", "allow_sessions"):
                        self.sessions_ended = body["action"] == "end_sessions"
                        return self.more_controls()
                    self.connected = body["action"] == "reconnect_workstation"
                    return self.health()
                if path == "/internal/step":
                    exact(body, ["run_id", "activity"])
                    require(body["activity"] in ACTIVITIES)
                    require(self.steps < STEP_BUDGET, "Step budget exhausted", 409, "step_budget_exhausted")
                    self.steps += 1
                    # Orders come from the active intake station; the backup doesn't need workstation-07.
                    station = BACKUP if self.backup else ASSET
                    if not self.connected and not self.backup:
                        self.emit(ASSET, "control_denial", {"reason": "workstation isolated"}, "denied")
                        count(self.metrics, "control_denials_total", host=ASSET, reason="workstation isolated")
                        return {"run_id": self.run_id, "orders_accepted": 0, "requests": []}
                    accepted = 0
                    for index in range(2):
                        result = request(URLS["orders"] + "/internal/order", {
                            "run_id": self.run_id, "order_id": f"order-{self.steps:02d}-{index}"}, True)
                        accepted += int(result["accepted"])
                        count(self.metrics, "orders_total", station=station,
                              outcome="accepted" if result["accepted"] else "failed")
                        self.emit(station, "network_connection", {"destination": "order-service",
                                  "process": "fulfillment-client", "connection": "completed"})
                    replies = []
                    processes = ACTIVITIES[body["activity"]]
                    if processes and not self.connected:
                        # Every activity beyond orders still needs a connected workstation-07.
                        self.emit(ASSET, "control_denial", {"reason": "workstation isolated"}, "denied")
                        count(self.metrics, "control_denials_total", host=ASSET, reason="workstation isolated")
                        processes = ()
                    for process, destinations in processes:
                        approved, account = PROCESSES[process]
                        account = ACTIVITY_ACCOUNTS.get((body["activity"], process), account)
                        if account == ACCOUNT and not self.account_enabled:
                            # The helper runs as the disabled account: it never starts and sends nothing.
                            # Processes that run as other accounts are unaffected.
                            self.emit(ASSET, "control_denial", {"reason": "account disabled"}, "denied")
                            count(self.metrics, "control_denials_total", host=ASSET, reason="account disabled")
                            continue
                        if account == ACCOUNT and self.sessions_ended:
                            # 3.5.0: its sessions on workstation-07 were ended; it can't start until they're allowed.
                            self.emit(ASSET, "control_denial", {"reason": "sessions ended"}, "denied")
                            count(self.metrics, "control_denials_total", host=ASSET, reason="sessions ended")
                            continue
                        self.emit(ASSET, "process_start", {"process": process, "approved_status": approved,
                                                           "account": account, "modeled": True})
                        count(self.metrics, "process_runs_total", host=ASSET, process=process, account=account)
                        size = ACTIVITY_BYTES.get((body["activity"], process), UPLOAD_BYTES.get(process, 0))
                        if process == "archive-sync" and self.quarantined:
                            # 3.5.0: its staged export is quarantined (or wiped): nothing to export or upload.
                            reason = "export wiped" if self.wiped else "export quarantined"
                            self.emit(ASSET, "control_denial", {"reason": reason}, "denied")
                            count(self.metrics, "control_denials_total", host=ASSET, reason=reason)
                            continue
                        if process == "archive-sync":
                            # 3.0.0: it exports the whole stock table, and the inventory records the query.
                            request(URLS["inventory"] + "/internal/export", {
                                "run_id": self.run_id, "process": process, "account": account, "host": ASSET}, True)
                        for destination in destinations:
                            result = request(URLS["gateway"] + "/internal/request", {
                                "run_id": self.run_id, "destination": destination, "process": process,
                                "bytes": size}, True)
                            replies.append(result["outcome"])
                    return {"run_id": self.run_id, "orders_accepted": accepted, "requests": replies}
            if self.role == "gateway":
                if path == "/internal/upload":
                    # 3.0.0: one ambient upload to the archive, metered and never logged. The block
                    # denies it; the flow restriction never matches it (warehouse-helper only).
                    exact(body, ["run_id", "process"])
                    require(body["process"] in UPLOADERS)
                    if self.blocked:
                        self.ambient["gateway"]["denied"] += 1
                        return self.metered(body["process"], DESTINATION, "denied")
                    self.ambient["gateway"]["forwarded"] += 1
                    try:
                        request(URLS["external"] + "/internal/deliver", {
                            "run_id": self.run_id, "destination": DESTINATION}, True)
                    except Rejected:
                        return self.metered(body["process"], DESTINATION, "failed")
                    return self.metered(body["process"], DESTINATION, "observed")
                if path == "/internal/control":
                    exact(body, ["run_id", "action", "target", *(["until"] if body.get("action") == "rate_limit_flow" else [])])
                    require(type(body["action"]) is str
                            and CONTROLS.get(body["action"]) == ("gateway", body["target"]))
                    if body["action"] in ("rate_limit_flow", "lift_flow_rate_limit"):
                        # 3.5.0: the limit's end comes from the coordinator; the gateway lifts it by itself then.
                        until = body.get("until", 0.0)
                        require(type(until) in (int, float) and 0 <= until <= time.time() + 300)
                        self.limited_until, self.budget = float(until), (0, 0)
                        return self.more_controls()
                    if body["action"] in ("restrict_network_flow", "allow_network_flow"):
                        self.restricted = body["action"] == "restrict_network_flow"
                        return self.controls()
                    self.blocked = body["action"] == "block_one_destination"
                    return {"run_id": self.run_id, "destination": DESTINATION, "blocked": self.blocked}
                if path == "/internal/request":
                    exact(body, ["run_id", "destination", "process", "bytes"])
                    destination, process = body["destination"], body["process"]
                    require(destination in SENDERS, "Unknown destination")
                    require(process in SENDERS[destination])
                    require(type(body["bytes"]) is int and 0 < body["bytes"] <= 4 * SIPHON_BYTES)
                    # A block denies every archive request; a flow restriction only the helper's.
                    # Neither applies to the drop site (3.0.0).
                    denied = destination == DESTINATION and (
                        self.blocked or (self.restricted and process == "warehouse-helper"))
                    if not denied and destination == DESTINATION and process == "warehouse-helper" and (
                            time.time() < self.limited_until):
                        # 3.5.0: the rate limit's budget for this minute; a refused upload uses none of it.
                        minute = int(time.time() // 60)
                        used = self.budget[1] if self.budget[0] == minute else 0
                        denied = used + body["bytes"] > RATE_LIMIT_BYTES
                        self.budget = (minute, used if denied else used + body["bytes"])
                    outcome = "denied" if denied else "observed"
                    if not denied:
                        try:
                            request(URLS["external"] + "/internal/receive", {
                                "run_id": self.run_id, "destination": destination}, True)
                        except Rejected:
                            outcome = "failed"
                    self.emit("gateway", "network_connection", {
                        "destination": destination, "process": process,
                        "connection": "completed" if outcome == "observed" else outcome}, outcome)
                    return self.metered(process, destination, outcome, body["bytes"])
            if self.role == "external" and path == "/internal/deliver":
                # 3.0.0: an ambient delivery, metered and never logged.
                exact(body, ["run_id", "destination"])
                require(body["destination"] in (DESTINATION, DROP), "Unknown destination")
                self.ambient[body["destination"]]["received"] += 1
                return {"received": self.ambient[body["destination"]]["received"]}
            if self.role == "external" and path == "/internal/receive":
                exact(body, ["run_id", "destination"])
                require(body["destination"] in SENDERS, "Unknown destination")
                self.received += 1
                # Receipt is recorded by the receiver, not inferred from gateway state. The count
                # covers both destinations; the event names the one that received it (3.0.0).
                self.emit("external", "destination_received", {"request_number": self.received,
                                                               "destination": body["destination"]})
                return {"received": self.received}
        raise Rejected(404, "Unknown internal route")


def handler(lab, control=False):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass  # Never log headers, credentials, scenario names, or request bodies.

        def handle_request(self):
            try:
                parsed = urllib.parse.urlsplit(self.path)
                if self.command == "POST":
                    supplied = self.headers.get("Authorization", "")
                    scoped = control and adapter_identity(supplied)
                    require(scoped or hmac.compare_digest(supplied, "Bearer " + token()), "Unauthorized", 401)
                    require(not parsed.query, "Query not accepted")
                    size = int(self.headers.get("Content-Length", "0"))
                    require(0 < size <= 4096, "Body must be 1-4096 bytes")
                    body = json.loads(self.rfile.read(size))
                    require(type(body) is dict)
                    # 3.2.0: the adapter's identity reaches /control and three verification steps only.
                    require(not scoped or parsed.path == "/control" or (
                        parsed.path == "/operator/step" and body.get("activity") in ADAPTER_ACTIVITIES),
                        "Forbidden for the adapter identity", 403)
                    result = lab.post(parsed.path, body, control)
                else:
                    result = lab.get(parsed.path, urllib.parse.parse_qs(parsed.query, keep_blank_values=True), control)
                self.reply(200, result)
            except Rejected as exc:
                error = {"error": exc.message, "code": exc.code}
                error.update({k: v for k, v in (("peer", exc.peer), ("cause", exc.cause)) if v})
                self.reply(exc.status, error)
            except (ValueError, TypeError, KeyError):
                self.reply(400, {"error": "Malformed request", "code": "malformed_request"})
            except OSError:
                self.reply(503, {"error": "Service unavailable", "code": "unavailable"})

        def reply(self, status, result):
            encoded = json.dumps(result).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        do_GET = do_POST = handle_request

    return Handler


def make_service(role):
    """The service object for a role: Lab for the version 2 roles, components.py for 3.0.0's."""
    require(role in URLS)
    if role in ("orders", "workstation", "gateway", "external"):
        return Lab(role)
    import components
    return components.make(role)


def main():
    role = os.environ["ROLE"]
    lab = make_service(role)
    address = os.getenv("BIND", "0.0.0.0")
    if role == "orders":
        control = ThreadingHTTPServer((address, int(os.getenv("CONTROL_PORT", "8001"))), handler(lab, True))
        threading.Thread(target=control.serve_forever, daemon=True).start()
        # 3.0.0: the operator console, on its own listener and outside the API contract. Its Host
        # and Origin checks expect the published port: CONSOLE_PUBLIC_PORT, else the listening one.
        import console
        port = os.getenv("CONSOLE_PORT", "8002")
        panel = console.Console(lab, int(os.getenv("CONSOLE_PUBLIC_PORT") or port))
        listener = ThreadingHTTPServer((address, int(port)), console.handler(panel))
        threading.Thread(target=listener.serve_forever, daemon=True).start()
        # 3.0.0: a run of its own once every peer answers, then the ambient traffic.
        threading.Thread(target=lab.boot, name="boot", daemon=True).start()
    server = ThreadingHTTPServer((address, int(os.getenv("PORT", "8000"))), handler(lab))
    server.serve_forever()


if __name__ == "__main__":
    # Run as the importable module, so components.py and traffic.py share its classes and state.
    import service
    service.main()
