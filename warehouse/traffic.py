"""The coordinator's ambient business traffic (contract 3.0.0).

While the traffic is on, the coordinator runs one tick of normal warehouse work every
`interval_seconds`: one order on each order-intake lane with stock reserved for each accepted
order, and, on the schedule in service.py, a label sync on workstation-08, a reconciliation upload
from workstation-07 and a report from reporting. Each service does its own share and meters it on
GET /components.

Ambient work never adds events, steps or /health counts, so reads of /events, /health, /rules and
/controls never change because of it: a modeling simplification the contract states. A tick holds
the coordinator's mutations lock, so it never falls inside a control or an operator request, and a
request that turns the traffic off waits for a tick in progress.
"""
from __future__ import annotations

import os
import sys
import threading
import time

import service

# The services that do ambient work each tick, in this order.
WORKERS = ("workstation", "workstation-08", "reporting")


def settings(environ=None):
    """(enabled, interval) from TRAFFIC (on or off, default on) and TRAFFIC_INTERVAL (1-60 s, default 3)."""
    environ = os.environ if environ is None else environ
    enabled, interval = environ.get("TRAFFIC", "on"), environ.get("TRAFFIC_INTERVAL", "3")
    if enabled not in ("on", "off") or not interval.isdigit() or not 1 <= int(interval) <= 60:
        raise SystemExit("TRAFFIC must be on or off, and TRAFFIC_INTERVAL 1-60 seconds")
    return enabled == "on", int(interval)


class Traffic:
    def __init__(self, lab, enabled=True, interval=3):
        self.lab, self.enabled, self.interval = lab, enabled, interval
        self.ticks = 0  # ticks this run; the coordinator's reset sets it back to 0

    def view(self):
        return {"enabled": self.enabled, "interval_seconds": self.interval, "ticks": self.ticks}

    def switch(self, enabled):
        """POST /operator/traffic. The caller holds the mutations lock: no tick is in progress."""
        self.enabled = enabled
        return {"enabled": self.enabled, "interval_seconds": self.interval}

    def tick(self):
        """One tick on the current run, whether or not the traffic is on: the schedule calls it,
        and so do in-process tests. False when there is no active run."""
        lab = self.lab
        with lab.mutations:
            with lab.lock:
                if not lab.active:
                    return False
                self.ticks += 1
                body = {"run_id": lab.run_id, "tick": self.ticks}
            for worker in WORKERS:
                try:
                    service.request(service.URLS[worker] + "/internal/ambient", body, True)
                except service.Rejected:
                    pass  # a worker that is down or on another run does no ambient work this tick
            return True

    def start(self):
        """The schedule: one tick every interval while the traffic is on."""
        def loop():
            while True:
                time.sleep(self.interval)
                try:
                    with self.lab.mutations:
                        if self.enabled:
                            self.tick()
                except Exception as exc:  # keep the schedule alive; never print request data
                    print(f"ambient tick failed: {type(exc).__name__}", file=sys.stderr)
        threading.Thread(target=loop, name="traffic", daemon=True).start()
