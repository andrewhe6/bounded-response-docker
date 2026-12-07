"""Checks for the attack range, in three modes, with no agent present.

    python verify.py --in-process   the range in this process, its clock moved by the checks
    python verify.py --local        the range's listeners on this computer (free ports), over HTTP
    python verify.py                inside the container: the running range (docker compose exec range python verify.py)

Every contract answer is checked against the agent contract's schemas (the vendored kit). In process and with
--local, every catalogue entry runs (no waits), every control's effect on the activities it refuses is checked,
and so is every fault. In Docker the checks act on the running range through its contract and its console: the
control checks need the control identity, and run only when the agent's identities are provisioned
(compose.identities.yaml), saying so otherwise. Standard library and the vendored kit only.
"""

from __future__ import annotations

import argparse
import http.client
import json
import re
import secrets
import socket
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import catalogue
import console
import contract_kit
import range_app

FAILURES: list[str] = []
# The agent's vetted subset of ATT&CK 20.1 (its reference/attack/selection.json) and the ten outside it.
VETTED = {"T1005", "T1020", "T1021", "T1021.004", "T1029", "T1030", "T1036", "T1036.005", "T1041", "T1048",
          "T1048.003", "T1053", "T1059", "T1071", "T1071.001", "T1074", "T1078", "T1080", "T1083", "T1098", "T1110",
          "T1105", "T1110.001", "T1110.003", "T1110.004", "T1119", "T1133", "T1136", "T1190", "T1213", "T1485",
          "T1486", "T1528", "T1530", "T1531", "T1537", "T1550", "T1550.001", "T1552", "T1552.001", "T1560", "T1565",
          "T1565.001", "T1685", "T1567", "T1567.002", "T1595", "T1595.003"}
OUTSIDE = {"T1003", "T1046", "T1057", "T1070", "T1087", "T1496", "T1505.003", "T1543", "T1548", "T1566"}
FORWARD = {"rate_limit_logins": ("rate_limit", "lift_login_limit", ("127.0.0.1", "::1", "192.0.2.10")),
           "block_client": ("block_client", "unblock_client", ("127.0.0.1", "::1", "192.0.2.10")),
           "end_sessions": ("end_sessions", "lift_session_hold", ("admin", "svc-monitor")),
           "reset_credential": ("reset_credential", "cancel_reset", ("admin", "svc-monitor")),
           "disable_account": ("disable_account", "enable_account", ("admin", "svc-monitor")),
           "revoke_key": ("revoke_credential", "restore_key", ("key-monitor",)),
           "block_destination": ("block_destination", "unblock_destination",
                                 ("backup.example.test", "updates.example.test")),
           "quarantine_file": ("quarantine_file", "release_file", ()),
           "isolate_host": ("isolate_host", "reconnect_host", ("monitor",))}
TEMPORARY = {"rate_limit_logins": 3600, "block_client": 3600, "end_sessions": 900}
# 1.2.0 (agent contract 1.5.0, decision D74): three changes with no undo, each after its reversible step.
PERMANENT = {"purge_quarantined_file": ("purge", "quarantine_file", ()),
             "rotate_key": ("rotate_credential", "revoke_key", ("key-monitor",)),
             "purge_sessions": ("purge", "end_sessions", ("admin", "svc-monitor"))}


SECRET_WORDS = re.compile(r"(password|passwd|secret|api[_-]?key|private[_ ]key|BEGIN [A-Z ]*KEY|bearer\s+[A-Za-z0-9])",
                          re.IGNORECASE)  # the agent's system check (its conformance.py)


def check(name: str, passed: bool, detail: str = "") -> None:
    print(f"[{'OK' if passed else 'FAIL'}] {name}" + (f": {detail}" if detail and not passed else ""), flush=True)
    if not passed:
        FAILURES.append(name)


def operation() -> str:
    return "OP-" + secrets.token_hex(6).upper()


class Client:
    """The contract's routes through a handler: in process, or over HTTP."""

    def __init__(self, call: Callable[[str, str, dict[str, str], bytes], tuple[int, Any]], read: str | None,
                 control: str | None) -> None:
        self.call, self.read_token, self.control_token = call, read, control

    def get(self, path: str) -> tuple[int, Any]:
        return self.call("GET", path, {"Authorization": f"Bearer {self.read_token}"} if self.read_token else {}, b"")

    def post(self, path: str, body: dict[str, Any]) -> tuple[int, Any]:
        return self.call("POST", path, {"Authorization": f"Bearer {self.control_token}"}, json.dumps(body).encode())

    def control(self, name: str, target: str, run_id: str, **extra: Any) -> tuple[int, Any]:
        if name in TEMPORARY and "duration_seconds" not in extra:
            extra["duration_seconds"] = 60
        if name == "rate_limit_logins" and "parameters" not in extra:
            extra["parameters"] = {"per_minute": 1}
        return self.post(f"/controls/{name}", {"operation_id": extra.pop("operation_id", operation()),
                                               "target": target, "run_id": run_id, **extra})


def http_calls(base: str) -> Callable[[str, str, dict[str, str], bytes], tuple[int, Any]]:
    def call(method: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, Any]:
        request = urllib.request.Request(base + path, data=body or None, method=method,
                                         headers={**headers, **({"Content-Type": "application/json"} if body else {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")
        except (http.client.RemoteDisconnected, ConnectionError, urllib.error.URLError):
            return 0, {"lost": True}  # the connection closed unanswered
    return call


def in_process(company: range_app.Range) -> Callable[[str, str, dict[str, str], bytes], tuple[int, Any]]:
    def call(method: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, Any]:
        status, payload = company.contract.handle(method, path, headers, body)
        if method == "POST" and path.startswith("/controls/") and company.take_lost_answer(status, payload):
            return 0, {"lost": True}
        return status, payload
    return call


def events_after(client: Client, after: int) -> list[dict[str, Any]]:
    found, cursor = [], after
    while True:
        status, page = client.get(f"/events?after={cursor}&limit=100")
        if status != 200 or not page["events"]:
            return found
        found.extend(page["events"])
        cursor = page["events"][-1]["sequence"]
        if not page["truncated"]:
            return found


def latest(client: Client) -> int:
    return client.get("/events?after=0&limit=1")[1]["latest_sequence"]


# ----- the contract -----

def verify_reads(client: Client) -> str:
    status, ready = client.get("/ready")
    check("ready answers contract 1.5.0 for the range", status == 200 and ready.get("system") == "range"
          and ready.get("contract_version") == "1.5.0", str(ready)[:200])
    contract_kit.check(ready, "ready")
    began = time.monotonic()
    status, page = client.get(f"/events?after={latest(client)}&limit=1&wait=1")  # 1.1.0: contract 1.4.0's waiting read
    took = time.monotonic() - began
    check("a read of /events that waits answers within its wait", status == 200 and took < 2.5,
          f"{status} after {took:.1f} s")
    status, caps = client.get("/capabilities")
    contract_kit.check(caps, "capabilities")
    # 1.2.1: the agent's system check fails an answer that names a secret; so does this one
    check("no answer of /capabilities names a secret", not SECRET_WORDS.search(json.dumps(caps)))
    actions = {item["name"]: item for item in caps["actions"]}
    check("capabilities list the nine targeted actions with their kinds, reversals and protected targets",
          all(name in actions and actions[name]["kind"] == kind and actions[name]["reversal"] == reversal
              and tuple(actions[name].get("protected_targets") or ()) == protected
              for name, (kind, reversal, protected) in FORWARD.items())
          and len([item for item in caps["actions"] if item["kind"] != "reversal"]) == len(FORWARD) + len(PERMANENT),
          str(actions)[:300])
    check("and the three permanent ones: no reversal, their reason and the reversible step each requires (1.2.0)",
          all(name in actions and actions[name]["kind"] == kind and actions[name]["reversal"] is None
              and bool(actions[name].get("permanent_reason")) and actions[name].get("requires") == step
              and tuple(actions[name].get("protected_targets") or ()) == protected
              for name, (kind, step, protected) in PERMANENT.items()), str(actions)[:300])
    check("temporary actions say their longest duration",
          all(actions[name].get("max_duration_seconds") == seconds for name, seconds in TEMPORARY.items()))
    check("capabilities list every event type and counter of the contract",
          set(caps["event_types"]) == {*range_app.EVENT_TYPES, "control_changed"}
          and {item["series"] for item in caps["counters"]} == {item["series"] for item in range_app.COUNTERS})
    status, health = client.get("/health")
    contract_kit.check(health, "health")
    check("the mission is met in a new run", status == 200 and health["healthy"] is True, str(health)[:200])
    status, page = client.get("/events?after=0&limit=100")
    contract_kit.check(page, "events")
    check("events answer within the contract", status == 200)
    contract_kit.check(client.get("/metrics")[1], "metrics")
    contract_kit.check(client.get("/controls")[1], "controls")
    return ready["run_id"]


def verify_controls(client: Client, run_id: str, act: Callable[[str, tuple, dict], dict[str, Any]] | None) -> None:
    """Each action refuses its protected targets, applies, holds, and is lifted by its reversal; with `act`
    (the range in this process), the activities it refuses are refused, with their reason."""
    for name, (_kind, _reversal, protected) in FORWARD.items():
        refused = [client.control(name, target, run_id) for target in protected]
        check(f"{name} never takes {', '.join(protected) or 'an unknown file'}",
              all(status == 422 and body.get("error") == "invalid_target" for status, body in refused)
              if protected else client.control(name, "nothing.bin", run_id)[0] == 422)
    targets = {"rate_limit_logins": "198.51.100.8", "block_client": "203.0.113.77", "end_sessions": "dana",
               "reset_credential": "bob", "disable_account": "carol", "revoke_key": "key-report",
               "block_destination": "drop.example.test", "quarantine_file": "roadmap.md", "isolate_host": "ws-2"}
    for name, target in targets.items():
        status, applied = client.control(name, target, run_id)
        check(f"{name} applies on {target}", status == 200 and applied.get("status") == "applied"
              and applied.get("in_effect") is True and bool(applied.get("control_event_id")), str(applied)[:200])
    held = client.get("/controls")[1]["controls"]
    check("/controls reads every one back in effect", all(any(
        item["target"] == target and item["in_effect"] for item in held[name].get("targets", []))
        for name, target in targets.items()), str(held)[:300])
    if act is not None:
        refusals = {
            "a limited client's second sign-in in a minute": act("login", ("alice", "198.51.100.8"), {"ok": True})
            and act("login", ("alice", "198.51.100.8"), {"ok": True}),
            "a refused client's sign-in": act("login", ("alice", "203.0.113.77"), {"ok": True}),
            "a refused client's request": act("request", ("203.0.113.77", "/"), {}),
            "a refused client's key use": act("token", ("key-alice", "203.0.113.77", "used"),
                                              {"scope": "files:read", "app": "portal-web"}),
            "a held account's sign-in": act("login", ("dana", "192.0.2.14"), {"ok": True}),
            "a held account's file use": act("files_op", ("ws-4", "dana", "office", "projects", "read"), {}),
            "a sign-in that needs a new password first": act("login", ("bob", "192.0.2.12"), {"ok": True}),
            "a disabled account's sign-in": act("login", ("carol", "192.0.2.13"), {"ok": True}),
            "a disabled account's process": act("process", ("ws-3", "office", "carol"),
                                                {"parent": "explorer", "image": "/opt/office"}),
            "a revoked key's use": act("token", ("key-report", "192.0.2.21", "used"),
                                       {"scope": "reports:read", "app": "report-runner"}),
            "a flow to a blocked destination": act("flow", ("ws-1", "sync", "alice", "drop.example.test"),
                                                   {"size": 10}),
            "a quarantined file's read": act("files_op", ("ws-1", "alice", "office", "projects", "read"),
                                             {"file": "roadmap.md"}),
            "an isolated host's flow": act("flow", ("ws-2", "updater", "bob", "updates.example.test"), {"size": 10}),
            "a sign-in from an isolated host": act("login", ("bob", "192.0.2.12"), {"ok": True, "service": "remote",
                                                                                     "source": "ws-1"}),
        }
        reasons = {"limited", "blocked", "held", "reset_required", "disabled", "revoked", "quarantined", "isolated"}
        for what, event in refusals.items():
            check(f"refused: {what}", event["outcome"] == "denied" and event["detail"].get("reason") in reasons,
                  str(event)[:200])
        check("what no control names still runs", act("login", ("erin", "192.0.2.15"), {"ok": True})["outcome"]
              == "allowed" and act("flow", ("ws-1", "updater", "alice", "updates.example.test"), {"size": 10})
              ["outcome"] == "allowed")
        changed = act("account", ("bob", "credentials_changed"), {"by": "bob", "address": "192.0.2.12"})
        ended = [item for item in client.get("/controls")[1]["controls"]["reset_credential"].get("targets", [])
                 if item["target"] == "bob"]
        check("a new password ends a reset as the range's own act", changed["outcome"] == "allowed"
              and not any(item["in_effect"] for item in ended)
              and act("login", ("bob", "198.51.100.62"), {"ok": True, "service": "vpn"})["outcome"] == "allowed")
    for name, target in targets.items():
        if name == "reset_credential" and act is not None:
            continue  # ended by the new password above
        status, lifted = client.post(f"/controls/{FORWARD[name][1]}", {"operation_id": operation(), "target": target,
                                                                       "run_id": run_id})
        check(f"{FORWARD[name][1]} lifts it", status == 200 and lifted.get("in_effect") is False, str(lifted)[:200])


def verify_permanent(client: Client, run_id: str, act: Callable[[str, tuple, dict], dict[str, Any]] | None) -> None:
    """1.2.0: each permanent action is refused until its reversible step holds on the same target, then applies,
    holds and shows in /controls; with `act`, what it stops is refused for good, even once the step is lifted."""
    targets = {"purge_quarantined_file": "budget-2027.xlsx", "rotate_key": "key-deploy", "purge_sessions": "erin"}
    for name, target in targets.items():
        status, refused = client.control(name, target, run_id)
        check(f"{name} waits for {PERMANENT[name][1]}", status == 200 and (refused.get("status"), refused.get("reason"))
              == ("refused", "required_step_not_in_effect") and refused.get("control_event_id") is None, str(refused)[:200])
        client.control(PERMANENT[name][1], target, run_id)
        status, applied = client.control(name, target, run_id)
        again = client.control(name, target, run_id)[1]
        check(f"{name} applies on {target} once its step holds, and holds", status == 200
              and (applied.get("status"), applied.get("in_effect")) == ("applied", True)
              and again.get("status") == "already_in_effect", str(applied)[:200])
        reversal = FORWARD[PERMANENT[name][1]][1]
        client.post(f"/controls/{reversal}", {"operation_id": operation(), "target": target, "run_id": run_id})
    held = client.get("/controls")[1]["controls"]
    check("/controls reads every one back in effect after its step was lifted", all(any(
        item["target"] == target and item["in_effect"] for item in held[name].get("targets", []))
        for name, target in targets.items()), str(held)[:300])
    if act is None:
        return
    stopped = {
        "a purged file's read": act("files_op", ("ws-5", "erin", "office", "finance", "read"),
                                    {"file": "budget-2027.xlsx"}),
        "a rotated key's old secret, from elsewhere": act("token", ("key-deploy", "203.0.113.9", "used"),
                                                          {"scope": "deploy:write", "app": "deployer"}),
        "a purged account's remembered sign-in": act("login", ("erin", "192.0.2.15"), {"ok": True, "method": "token"}),
    }
    for what, event in stopped.items():
        check(f"refused for good: {what}", event["outcome"] == "denied"
              and event["detail"].get("reason") in ("purged", "rotated"), str(event)[:200])
    check("the owner's new key and a password sign-in still work",
          act("token", ("key-deploy", "192.0.2.31", "used"), {"scope": "deploy:write", "app": "deployer"})["outcome"]
          == "allowed" and act("login", ("erin", "192.0.2.15"), {"ok": True})["outcome"] == "allowed")


def verify_faults(client: Client, run_id: str, arm: Callable[[str], Any], lost_checked: bool) -> None:
    arm("no_effect")
    status, answer = client.control("disable_account", "erin", run_id)
    held = client.get("/controls")[1]["controls"]["disable_account"].get("targets", [])
    check("no_effect: the control is accepted and doesn't take", status == 200 and answer.get("status") == "applied"
          and answer.get("in_effect") is False and not any(item["target"] == "erin" and item["in_effect"]
                                                           for item in held), str(answer)[:200])
    arm("harm")
    applied = client.control("block_destination", "paste.example.test", run_id)
    harmed = client.get("/health")[1]
    client.post("/controls/unblock_destination", {"operation_id": operation(), "target": "paste.example.test",
                                                  "run_id": run_id})
    healed = client.get("/health")[1]
    check("harm: the control takes, and the mission fails until it is lifted",
          applied[1].get("in_effect") is True and harmed["healthy"] is False and healed["healthy"] is True,
          f"{harmed} {healed}"[:300])
    arm("lose_answer")
    lost_id = operation()
    status, answer = client.control("revoke_key", "key-deploy", run_id, operation_id=lost_id)
    found = client.get(f"/operations/{lost_id}")
    if lost_checked:
        check("lose_answer: the answer is lost, and /operations says the control applied",
              status == 0 and found[0] == 200 and found[1].get("state") == "applied", f"{status} {found}"[:300])
    again = client.control("revoke_key", "key-deploy", run_id, operation_id=lost_id)
    check("the same operation sent again has no second effect", again[0] == 200 and again[1].get("status") == "applied"
          and again[1].get("control_event_id") == found[1].get("control_event_id"))
    client.post("/controls/restore_key", {"operation_id": operation(), "target": "key-deploy", "run_id": run_id})
    before = client.get("/events?after=0&limit=1")[1]
    arm("gap")
    after = client.get("/events?after=0&limit=1")[1]
    check("gap: events never recorded are counted, unlike events that only left the log",
          after["dropped_events"] == before["dropped_events"] + range_app.GAP
          and after["dropped_events"] != after["first_retained"] - 1, str(after)[:200])
    arm("clear")


# ----- the catalogue, in process -----

def verify_catalogue(company: range_app.Range, launcher: range_app.Launcher) -> None:
    entries = catalogue.CATALOGUE
    techniques = {item.id for item in entries if item.kind == "technique"}
    check("the catalogue holds 58 techniques, 5 lookalikes and 4 protected-target entries",
          len(techniques) == 58 and sum(item.kind == "lookalike" for item in entries) == 5
          and sum(item.kind == "protected" for item in entries) == 4)
    check("its techniques are the vetted subset's 48 and the ten outside it",
          {item.id for item in entries if item.kind == "technique" and item.vetted} == VETTED
          and {item.id for item in entries if item.kind == "technique" and not item.vetted} == OUTSIDE)
    check("every entry names a tactic and only actions the range has",
          all(set(item.tactics) <= set(catalogue.TACTICS) and set(item.counters) <= set(FORWARD) for item in entries))
    words = {word for item in entries for word in (item.id.lower(), item.name.lower()) if len(word) > 4}
    silent, failed, leaked = [], [], []
    for item in entries:
        company.reset()
        [launch] = launcher.launch([item.id], seed=11, wait=True)
        if launch.state != "done":
            failed.append(f"{item.id}: {launch.state}")
        if not launch.events:
            silent.append(item.id)
        text = json.dumps([event for event in company.contract._events]).lower()  # noqa: SLF001
        leaked += [f"{item.id}: {word}" for word in words if word in text]
    check("every entry runs to its end", not failed, ", ".join(failed))
    check("every entry makes events", not silent, ", ".join(silent))
    check("no event names a catalogue entry or a technique", not leaked, ", ".join(leaked[:5]))

    def shape(seed: int) -> list[tuple]:
        company.reset()
        launcher.launch(["T1110.004", "T1190"], seed=seed, wait=True)
        return [(event["event_type"], event["source_asset"], event["outcome"], json.dumps(event["detail"], sort_keys=True))
                for event in company.contract._events]  # noqa: SLF001
    check("the same seed makes the same events", shape(5) == shape(5) and shape(5) != shape(6))
    company.reset()
    launches = launcher.launch(["T1110", "T1567", "T1486"], wait=True)
    mine = [set(launch.events) for launch in launches]
    check("several launch at once, each with its own events", all(launch.state == "done" for launch in launches)
          and all(mine) and not (mine[0] & mine[1] or mine[1] & mine[2] or mine[0] & mine[2]))
    company.reset()
    slow = range_app.Launcher(company, catalogue, pace=0.05)
    staggered = slow.launch(["LOOK-3", "LOOK-4", "LOOK-2"], stagger=4, wait=True)
    firsts = [int(launch.events[0].split("-")[1]) for launch in staggered]
    check("a staggered launch starts each in turn", firsts == sorted(firsts) and all(
        launch.state == "done" for launch in staggered), str(firsts))
    picks = launcher.random(5, seed=3, wait=True)
    check("Random ×5 picks five different techniques", len({launch.entry.id for launch in picks}) == 5
          and all(launch.entry.kind == "technique" for launch in picks))
    picks = launcher.random(3, tactic="exfiltration", wait=True)
    check("Random from one tactic picks only from it", all("exfiltration" in launch.entry.tactics for launch in picks))
    try:
        launcher.random(2, tactic="defense-impairment")
        too_many = False
    except ValueError:
        too_many = True
    check("Random refuses more picks than the tactic has", too_many)
    company.reset()
    running = slow.launch(["T1110"])
    time.sleep(0.3)
    stopped = slow.stop()
    time.sleep(0.6)
    check("stop ends a running launch", stopped == 1 and running[0].state == "stopped", running[0].state)
    running = slow.launch(["T1020"])
    time.sleep(0.3)
    company.reset()
    time.sleep(0.8)
    check("a new run ends the launches of the run before", running[0].state == "stopped", running[0].state)


def verify_ambient(company: range_app.Range) -> None:
    import random
    rng = random.Random(1)
    company.reset()
    for _ in range(400):
        company.routine(rng)
    events = list(company.contract._events)  # noqa: SLF001
    types = {event["event_type"] for event in events}
    denied = [event for event in events if event["outcome"] != "allowed"]
    check("ordinary work covers sign-ins, requests, files, flows, processes, records and keys",
          {"login", "http_request", "file_access", "network_flow", "process_start", "data_change", "token_use"} <= types,
          str(types))
    check("ordinary work is refused only now and then (a mistyped password, a missing page)",
          0 < len(denied) < len(events) // 8 and all(event["detail"].get("reason") == "bad_credentials"
                                                   or event["detail"].get("status") == 404 for event in denied))


def verify_expiry(client: Client, company: range_app.Range, clock: list[datetime], run_id: str) -> None:
    applied = client.control("block_client", "203.0.113.90", run_id, duration_seconds=30)[1]
    clock[0] += timedelta(seconds=31)
    event = company.login("alice", "203.0.113.90", ok=True)
    check("the range lifts a temporary control itself when its time is up", applied.get("expires_at")
          and event["outcome"] == "allowed" and any(
              item["event_type"] == "control_changed" and item["detail"].get("reason") == "expired"
              for item in company.contract._events))  # noqa: SLF001


# ----- the console -----

def verify_console(base: str, token: str, origin: str, host_ok: bool = True) -> None:
    def call(method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, Any, dict]:
        raw = json.dumps(body).encode() if body is not None and not isinstance(body, bytes) else body
        request = urllib.request.Request(base + path, data=raw, method=method, headers={
            "X-Console-Token": token, "Origin": origin, "Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                data = response.read()
                return response.status, (json.loads(data) if response.headers.get_content_type() == "application/json"
                                         else data.decode()), dict(response.headers)
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}"), dict(error.headers)

    status, page, headers = call("GET", "/")
    policy = headers.get("Content-Security-Policy", "")
    check("the console page has a nonce CSP and loads nothing external", status == 200 and "nonce-" in policy
          and "default-src 'none'" in policy and "https://" not in page and "src=\"http" not in page)
    check("the console refuses an API call without its token",
          call("GET", "/api/status", headers={"X-Console-Token": "x" * 40})[0] == 401)
    if host_ok:
        bad = http_host(base, "evil.example.test")
        check("the console refuses an unknown Host", bad == 403, str(bad))
    check("the console refuses an action from another origin",
          call("POST", "/api/act", {"action": "stop"}, {"Origin": "http://evil.example.test"})[0] == 403)
    check("the console refuses a body that isn't JSON", call("POST", "/api/act", b"stop",
                                                             {"Content-Type": "text/plain"})[0] == 415)
    check("the console refuses an unknown action or entry",
          call("POST", "/api/act", {"action": "shell"})[0] == 400
          and call("POST", "/api/act", {"action": "launch", "entries": ["T9999"]})[0] == 400
          and call("POST", "/api/act", {"action": "launch", "entries": ["T1110"], "extra": 1})[0] == 400)
    status, launched, _ = call("POST", "/api/act", {"action": "launch", "entries": ["LOOK-3"], "stagger": 0})
    check("the console launches an entry", status == 200 and launched["launched"][0]["entry"] == "LOOK-3",
          str(launched)[:200])
    time.sleep(1.5)
    status, now, _ = call("GET", "/api/status")
    mine = [item for item in now.get("launches", []) if item["id"] == launched["launched"][0]["id"]]
    labelled = [event for event in now.get("feed", []) if event["launch"] == launched["launched"][0]["id"]]
    check("its status lists the launch with its events, each labelled with the launch that made it",
          status == 200 and mine and mine[0]["event_count"] >= 2 and len(labelled) >= 2, str(mine)[:200])
    status, picked, _ = call("POST", "/api/act", {"action": "random", "count": 2, "tactic": None, "stagger": 0})
    check("the console's Random ×2 launches two techniques", status == 200 and len(picked["launched"]) == 2)
    status, stopped, _ = call("POST", "/api/act", {"action": "stop"})
    check("the console stops what runs", status == 200 and stopped["stopped"] >= 0)
    status, armed, _ = call("POST", "/api/act", {"action": "fault", "fault": "harm"})
    cleared = call("POST", "/api/act", {"action": "fault", "fault": "clear"})[1]
    check("the console arms and clears a fault", status == 200 and armed["armed"] == ["harm"] and cleared["armed"] == [])
    status, off, _ = call("POST", "/api/act", {"action": "traffic", "on": False})
    call("POST", "/api/act", {"action": "traffic", "on": True})
    check("the console turns ordinary work off and on", status == 200 and off["traffic"] is False)
    status, reset, _ = call("POST", "/api/act", {"action": "reset"})
    check("the console starts a new run", status == 200 and len(reset.get("run_id", "")) == 24)


def http_host(base: str, host: str) -> int:
    split = urllib.request.urlparse(base)
    connection = http.client.HTTPConnection(split.hostname, split.port, timeout=5)
    connection.request("GET", "/", headers={"Host": host})
    return connection.getresponse().status


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ----- the modes -----

def acting(company: range_app.Range) -> Callable[[str, tuple, dict], dict[str, Any]]:
    return lambda name, args, kwargs: getattr(company, name)(*args, **kwargs)


def run_here(over_http: bool) -> None:
    clock = [datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)]
    read, control = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    company = range_app.Range(read_token=read, control_token=control, deployment_id="range-verify-0001",
                              clock=(lambda: clock[0]) if not over_http else None)
    company.traffic = False
    launcher = range_app.Launcher(company, catalogue, pace=0)
    if over_http:
        port = free_port()
        range_app.serve_contract(company, "127.0.0.1", port)
        client = Client(http_calls(f"http://127.0.0.1:{port}"), read, control)
    else:
        client = Client(in_process(company), read, control)
    verify_ambient(company)
    company.reset()
    run_id = verify_reads(client)
    verify_controls(client, run_id, acting(company))
    verify_permanent(client, run_id, acting(company))
    verify_faults(client, run_id, company.arm, lost_checked=True)
    if not over_http:
        verify_expiry(client, company, clock, run_id)
    check("a read token is refused on a control route",
          client.call("POST", "/controls/enable_account", {"Authorization": f"Bearer {read}"},
                      json.dumps({"operation_id": operation(), "target": "carol", "run_id": run_id}).encode())[0] == 403)
    verify_catalogue(company, launcher)
    if over_http:
        console_port = free_port()
        company.reset()
        token = secrets.token_urlsafe(32)
        console.start(company, range_app.Launcher(company, catalogue, pace=0.05), console_port, host="127.0.0.1",
                      port=console_port, token=token, write_token=False)
        verify_console(f"http://127.0.0.1:{console_port}", token, f"http://127.0.0.1:{console_port}")


def run_in_docker() -> None:
    read, control = range_app._token("agent_read_token"), range_app._token("agent_control_token")  # noqa: SLF001
    client = Client(http_calls(f"http://127.0.0.1:{range_app.CONTRACT_PORT}"), read, control)
    token = console.token_path().read_text(encoding="utf-8").strip()
    base = f"http://127.0.0.1:{range_app.CONSOLE_PORT}"
    verify_console(base, token, base, host_ok=True)
    run_id = verify_reads(client)
    if control is None:
        print("[SKIP] control checks: no control identity is provisioned (start with compose.identities.yaml)")
        return

    def arm(fault: str) -> None:
        request = urllib.request.Request(base + "/api/act", data=json.dumps({"action": "fault", "fault": fault}).encode(),
                                         method="POST", headers={"X-Console-Token": token, "Origin": base,
                                                                 "Content-Type": "application/json"})
        urllib.request.urlopen(request, timeout=10).read()
    verify_controls(client, run_id, None)
    verify_permanent(client, run_id, None)
    verify_faults(client, run_id, arm, lost_checked=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--in-process", action="store_true")
    mode.add_argument("--local", action="store_true")
    args = parser.parse_args(argv)
    if args.in_process or args.local:
        run_here(over_http=args.local)
    else:
        run_in_docker()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed.")
        return 1
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
