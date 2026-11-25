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
CONTRACT_VERSION = "1.0.0"
SCHEMAS = Path(__file__).resolve().parent / "schemas"
ROUTES = ("ready", "capabilities", "events", "health", "controls", "metrics", "operation",
          "control-request", "control-result", "probe-request", "probe-result", "error")

__all__ = ["CONTRACT", "CONTRACT_VERSION", "ROUTES", "SCHEMAS", "check", "schema"]
# The helper (O13a): `from contract_kit.system import ContractSystem, Action, Probe, Health, Refused`
# and `from contract_kit.listener import serve`. They import this module, so they aren't imported here.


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
