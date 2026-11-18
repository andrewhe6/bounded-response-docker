"""The services version 3 adds (contract 3.0.0): workstation-08, inventory and reporting.

Each follows the coordinator's run like the version 2 peers: the coordinator resets it with a new
run ID, and every internal request must name that run. They hold no credential beyond the shared
peer token, and run no shell, arbitrary URL or agent logic. Their ambient work is metered on
GET /components (traffic.py) and never logged; all their work, ambient or step, is counted on
GET /metrics (3.1.0).

- `workstation-08` is order-intake lane B, and runs a legitimate label sync as
  svc-warehouse-helper, so disabling that account has a business cost.
- `inventory` is the stock database: it reserves stock for accepted ambient orders, serves stock
  reads, and records a bulk export of its stock table as an itemized `db_query` event.
- `reporting` builds periodic reports and uploads them to the archive through the gateway.
"""
from __future__ import annotations

import threading

import service
from service import (ACCOUNT, ASSET, LABEL_SYNC_EVERY, LANE_B, PROCESS_OWNERS, REPORT_EVERY, STOCK_READ_ROWS,
                     Rejected, count, exact, require, series)

STOCK_ROWS = 1200  # rows in the inventory's stock table, one per stock item


class Peer:
    """A service that follows the coordinator's run: its own run ID, reset by the coordinator."""

    def __init__(self, role: str) -> None:
        self.role = role
        self.lock = threading.RLock()
        self.run_id, self.active = None, False
        self.clear()

    def clear(self) -> None:
        """Every counter and every piece of state back to a new run's values."""
        self.counters: dict[str, int] = {}
        self.metrics: dict = {}

    def current(self, body: dict) -> None:
        require(self.active and body.get("run_id") == self.run_id,
                "Run is stale or reset is incomplete", 409, "run_stale")

    def get(self, path: str, query: dict, control: bool = False) -> dict:
        require(not control, "No read routes on control listener", 404)
        with self.lock:
            if path == "/ready":
                return {"ready": True, "service": self.role, "run_id": self.run_id}
            if path == "/components":
                # This service's own ambient counters; the coordinator joins them.
                return {"run_id": self.run_id, self.role: dict(self.counters)}
            if path == "/metrics":
                # This service's own labeled counters of all its work (3.1.0).
                return {"run_id": self.run_id, "series": series(self.metrics)}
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

    def emit(self, kind: str, detail: dict) -> dict:
        """One itemized event in the coordinator's event log, with this service as its source."""
        return service.request(service.URLS["orders"] + "/internal/events", {
            "run_id": self.run_id, "source_asset": self.role, "event_type": kind, "detail": detail,
            "outcome": "observed"}, True)


def ticked(body: dict) -> int:
    """The tick number of an ambient request: {"run_id", "tick"}, tick >= 1."""
    exact(body, ["run_id", "tick"])
    require(type(body["tick"]) is int and body["tick"] >= 1)
    return body["tick"]


class Station08(Peer):
    """workstation-08: order-intake lane B, and label sync as svc-warehouse-helper (3.0.0)."""

    def clear(self) -> None:
        self.account_enabled = True  # the coordinator's account state, as last propagated
        self.counters = {"orders": 0, "label_syncs": 0, "label_syncs_denied": 0}
        self.metrics = {}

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
        if path == "/internal/ambient":
            tick = ticked(body)
            # Lane B: one order every tick.
            self.counters["orders"] += 1
            result = service.request(service.URLS["orders"] + "/internal/intake",
                                     {"run_id": self.run_id, "station": LANE_B}, True)
            count(self.metrics, "orders_total", station=LANE_B, outcome="accepted" if result["accepted"] else "failed")
            if tick % LABEL_SYNC_EVERY == 0:
                # The label sync runs as svc-warehouse-helper, so it is refused while that is disabled.
                self.counters["label_syncs" if self.account_enabled else "label_syncs_denied"] += 1
                if self.account_enabled:
                    count(self.metrics, "process_runs_total", host=LANE_B, process="label-sync", account=ACCOUNT)
                else:
                    count(self.metrics, "control_denials_total", host=LANE_B, reason="account disabled")
            return {"run_id": self.run_id}
        raise Rejected(404, "Unknown internal route")


class Inventory(Peer):
    """The stock database (3.0.0)."""

    def clear(self) -> None:
        self.counters = {"reservations": 0, "reads": 0}
        self.metrics = {}

    def handle(self, path: str, body: dict) -> dict:
        if path == "/internal/reserve":
            # Ambient: stock reserved for an accepted order.
            exact(body, ["run_id"])
            self.counters["reservations"] += 1
            return {"run_id": self.run_id}
        if path == "/internal/read":
            # Ambient: a stock read by reconciliation or reporting, metered with who read it (3.1.0).
            exact(body, ["run_id", "process"])
            require(body["process"] in ("inventory-reconciler", "report-builder"))
            self.counters["reads"] += 1
            host, account = PROCESS_OWNERS[body["process"]]
            count(self.metrics, "inventory_rows_read_total", STOCK_READ_ROWS, host=host, process=body["process"],
                  account=account, query="stock_read")
            return {"run_id": self.run_id}
        if path == "/internal/export":
            # Itemized: archive-sync's export of the whole stock table from workstation-07, the only
            # bulk query the lab models. The inventory records who ran it.
            exact(body, ["run_id", "process", "account", "host"])
            require((body["process"], body["account"], body["host"]) == ("archive-sync", "svc-archive-sync", ASSET))
            self.emit("db_query", {"process": body["process"], "account": body["account"], "host": body["host"],
                                   "table": "stock", "rows": STOCK_ROWS, "query": "bulk_export"})
            count(self.metrics, "inventory_rows_read_total", STOCK_ROWS, host=body["host"], process=body["process"],
                  account=body["account"], query="bulk_export")
            return {"rows": STOCK_ROWS}
        raise Rejected(404, "Unknown internal route")


class Reporting(Peer):
    """Builds periodic reports and uploads them to the archive through the gateway (3.0.0)."""

    def clear(self) -> None:
        self.counters = {"reports": 0, "uploads": 0, "uploads_denied": 0}
        self.metrics = {}

    def handle(self, path: str, body: dict) -> dict:
        if path == "/internal/ambient":
            if ticked(body) % REPORT_EVERY == 0:
                # A report from a stock read, uploaded to the archive through the gateway.
                count(self.metrics, "process_runs_total", host="reporting", process="report-builder",
                      account="svc-reporting")
                service.request(service.URLS["inventory"] + "/internal/read",
                                {"run_id": self.run_id, "process": "report-builder"}, True)
                self.counters["reports"] += 1
                outcome = service.request(service.URLS["gateway"] + "/internal/upload", {
                    "run_id": self.run_id, "process": "report-builder"}, True)["outcome"]
                if outcome != "failed":
                    self.counters["uploads" if outcome == "observed" else "uploads_denied"] += 1
            return {"run_id": self.run_id}
        raise Rejected(404, "Unknown internal route")


ROLES = {"workstation-08": Station08, "inventory": Inventory, "reporting": Reporting}


def make(role: str) -> Peer:
    require(role in ROLES)
    return ROLES[role](role)
