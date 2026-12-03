"""contract_kit: the agent contract's schemas and validator, and the helper a Python system imports
to serve the contract (decision D19; O4, O13a).

The standard library alone loads it. A system vendors this package at an agent commit, with its
hashes in `SOURCE.json`; it never imports anything else from the agent. The canonical contract is
docs/contracts/agent-contract-v1/ in the agent repository; `schemas/` here is its copy, which a
test keeps identical.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from contract_kit.validate import check_schema, validate

CONTRACT = "agent-contract"
CONTRACT_VERSION = "1.4.0"
MAX_EVENTS_WAIT = 5  # 1.4.0: the longest `wait`, in seconds, a read of /events may ask for
SCHEMAS = Path(__file__).resolve().parent / "schemas"
ROUTES = ("ready", "capabilities", "events", "health", "controls", "metrics", "operation",
          "control-request", "control-result", "probe-request", "probe-result", "error")

__all__ = ["CONTRACT", "CONTRACT_VERSION", "MAX_EVENTS_WAIT", "ROUTES", "SCHEMAS", "STANDARD_EVENTS", "check", "schema",
           "standard_problem"]
# The helper (O13a): `from contract_kit.system import ContractSystem, Action, Probe, Health, Refused`
# and `from contract_kit.listener import serve`. They import this module, so they aren't imported here.

# The standard event types (1.1.0, D32): one meaning and one shape whatever system reports them, so
# one detection rule reads every source. Each names its outcomes, the detail fields it must carry
# and those it may, with their JSON types; a system may add other fields.
STANDARD_EVENTS: dict[str, dict[str, Any]] = {
    "login": {"outcomes": ("allowed", "denied", "failed"),
              "detail": {"user": (str, type(None)), "address": (str,)},
              "optional": {"method": (str,)}},
}


def standard_problem(event: dict[str, Any]) -> str | None:
    """Why an event of a standard type breaks its shape, or None (also for any other type)."""
    event_type = event.get("event_type")
    shape = STANDARD_EVENTS.get(event_type) if type(event_type) is str else None
    if shape is None:
        return None
    if event.get("outcome") not in shape["outcomes"]:
        return f"a {event['event_type']} event's outcome is one of {', '.join(shape['outcomes'])}"
    given = event.get("detail")
    detail: dict[str, Any] = given if type(given) is dict else {}
    for name, types in shape["detail"].items():
        if name not in detail or type(detail[name]) not in types:
            return f"a {event['event_type']} event's detail names {', '.join(shape['detail'])}"
    for name, types in shape["optional"].items():
        if name in detail and type(detail[name]) not in types:
            return f"a {event['event_type']} event's {name} is a string"
    return None


@lru_cache(maxsize=None)
def schema(name: str) -> dict[str, Any]:
    """One of the contract's schemas, checked to use only the validator's subset."""
    if name not in ROUTES:
        raise ValueError(f"No contract schema named {name!r}.")
    loaded = json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))
    check_schema(loaded)
    return loaded


def check(instance: Any, name: str) -> Any:
    """`instance` if it is a valid `name` answer or request; ValueError otherwise."""
    validate(instance, schema(name))
    return instance
