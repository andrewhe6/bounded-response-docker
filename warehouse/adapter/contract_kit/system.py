"""Serve the agent contract 1.0.0 from a Python system (O13a): its state, and one request handler.

A system describes itself once (its actions with exact targets and reversals, its probes, its
counters, its business functions) and then, while it runs, records events and counts work. The
kit answers every route of the contract from that, under the read and control identities, and
checks each answer against the contract's schema before it leaves (a shape outside the contract
fails closed, as `503 unavailable`). `handle()` is transport-free, so a test can call it directly;
`contract_kit.listener.serve` puts it on HTTP listeners.

What the kit guarantees, whatever the system does:

- A control names its action's exact target and the current run, or nothing changes.
- The same `operation_id` with the same request returns the first answer and has no second
  effect; with another request it is refused. `/operations/{id}` answers what it did.
- Every applied control and reversal records a `control_changed` event the answer names.
- No token, exception text or field the contract doesn't define appears in an answer.

Standard library only.
"""

from __future__ import annotations

import hmac
import json
import re
import secrets
import threading
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from contract_kit import CONTRACT, CONTRACT_VERSION, check

NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
OPERATION = re.compile(r"^OP-[0-9A-F]{12}$")
KINDS = frozenset({"restrict_flow", "block_destination", "revoke_credential", "disable_account", "isolate_host",
                   "failover", "degrade", "repair"})
OUTCOMES = frozenset({"observed", "allowed", "denied", "failed", "changed"})
MAX_BODY = 4096
MAX_OPERATIONS = 1000
MAX_SERIES = 64


class Refused(Exception):
    """Raised by a system's switch or probe to refuse, with a short reason code (`[a-z_]`)."""

    def __init__(self, reason: str = "refused") -> None:
        super().__init__(reason)
        self.reason = reason if re.fullmatch(r"[a-z][a-z_]{0,39}", reason) else "refused"


@dataclass(frozen=True)
class Action:
    """One control. `switch(on)` applies it (`True`) or lifts it (`False`) on the exact target and
    returns nothing; `state()` says whether it is in effect. A repair (`kind="repair"`) has no
    state and no reversal: `switch(True)` performs it once."""
    name: str
    kind: str
    target: str
    description: str
    disruption: int
    switch: Callable[[bool], None]
    state: Callable[[], bool] | None = None
    reversal: str | None = None
    reversal_description: str = "Lift the control."


@dataclass(frozen=True)
class Probe:
    """Exercises one activity once and returns `allowed`, `denied` or `failed`; it records its own
    events (through `ContractSystem.record`) and changes no control."""
    name: str
    description: str
    run: Callable[[], str]


@dataclass
class _Operation:
    fingerprint: tuple
    answer: dict[str, Any]
    action: str | None


@dataclass
class Health:
    """What `/health` says; `business_count` is the cumulative business work the dashboard rates."""
    healthy: bool
    requirement: str
    services: dict[str, bool]
    business_count: int | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _error(status: int, code: str, message: str) -> tuple[int, dict[str, Any]]:
    return status, {"error": code, "message": message}


@dataclass
class ContractSystem:
    """One system's side of the agent contract."""

    system: str
    event_prefix: str
    deployment_id: str
    business_unit: str
    health: Callable[[], Health]
    control_token: str
    read_token: str | None = None
    retained_events: int = 1024
    functions: list[dict[str, str]] = field(default_factory=list)
    counters: list[dict[str, Any]] = field(default_factory=list)
    event_types: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", self.system):
            raise ValueError("A system name is short and lowercase.")
        if not re.fullmatch(r"[a-z][a-z0-9]{1,7}", self.event_prefix):
            raise ValueError("An event prefix is 2-8 lowercase letters or digits.")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{3,63}", self.deployment_id):
            raise ValueError("A deployment ID is 4-64 letters, digits or hyphens.")
        for token in (self.control_token, self.read_token):
            if token is not None and (type(token) is not str or len(token) < 16):
                raise ValueError("A token is at least 16 characters.")
        if self.read_token is not None and hmac.compare_digest(self.read_token, self.control_token):
            raise ValueError("The read and control identities must differ.")
        self._lock = threading.RLock()
        self._actions: dict[str, Action] = {}
        self._reversals: dict[str, str] = {}   # reversal name -> forward name
        self._probes: dict[str, Probe] = {}
        self._operations: OrderedDict[str, _Operation] = OrderedDict()
        self._changed: dict[str, str] = {}     # forward action -> its last control event, this run
        self.run_id: str | None = None
        self._events: deque[dict[str, Any]] = deque()
        self._sequence = 0
        self._evicted = 0
        self._metrics: dict[tuple[str, tuple[tuple[str, str], ...]], int] = {}
        self.event_types = sorted({*self.event_types, "control_changed"})

    # ----- describing the system -----

    def add_action(self, action: Action) -> None:
        names = (action.name, action.reversal) if action.reversal else (action.name,)
        if (not all(NAME.fullmatch(name) for name in names) or action.kind not in KINDS
                or not 0 <= action.disruption <= 9 or not 0 < len(action.target) <= 200
                or (action.kind == "repair") != (action.state is None) or (action.kind == "repair" and action.reversal)
                or any(name in self._actions or name in self._reversals for name in names)):
            raise ValueError(f"Invalid or duplicate action {action.name!r}.")
        self._actions[action.name] = action
        if action.reversal:
            self._reversals[action.reversal] = action.name

    def add_probe(self, probe: Probe) -> None:
        if not NAME.fullmatch(probe.name) or probe.name in self._probes:
            raise ValueError(f"Invalid or duplicate probe {probe.name!r}.")
        self._probes[probe.name] = probe

    # ----- while it runs -----

    def new_run(self) -> str:
        """A reset: a new run, an empty event log and zeroed counters. The system lifts its own
        controls before it calls this."""
        with self._lock:
            self.run_id = secrets.token_hex(12)
            self._events.clear()
            self._sequence = self._evicted = 0
            self._metrics.clear()
            self._changed.clear()
            return self.run_id

    def record(self, event_type: str, source_asset: str, outcome: str = "observed", **detail: Any) -> dict[str, Any]:
        """Record one event in the current run; ValueError if it is outside the contract."""
        with self._lock:
            if self.run_id is None:
                raise ValueError("No run is active.")
            if event_type not in self.event_types or outcome not in OUTCOMES:
                raise ValueError("An event type the capabilities don't list, or an unknown outcome.")
            event = {"event_id": f"{self.event_prefix}-{self._sequence + 1:06d}", "sequence": self._sequence + 1,
                     "timestamp": _now(), "event_type": event_type, "source_asset": source_asset,
                     "outcome": outcome, "detail": dict(detail)}
            check({"deployment_id": self.deployment_id, "run_id": self.run_id, "latest_sequence": 1,
                   "first_retained": 1, "dropped_events": 0, "truncated": False, "events": [event]}, "events")
            self._sequence += 1
            self._events.append(event)
            while len(self._events) > self.retained_events:
                self._events.popleft()
                self._evicted += 1
            return event

    def count(self, series: str, value: int = 1, **labels: str) -> None:
        """Add to one labeled cumulative counter of the current run."""
        if not NAME.fullmatch(series) or type(value) is not int or value < 0 or len(labels) > 6:
            raise ValueError("Invalid counter.")
        key = (series, tuple(sorted((str(k), str(v)) for k, v in labels.items())))
        with self._lock:
            self._metrics[key] = self._metrics.get(key, 0) + value

    # ----- answering -----

    def handle(self, method: str, target: str, headers: dict[str, str], body: bytes = b"") -> tuple[int, dict[str, Any]]:
        """One request -> (status, JSON answer). Every answer is checked against the contract."""
        try:
            status, answer, schema = self._route(method, target, {k.lower(): v for k, v in headers.items()}, body)
        except Exception:  # noqa: BLE001 - never leak a system's exception text
            return _error(503, "unavailable", "The system couldn't answer.")
        try:
            check(answer, schema)
        except ValueError:
            return _error(503, "unavailable", "The system's answer was outside the contract.")
        return status, answer

    @staticmethod
    def _presents(headers: dict[str, str], token: str | None) -> bool:
        given = headers.get("authorization", "")
        return token is not None and given.startswith("Bearer ") and hmac.compare_digest(given[7:].encode(),
                                                                                       token.encode())

    def _route(self, method: str, target: str, headers: dict[str, str], body: bytes) -> tuple[int, dict, str]:
        parts = urlsplit(target)
        path, query = parts.path, parse_qs(parts.query, keep_blank_values=True)
        reads = {"/ready", "/capabilities", "/events", "/health", "/controls", "/metrics"}
        is_read = method == "GET" and (path in reads or path.startswith("/operations/"))
        is_control = method == "POST" and (path.startswith("/controls/") or path.startswith("/probes/"))
        if not (is_read or is_control):
            return (*_error(404, "not_found", "No such route."), "error")
        # A read token is refused on a control route, and a control token on a read route.
        token = self.read_token if is_read else self.control_token
        other = self.control_token if is_read else self.read_token
        if self._presents(headers, other):
            return (*_error(403, "forbidden", "That identity can't use this route."), "error")
        if token is not None and not self._presents(headers, token):
            return (*_error(401, "unauthorized", "A valid bearer token is required."), "error")
        if path != "/events" and query:
            return (*_error(400, "invalid_request", "No query is accepted here."), "error")
        with self._lock:
            if is_read:
                return self._read(path, query)
            return self._control(path, body)

    # ----- reads -----

    def _bound(self, answer: dict[str, Any]) -> dict[str, Any]:
        return {"deployment_id": self.deployment_id, "run_id": self.run_id, **answer}

    def _read(self, path: str, query: dict[str, list[str]]) -> tuple[int, dict, str]:
        if path == "/ready":
            return 200, {"contract": CONTRACT, "contract_version": CONTRACT_VERSION, "system": self.system,
                         "deployment_id": self.deployment_id, "run_id": self.run_id, "ready": self.run_id is not None,
                         "read_identity": "none" if self.read_token is None else "bearer", "time": _now()}, "ready"
        if path == "/capabilities":
            return 200, self._bound(self._capabilities()), "capabilities"
        if path.startswith("/operations/"):
            return self._operation(path.removeprefix("/operations/"))
        if self.run_id is None:
            return (*_error(503, "no_run", "No run is active."), "error")
        if path == "/events":
            return self._events_page(query)
        if path == "/health":
            health = self.health()
            return 200, self._bound({
                "healthy": bool(health.healthy), "mission": {"requirement": health.requirement, "met": bool(health.healthy)},
                "services": {name: {"available": bool(up)} for name, up in health.services.items()},
                "business": {"count": health.business_count, "unit": self.business_unit},
                "telemetry": {"healthy": True, "retained_events": len(self._events), "dropped_events": self._evicted}}), "health"
        if path == "/controls":
            return 200, self._bound({"controls": {
                name: {"target": action.target, "in_effect": bool(action.state()), "changed_event": self._changed.get(name)}
                for name, action in self._actions.items() if action.state is not None}}), "controls"
        series = [{"name": name, "labels": dict(labels), "value": value}
                  for (name, labels), value in sorted(self._metrics.items())]
        return 200, self._bound({"series": series[:MAX_SERIES], "truncated": len(series) > MAX_SERIES}), "metrics"

    def _capabilities(self) -> dict[str, Any]:
        actions = []
        for action in self._actions.values():
            actions.append({"name": action.name, "kind": action.kind, "target": action.target,
                            "reversal": action.reversal, "reverses": None, "disruption": action.disruption,
                            "description": action.description})
        for reversal, forward in self._reversals.items():
            action = self._actions[forward]
            actions.append({"name": reversal, "kind": "reversal", "target": action.target, "reversal": None,
                            "reverses": forward, "disruption": 0, "description": action.reversal_description})
        return {"actions": actions,
                "probes": [{"name": probe.name, "description": probe.description} for probe in self._probes.values()],
                "event_types": list(self.event_types), "counters": list(self.counters), "functions": list(self.functions),
                "limits": {"events_page": 100, "retained_events": self.retained_events, "series": MAX_SERIES}}

    def _events_page(self, query: dict[str, list[str]]) -> tuple[int, dict, str]:
        if set(query) - {"after", "limit"} or any(len(values) != 1 for values in query.values()):
            return (*_error(400, "invalid_request", "Only after and limit are accepted."), "error")
        try:
            after = int(query.get("after", ["0"])[0])
            limit = int(query.get("limit", ["100"])[0])
        except ValueError:
            return (*_error(400, "invalid_request", "after and limit are integers."), "error")
        if not 0 <= after <= 10**12 or not 1 <= limit <= 100:
            return (*_error(400, "invalid_request", "after is 0 or more, and limit 1-100."), "error")
        newer = [event for event in self._events if event["sequence"] > after]
        return 200, self._bound({
            "latest_sequence": self._sequence,
            "first_retained": self._events[0]["sequence"] if self._events else self._sequence + 1,
            "dropped_events": self._evicted, "truncated": len(newer) > limit,
            "events": [json.loads(json.dumps(event)) for event in newer[:limit]]}), "events"

    def _operation(self, operation_id: str) -> tuple[int, dict, str]:
        if not OPERATION.fullmatch(operation_id):
            return (*_error(400, "invalid_request", "Not an operation ID."), "error")
        found = self._operations.get(operation_id)
        state, action, target, event, in_effect = "not_found", None, None, None, None
        if found is not None:
            action = found.action
            if "status" in found.answer:  # a control
                state = "refused" if found.answer["status"] == "refused" else "applied"
                target, event = found.answer["target"], found.answer["control_event_id"]
                forward = self._actions.get(self._reversals.get(action, action))
                if forward is not None and forward.state is not None:
                    in_effect = bool(forward.state())
            else:  # a probe: it applied nothing
                state = "applied"
        return 200, self._bound({"operation_id": operation_id, "state": state, "action": action, "target": target,
                                 "control_event_id": event, "in_effect": in_effect}), "operation"

    # ----- controls -----

    def _control(self, path: str, body: bytes) -> tuple[int, dict, str]:
        if not 1 <= len(body) <= MAX_BODY:
            return (*_error(400, "invalid_request", "The body is 1-4096 bytes of JSON."), "error")
        try:
            request = json.loads(body)
        except ValueError:
            return (*_error(400, "invalid_request", "The body isn't JSON."), "error")
        is_probe = path.startswith("/probes/")
        name = path.removeprefix("/probes/" if is_probe else "/controls/")
        try:
            check(request, "probe-request" if is_probe else "control-request")
        except ValueError:
            return (*_error(400, "invalid_request", "The request is outside the contract."), "error")
        known = name in self._probes if is_probe else (name in self._actions or name in self._reversals)
        if not known:
            return (*_error(422, "unknown_action", "No such action or probe."), "error")
        fingerprint = ("probe" if is_probe else "control", name, request.get("target"), request["run_id"])
        previous = self._operations.get(request["operation_id"])
        if previous is not None:
            if previous.fingerprint != fingerprint:
                return (*_error(409, "operation_conflict", "That operation ID was used for another request."), "error")
            return 200, previous.answer, "probe-result" if is_probe else "control-result"
        if request["run_id"] != self.run_id:
            return (*_error(409, "stale_run", "That run is not the current one."), "error")
        if is_probe:
            answer = self._probe(name, request)
        else:
            forward = self._actions.get(self._reversals.get(name, name))
            if request["target"] != forward.target:
                return (*_error(422, "invalid_target", "That target isn't the action's exact target."), "error")
            answer = self._apply(name, forward, name == forward.name, request)
        self._operations[request["operation_id"]] = _Operation(fingerprint, answer, name)
        while len(self._operations) > MAX_OPERATIONS:
            self._operations.popitem(last=False)
        return 200, answer, "probe-result" if is_probe else "control-result"

    def _apply(self, name: str, forward: Action, on: bool, request: dict[str, Any]) -> dict[str, Any]:
        answer = {"operation_id": request["operation_id"], "action": name, "target": forward.target,
                  "run_id": request["run_id"], "control_event_id": None}
        before = bool(forward.state()) if forward.state is not None else False
        if forward.state is not None and before == on:
            return {**answer, "status": "already_in_effect", "reason": "no_change", "in_effect": before}
        try:
            forward.switch(on)
        except Refused as refusal:
            return {**answer, "status": "refused", "reason": refusal.reason, "in_effect": before}
        in_effect = bool(forward.state()) if forward.state is not None else False
        event = self.record("control_changed", self.system, "changed", action=name, target=forward.target,
                            operation_id=request["operation_id"], in_effect=in_effect)
        if forward.state is not None:
            self._changed[forward.name] = event["event_id"]
        return {**answer, "status": "applied", "reason": "applied", "control_event_id": event["event_id"],
                "in_effect": in_effect}

    def _probe(self, name: str, request: dict[str, Any]) -> dict[str, Any]:
        start = self._sequence
        try:
            outcome = self._probes[name].run()
        except Refused:
            outcome = "failed"
        if outcome not in {"allowed", "denied", "failed"}:
            outcome = "failed"
        recorded = [event["event_id"] for event in self._events if event["sequence"] > start][:8]
        return {"operation_id": request["operation_id"], "probe": name, "run_id": request["run_id"],
                "outcome": outcome, "event_ids": recorded}
