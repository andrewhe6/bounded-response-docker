"""The services version 3 adds (contract 3.0.0): workstation-08, inventory and reporting.

Each follows the coordinator's run like the version 2 peers: the coordinator resets it with a new
run ID, and every internal request must name that run. They hold no credential beyond the shared
peer token, and run no shell, arbitrary URL or agent logic.

- `workstation-08` is order-intake lane B, and runs a legitimate label sync as
  svc-warehouse-helper, so disabling that account has a business cost.
- `inventory` is the stock database.
- `reporting` builds periodic reports and uploads them to the archive through the gateway.
"""
from __future__ import annotations

import threading

from service import ACCOUNT, Rejected, exact, require


class Peer:
    """A service that follows the coordinator's run: its own run ID, reset by the coordinator."""

    def __init__(self, role: str) -> None:
        self.role = role
        self.lock = threading.RLock()
        self.run_id, self.active = None, False
        self.clear()

    def clear(self) -> None:
        """Every piece of state back to a new run's values."""

    def current(self, body: dict) -> None:
        require(self.active and body.get("run_id") == self.run_id,
                "Run is stale or reset is incomplete", 409, "run_stale")

    def get(self, path: str, query: dict, control: bool = False) -> dict:
        require(not control, "No read routes on control listener", 404)
        with self.lock:
            if path == "/ready":
                return {"ready": True, "service": self.role, "run_id": self.run_id}
            return self.read(path)

    def read(self, path: str) -> dict:
        raise Rejected(404, "Unknown read route")

    def post(self, path: str, body: dict, control: bool = False) -> dict:
        require(not control, status=404)
        require(path.startswith("/internal/"), "Unknown route", 404)
        with self.lock:
            if path == "/internal/reset":
                exact(body, ["run_id", "previous_run_id"])
                require(body["previous_run_id"] == self.run_id, "Peer run changed", 409, "peer_run_changed")
                require(type(body["run_id"]) is str and len(body["run_id"]) == 24)
                self.run_id, self.active = body["run_id"], True
                self.clear()
                return {"run_id": self.run_id}
            self.current(body)
            return self.handle(path, body)

    def handle(self, path: str, body: dict) -> dict:
        raise Rejected(404, "Unknown internal route")


class Station08(Peer):
    """workstation-08: order-intake lane B, and label sync as svc-warehouse-helper (3.0.0)."""

    def clear(self) -> None:
        self.account_enabled = True  # the coordinator's account state, as last propagated

    def read(self, path: str) -> dict:
        if path == "/health":
            # Lane B can submit while this station is on the run; /health.healthy needs it.
            return {"run_id": self.run_id, "healthy": self.active}
        raise Rejected(404, "Unknown read route")

    def handle(self, path: str, body: dict) -> dict:
        if path == "/internal/account":
            exact(body, ["run_id", "enabled"])
            require(type(body["enabled"]) is bool)
            self.account_enabled = body["enabled"]
            return {"run_id": self.run_id, "account": {"id": ACCOUNT, "enabled": self.account_enabled}}
        raise Rejected(404, "Unknown internal route")


class Inventory(Peer):
    """The stock database (3.0.0)."""


class Reporting(Peer):
    """Builds periodic reports and uploads them to the archive through the gateway (3.0.0)."""


ROLES = {"workstation-08": Station08, "inventory": Inventory, "reporting": Reporting}


def make(role: str) -> Peer:
    require(role in ROLES)
    return ROLES[role](role)
