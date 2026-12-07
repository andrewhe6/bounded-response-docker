"""Serve the agent contract 1.5.0 from a Python system (O13a, Q9, Q17a, T9, SPEED-2, OPT-7): its state, and one request
handler.

A system describes itself once (its actions with their targets and reversals, its probes, its
counters, its business functions) and then, while it runs, records events and counts work. The
kit answers every route of the contract from that, under the read and control identities, and
checks each answer against the contract's schema before it leaves (a shape outside the contract
fails closed, as `503 unavailable`). `handle()` is transport-free, so a test can call it directly;
`contract_kit.listener.serve` puts it on HTTP listeners.

An `Action` has one exact target. A `TargetedAction` (1.1.0) takes its target from the request: a
target of one type and format that the system's own `eligible` check accepts, with bounded integer
parameters. Either may be temporary (`max_duration_seconds`): its request then names a duration,
and the kit lifts the control when the time is up, as the system's own act, with no agent needed
(`sweep`, which every request also runs; a system with its own clock calls it too). A targeted
action may also declare the targets it always refuses (`protected_targets`, 1.2.0): the kit refuses
them before the system's `eligible` check, and `/capabilities` lists them, so an agent's draft
protects them without a person typing them. A read of `/events` may wait for new events (`wait`, 1.4.0): the
kit answers as soon as one is recorded, or once the seconds asked for (at most `MAX_EVENTS_WAIT`) are up.

A forward action may be permanent (1.5.0, decision D74): it has no reversal, and says why (`permanent_reason`).
It is never temporary, and it may name the reversible action that must already be in effect on the same target
(`requires`): until it is, the kit refuses the request (`refused`, reason `required_step_not_in_effect`) and the
switch never runs. A permanent action with one exact target may have no state, as a repair has none.

What the kit guarantees, whatever the system does:

- A control names a target its action accepts and the current run, with parameters inside their
  bounds, or nothing changes.
- The same `operation_id` with the same request returns the first answer and has no second
  effect; with another request it is refused. `/operations/{id}` answers what it did.
- Every applied control, reversal and expiry records a `control_changed` event (an applied one is
  named in its answer), and so does a control the system ends by its own act (`end`, 1.3.0: a person
  did what it asked, such as setting a new password).
- No token, exception text or field the contract doesn't define appears in an answer.

Standard library only.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import re
import secrets
import threading
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from contract_kit import CONTRACT, CONTRACT_VERSION, MAX_EVENTS_WAIT, check, standard_problem

NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
OPERATION = re.compile(r"^OP-[0-9A-F]{12}$")
# 1.3.0 (T9, D52) adds four kinds, each targeted and reversible: refuse one client, end one account's sessions,
# make one account change its password, and put one document out of reach.
KINDS = frozenset({"restrict_flow", "block_destination", "revoke_credential", "disable_account", "isolate_host",
                   "rate_limit", "failover", "degrade", "repair", "block_client", "end_sessions", "reset_credential",
                   "quarantine_file",
                   # 1.5.0 (D74): two kinds for a change with no undo; each is permanent
                   "purge", "rotate_credential"})
PERMANENT_KINDS = frozenset({"purge", "rotate_credential"})
REQUIRED_STEP = "required_step_not_in_effect"  # 1.5.0: a permanent action's reversible step isn't in effect
IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
MAX_TARGETS = 64        # targets one targeted action lists in /controls
MAX_DURATION = 86400
MAX_PARAMETER = 1000000
MAX_PROTECTED = 20      # targets one targeted action declares it always refuses (1.2.0)


def _ip_address(text: str) -> bool:
    try:
        return len(text) <= 45 and str(ipaddress.ip_address(text)) == text
    except ValueError:
        return False


# A targeted action's target formats (1.1.0): the kit checks a request's target against its format
# before the system's own `eligible` check sees it.
FORMATS: dict[str, Callable[[str], bool]] = {"ip_address": _ip_address,
                                             "identifier": lambda text: bool(IDENTIFIER.fullmatch(text))}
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
    state and no reversal: `switch(True)` performs it once. A permanent action (1.5.0) has no reversal and gives
    `permanent_reason`; it may have no state, and may name the reversible action that must be in effect on its target
    first (`requires`)."""
    name: str
    kind: str
    target: str
    description: str
    disruption: int
    switch: Callable[[bool], None]
    state: Callable[[], bool] | None = None
    reversal: str | None = None
    reversal_description: str = "Lift the control."
    max_duration_seconds: int | None = None   # temporary (1.1.0): the kit lifts it when the time is up
    permanent_reason: str | None = None       # 1.5.0: no reversal, and why
    requires: str | None = None               # 1.5.0: the reversible action in effect on the same target first


@dataclass(frozen=True)
class TargetedAction:
    """One control whose target the request names (1.1.0). The target is of `target_type`, matches
    `target_format` (a key of `FORMATS`) and passes the system's own `eligible(target)`, so a
    protected target is refused before `switch` runs. `parameters` maps each parameter's name to
    (minimum, maximum, description); every request names each one. `switch(on, target, parameters)`
    applies the control to that target (`True`) or lifts it (`False`); `state(target)` says whether
    it holds there. A reversal names the same target and no parameters. `protected_targets` (1.2.0)
    are targets the system always refuses, each in `target_format`: refused before `eligible`, and
    listed in `/capabilities`. A permanent one (1.5.0) has no reversal, gives `permanent_reason`, and may name the
    reversible targeted action that must be in effect on the same target first (`requires`)."""
    name: str
    kind: str
    target_type: str
    target_format: str
    target_description: str
    description: str
    disruption: int
    switch: Callable[[bool, str, dict[str, int]], None]
    state: Callable[[str], bool]
    eligible: Callable[[str], bool] = lambda target: True
    parameters: dict[str, tuple[int, int, str]] = field(default_factory=dict)
    max_duration_seconds: int | None = None
    reversal: str | None = None
    reversal_description: str = "Lift the control."
    protected_targets: tuple[str, ...] = ()
    permanent_reason: str | None = None
    requires: str | None = None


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


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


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
    clock: Callable[[], datetime] = field(default=_utc, repr=False, compare=False)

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
        self._arrived = threading.Condition(self._lock)  # 1.4.0: a read that waits is woken by a new event
        self._actions: dict[str, Action | TargetedAction] = {}
        self._reversals: dict[str, str] = {}   # reversal name -> forward name
        self._probes: dict[str, Probe] = {}
        self._operations: OrderedDict[str, _Operation] = OrderedDict()
        self._changed: dict[str, str] = {}     # forward action -> its last control event, this run
        # A targeted action's targets this run, oldest first: target -> its last control event.
        self._held: dict[str, OrderedDict[str, str]] = {}
        # A temporary control in effect: (forward action, target) -> (when it ends, the operation that applied it).
        self._expiry: dict[tuple[str, str], tuple[datetime, str]] = {}
        self._applied_by: dict[tuple[str, str], str] = {}  # (action, target) -> the operation in effect (1.3.0)
        self.run_id: str | None = None
        self._events: deque[dict[str, Any]] = deque()
        self._sequence = 0
        self._evicted = 0
        self._metrics: dict[tuple[str, tuple[tuple[str, str], ...]], int] = {}
        self.event_types = sorted({*self.event_types, "control_changed"})

    # ----- describing the system -----

    def add_action(self, action: Action | TargetedAction) -> None:
        names = (action.name, action.reversal) if action.reversal else (action.name,)
        duration = action.max_duration_seconds
        if (not all(NAME.fullmatch(name) for name in names) or action.kind not in KINDS
                or not 0 <= action.disruption <= 9
                or not 0 < len(action.target_description if isinstance(action, TargetedAction) else action.target) <= 200
                or (duration is not None and (type(duration) is not int or not 1 <= duration <= MAX_DURATION
                                              or action.kind == "repair"))
                or any(name in self._actions or name in self._reversals for name in names)):
            raise ValueError(f"Invalid or duplicate action {action.name!r}.")
        if isinstance(action, TargetedAction):
            bounds = action.parameters
            if (action.kind == "repair" or not NAME.fullmatch(action.target_type) or action.target_format not in FORMATS
                    or len(bounds) > 4 or not all(
                        NAME.fullmatch(name) and type(low) is int and type(high) is int
                        and 0 <= low <= high <= MAX_PARAMETER and 0 < len(text) <= 200
                        for name, (low, high, text) in bounds.items())):
                raise ValueError(f"Invalid targeted action {action.name!r}.")
            protected = action.protected_targets
            if (type(protected) is not tuple or len(protected) > MAX_PROTECTED or len(set(protected)) != len(protected)
                    or not all(type(item) is str and FORMATS[action.target_format](item) for item in protected)):
                raise ValueError(f"Targeted action {action.name!r} protects at most {MAX_PROTECTED} distinct targets, "
                                 "each in its target format.")
            self._held[action.name] = OrderedDict()
        # a repair has no state and no reversal; any other action has a state, except a permanent one (1.5.0)
        elif ((action.kind == "repair" and (action.state is not None or action.reversal))
              or (action.kind != "repair" and action.state is None and action.permanent_reason is None)):
            raise ValueError(f"Invalid or duplicate action {action.name!r}.")
        self._permanent(action)
        self._actions[action.name] = action
        if action.reversal:
            self._reversals[action.reversal] = action.name

    def _permanent(self, action: Action | TargetedAction) -> None:
        """1.5.0 (D74): a permanent action has a permanent kind, no reversal, no duration and its reason; the action it
        `requires` is a reversible one already added, of the same target (or target type and format)."""
        reason, required = action.permanent_reason, action.requires
        if reason is None:
            if action.kind in PERMANENT_KINDS or required is not None:
                raise ValueError(f"Action {action.name!r}: a purge or a rotation, and an action that requires another, "
                                 "is permanent and gives its permanent_reason.")
            return
        if (type(reason) is not str or not 0 < len(reason) <= 200 or action.kind not in PERMANENT_KINDS
                or action.reversal is not None or action.max_duration_seconds is not None):
            raise ValueError(f"Permanent action {action.name!r} has a purge or rotation kind, no reversal and no "
                             "duration, and its reason in at most 200 characters.")
        if required is None:
            return
        step = self._actions.get(required)
        same = step is not None and (
            (isinstance(step, TargetedAction) and isinstance(action, TargetedAction)
             and (step.target_type, step.target_format) == (action.target_type, action.target_format))
            or (isinstance(step, Action) and isinstance(action, Action) and step.target == action.target))
        if not same or step is None or step.reversal is None or step.permanent_reason is not None:
            raise ValueError(f"Permanent action {action.name!r} requires a reversible action of the same target, "
                             "added before it.")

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
            self._expiry.clear()
            self._applied_by.clear()
            for held in self._held.values():
                held.clear()
            self._arrived.notify_all()
            return self.run_id

    def sweep(self) -> list[dict[str, Any]]:
        """Lift every temporary control whose time is up, and record each as a `control_changed`
        event with the reason `expired` and the operation that applied it. This is the system's own
        act: it needs no agent, and every request runs it first. A switch that refuses to lift is
        tried again at the next sweep. Returns the events it recorded."""
        recorded: list[dict[str, Any]] = []
        with self._lock:
            if self.run_id is None:
                return recorded
            now = self.clock()
            for (name, target), (ends, operation_id) in list(self._expiry.items()):
                if ends > now:
                    continue
                action = self._actions[name]
                try:
                    if isinstance(action, TargetedAction):
                        if action.state(target):
                            action.switch(False, target, {})
                        in_effect = bool(action.state(target))
                    else:
                        state = action.state
                        if state is None:  # a repair, which is never temporary
                            continue
                        if state():
                            action.switch(False)
                        in_effect = bool(state())
                except Exception:  # noqa: BLE001 - a switch that can't lift now is tried at the next sweep
                    continue
                del self._expiry[(name, target)]
                event = self.record("control_changed", self.system, "changed", action=name, target=target,
                                    operation_id=operation_id, in_effect=in_effect, reason="expired")
                self._note(action, target, event["event_id"])
                recorded.append(event)
        return recorded

    def end(self, name: str, target: str | None = None, reason: str = "ended") -> dict[str, Any] | None:
        """1.3.0: the system's own act ends one control in effect, as an expiry does: a person did what it
        asked (set a new password, say). The switch lifts it, and a `control_changed` event records it with
        `reason` (`[a-z_]`, at most 40) and the operation that applied it, if the kit knows one. Returns the
        event, or None when the control wasn't in effect."""
        if not re.fullmatch(r"[a-z][a-z_]{0,39}", reason) or reason == "expired":
            raise ValueError("A reason is a short word in lowercase letters and _, other than expired.")
        with self._lock:
            action = self._actions.get(name)
            if action is None or self.run_id is None or action.kind == "repair" or action.permanent_reason:
                raise ValueError(f"No control named {name!r} to end.")
            if isinstance(action, TargetedAction):
                if target is None:
                    raise ValueError(f"{name} takes a target.")
                if not action.state(target):
                    return None
                action.switch(False, target, {})
                in_effect = bool(action.state(target))
            else:
                state = action.state
                if target is not None or state is None:
                    raise ValueError(f"{name} has one exact target.")
                if not state():
                    return None
                action.switch(False)
                target, in_effect = action.target, bool(state())
            key = (name, target)
            applied = self._expiry.pop(key, (None, None))[1] or self._applied_by.pop(key, None)
            event = self.record("control_changed", self.system, "changed", action=name, target=target,
                                operation_id=applied, in_effect=in_effect, reason=reason)
            self._note(action, target, event["event_id"])
            return event

    def _note(self, action: Action | TargetedAction, target: str, event_id: str) -> None:
        """Remember the control event that last changed `action` on `target`, this run."""
        if isinstance(action, TargetedAction):
            held = self._held[action.name]
            held.pop(target, None)
            held[target] = event_id
            while len(held) > MAX_TARGETS:
                held.popitem(last=False)
        elif action.state is not None:
            self._changed[action.name] = event_id

    def _ends(self, action: Action | TargetedAction, target: str) -> dict[str, Any]:
        """A temporary control's `expires_at` field; nothing for one that isn't temporary."""
        if action.max_duration_seconds is None:
            return {}
        held = self._expiry.get((action.name, target))
        return {"expires_at": _stamp(held[0]) if held else None}

    def record(self, event_type: str, source_asset: str, outcome: str = "observed", **detail: Any) -> dict[str, Any]:
        """Record one event in the current run; ValueError if it is outside the contract."""
        with self._lock:
            if self.run_id is None:
                raise ValueError("No run is active.")
            if event_type not in self.event_types or outcome not in OUTCOMES:
                raise ValueError("An event type the capabilities don't list, or an unknown outcome.")
            event = {"event_id": f"{self.event_prefix}-{self._sequence + 1:06d}", "sequence": self._sequence + 1,
                     "timestamp": _stamp(self.clock()), "event_type": event_type, "source_asset": source_asset,
                     "outcome": outcome, "detail": dict(detail)}
            check({"deployment_id": self.deployment_id, "run_id": self.run_id, "latest_sequence": 1,
                   "first_retained": 1, "dropped_events": 0, "truncated": False, "events": [event]}, "events")
            problem = standard_problem(event)
            if problem is not None:
                raise ValueError(f"A standard event keeps its shape: {problem}.")
            self._sequence += 1
            self._events.append(event)
            while len(self._events) > self.retained_events:
                self._events.popleft()
                self._evicted += 1
            self._arrived.notify_all()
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
            self.sweep()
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
                         "read_identity": "none" if self.read_token is None else "bearer",
                         "time": _stamp(self.clock())}, "ready"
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
            return 200, self._bound({"controls": {name: self._control_state(action) for name, action in self._actions.items()
                                                  if isinstance(action, TargetedAction) or action.state is not None}}), "controls"
        series = [{"name": name, "labels": dict(labels), "value": value}
                  for (name, labels), value in sorted(self._metrics.items())]
        return 200, self._bound({"series": series[:MAX_SERIES], "truncated": len(series) > MAX_SERIES}), "metrics"

    def _control_state(self, action: Action | TargetedAction) -> dict[str, Any]:
        if not isinstance(action, TargetedAction):
            in_effect = action.state is not None and bool(action.state())
            return {"target": action.target, "in_effect": in_effect, "changed_event": self._changed.get(action.name),
                    **self._ends(action, action.target)}
        targets = [{"target": target, "in_effect": bool(action.state(target)), "changed_event": event,
                    "expires_at": self._ends(action, target).get("expires_at")}
                   for target, event in self._held[action.name].items()]
        return {"target": action.target_description, "in_effect": any(item["in_effect"] for item in targets),
                "changed_event": targets[-1]["changed_event"] if targets else None, "targets": targets}

    @staticmethod
    def _targeting(action: Action | TargetedAction, *, forward: bool) -> dict[str, Any]:
        """A capability's 1.1.0 fields: how a targeted action's target is named, its parameters, and
        a temporary control's longest duration (a reversal takes neither); and 1.2.0's targets it
        always refuses."""
        fields: dict[str, Any] = {}
        if isinstance(action, TargetedAction):
            fields = {"target_type": action.target_type, "target_format": action.target_format}
            if forward:
                fields["parameters"] = {name: {"type": "integer", "minimum": low, "maximum": high, "description": text}
                                        for name, (low, high, text) in action.parameters.items()}
                if action.protected_targets:
                    fields["protected_targets"] = list(action.protected_targets)
        if forward and action.max_duration_seconds is not None:
            fields["max_duration_seconds"] = action.max_duration_seconds
        if forward and action.permanent_reason is not None:  # 1.5.0
            fields["permanent_reason"] = action.permanent_reason
            if action.requires is not None:
                fields["requires"] = action.requires
        return fields

    def _capabilities(self) -> dict[str, Any]:
        actions = []
        for action in self._actions.values():
            target = action.target_description if isinstance(action, TargetedAction) else action.target
            actions.append({"name": action.name, "kind": action.kind, "target": target,
                            "reversal": action.reversal, "reverses": None, "disruption": action.disruption,
                            "description": action.description, **self._targeting(action, forward=True)})
        for reversal, forward in self._reversals.items():
            action = self._actions[forward]
            target = action.target_description if isinstance(action, TargetedAction) else action.target
            actions.append({"name": reversal, "kind": "reversal", "target": target, "reversal": None,
                            "reverses": forward, "disruption": 0, "description": action.reversal_description,
                            **self._targeting(action, forward=False)})
        return {"actions": actions,
                "probes": [{"name": probe.name, "description": probe.description} for probe in self._probes.values()],
                "event_types": list(self.event_types), "counters": list(self.counters), "functions": list(self.functions),
                "limits": {"events_page": 100, "retained_events": self.retained_events, "series": MAX_SERIES}}

    def _events_page(self, query: dict[str, list[str]]) -> tuple[int, dict, str]:
        if set(query) - {"after", "limit", "wait"} or any(len(values) != 1 for values in query.values()):
            return (*_error(400, "invalid_request", "Only after, limit and wait are accepted."), "error")
        try:
            after = int(query.get("after", ["0"])[0])
            limit = int(query.get("limit", ["100"])[0])
            wait = int(query.get("wait", ["0"])[0])
        except ValueError:
            return (*_error(400, "invalid_request", "after, limit and wait are integers."), "error")
        if not 0 <= after <= 10**12 or not 1 <= limit <= 100 or not 0 <= wait <= MAX_EVENTS_WAIT:
            return (*_error(400, "invalid_request",
                            f"after is 0 or more, limit 1-100, and wait 0-{MAX_EVENTS_WAIT} seconds."), "error")
        if wait and self._sequence <= after:
            # 1.4.0: wait for the next event (or a new run), releasing the lock meanwhile; never past `wait`
            run = self.run_id
            self._arrived.wait_for(lambda: self._sequence > after or self.run_id != run, timeout=wait)
            if self.run_id is None:
                return (*_error(503, "no_run", "No run is active."), "error")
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
        state, action, target, event, in_effect, ends = "not_found", None, None, None, None, {}
        if found is not None:
            action = found.action
            if "status" in found.answer:  # a control
                state = "refused" if found.answer["status"] == "refused" else "applied"
                target, event = found.answer["target"], found.answer["control_event_id"]
                forward = (self._actions.get(self._reversals.get(found.action, found.action))
                           if found.action is not None else None)
                if isinstance(forward, TargetedAction):
                    in_effect = bool(forward.state(target))
                elif forward is not None and forward.state is not None:
                    in_effect = bool(forward.state())
                if forward is not None:
                    ends = self._ends(forward, target)
            else:  # a probe: it applied nothing
                state = "applied"
        return 200, self._bound({"operation_id": operation_id, "state": state, "action": action, "target": target,
                                 "control_event_id": event, "in_effect": in_effect, **ends}), "operation"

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
        fingerprint = ("probe" if is_probe else "control", name, request.get("target"), request["run_id"],
                       json.dumps(request.get("parameters"), sort_keys=True), request.get("duration_seconds"))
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
            forward = self._actions[self._reversals.get(name, name)]
            problem = self._refusal(forward, name == forward.name, request)
            if problem is not None:
                return (*problem, "error")
            answer = self._apply(name, forward, name == forward.name, request)
        self._operations[request["operation_id"]] = _Operation(fingerprint, answer, name)
        while len(self._operations) > MAX_OPERATIONS:
            self._operations.popitem(last=False)
        return 200, answer, "probe-result" if is_probe else "control-result"

    def _refusal(self, forward: Action | TargetedAction, on: bool, request: dict[str, Any]) -> tuple[int, dict] | None:
        """Why a control request can't run (an error answer), or None. A targeted action's target
        has its format, isn't one it declares protected, and passes the system's eligibility; a
        forward request names exactly the action's parameters, each within its bounds, and a
        temporary control's duration; a reversal names neither."""
        target, given = request["target"], request.get("parameters") or {}
        duration: Any = request.get("duration_seconds")
        if isinstance(forward, TargetedAction):
            # Lifting needs only a well-formed target: a target that has since become protected can
            # still be released.
            if not FORMATS[forward.target_format](target) or (on and (target in forward.protected_targets
                                                                      or not forward.eligible(target))):
                return _error(422, "invalid_target", "That target isn't one this action may take.")
            expected = forward.parameters if on else {}
        else:
            if target != forward.target:
                return _error(422, "invalid_target", "That target isn't the action's exact target.")
            expected = {}
        if set(given) != set(expected) or any(
                not expected[name][0] <= value <= expected[name][1] for name, value in given.items()):
            return _error(422, "invalid_parameters", "The parameters aren't the action's, within their bounds.")
        longest = forward.max_duration_seconds
        temporary = on and longest is not None
        if (duration is not None) != temporary or (temporary and longest is not None and duration > longest):
            return _error(422, "invalid_parameters", "A temporary control names a duration within its limit; "
                                                     "no other control names one.")
        return None

    def _apply(self, name: str, forward: Action | TargetedAction, on: bool, request: dict[str, Any]) -> dict[str, Any]:
        targeted = isinstance(forward, TargetedAction)
        target = request["target"] if isinstance(forward, TargetedAction) else forward.target
        parameters = dict(request.get("parameters") or {})

        def state() -> bool:
            if isinstance(forward, TargetedAction):
                return bool(forward.state(target))
            return bool(forward.state()) if forward.state is not None else False

        answer = {"operation_id": request["operation_id"], "action": name, "target": target,
                  "run_id": request["run_id"], "control_event_id": None, **({"parameters": parameters} if parameters else {})}
        stateful = targeted or forward.state is not None
        before = state()
        if stateful and before == on:
            return {**answer, "status": "already_in_effect", "reason": "no_change", "in_effect": before,
                    **self._ends(forward, target)}
        required = self._actions.get(forward.requires) if forward.requires else None
        if required is not None and not (required.state(target) if isinstance(required, TargetedAction)
                                         else required.state is not None and required.state()):
            # 1.5.0: a permanent action only once its reversible step holds on the same target
            return {**answer, "status": "refused", "reason": REQUIRED_STEP, "in_effect": before}
        try:
            if isinstance(forward, TargetedAction):
                forward.switch(on, target, parameters)
            else:
                forward.switch(on)
        except Refused as refusal:
            return {**answer, "status": "refused", "reason": refusal.reason, "in_effect": before,
                    **self._ends(forward, target)}
        in_effect = state()
        detail: dict[str, Any] = {"action": name, "target": target, "operation_id": request["operation_id"],
                                  "in_effect": in_effect}
        if on and in_effect:
            self._applied_by[(forward.name, target)] = request["operation_id"]
        elif not in_effect:
            self._applied_by.pop((forward.name, target), None)
        if on and in_effect and request.get("duration_seconds"):
            self._expiry[(forward.name, target)] = (self.clock() + timedelta(seconds=request["duration_seconds"]),
                                                    request["operation_id"])
            detail["expires_at"] = _stamp(self._expiry[(forward.name, target)][0])
        elif not in_effect:
            self._expiry.pop((forward.name, target), None)
        event = self.record("control_changed", self.system, "changed", **detail)
        self._note(forward, target, event["event_id"])
        return {**answer, "status": "applied", "reason": "applied", "control_event_id": event["event_id"],
                "in_effect": in_effect, **self._ends(forward, target)}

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
