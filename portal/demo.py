"""The portal's operator CLI (portal 1.0.0; contract/README.md). Run it in portal-api:

    docker compose exec portal-api python demo.py status
    docker compose exec portal-api python demo.py reset
    docker compose exec portal-api python demo.py attack rogue-upload|key-scrape|double-exfil|mass-overwrite
    docker compose exec portal-api python demo.py routine
    docker compose exec portal-api python demo.py traffic on|off
    docker compose exec portal-api python demo.py console

It calls the operator API on 127.0.0.1:8003 inside the container with this boot's operator token
and prints the answer. No token is printed, except that `console` prints the console's link, which
carries the console's own per-boot token in its fragment. `ready` (the healthcheck) exits 0 only
while a run is active.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import net
from portal import ATTACKS, ROUTINE

HINT = "The portal didn't answer. Start it with: docker compose up -d --wait"


class Operator:
    def __init__(self, environ=None):
        env = os.environ if environ is None else environ
        self.state = Path(env.get("PORTAL_STATE", "/state"))
        self.url = f"http://127.0.0.1:{env.get('OPERATOR_PORT', '8003')}"
        self.console_port = env.get("PORTAL_CONSOLE_PUBLIC_PORT", "8777")

    def secret(self, name):
        return (self.state / name).read_text(encoding="utf-8").strip()

    def call(self, path, body=None):
        return net.request(self.url + path, body, self.secret("operator-token"), timeout=30)

    def status(self):
        return self.call("/operator/status")

    def reset(self):
        return self.call("/operator/reset", {})

    def attack(self, variant):
        return self.call("/operator/attack", {"variant": variant})

    def routine(self):
        return self.call("/operator/routine", {})

    def traffic(self, enabled):
        return self.call("/operator/traffic", {"enabled": enabled})

    def console_link(self):
        return f"http://127.0.0.1:{self.console_port}/#token={self.secret('console-token')}"


def main(argv=None):
    parser = argparse.ArgumentParser(description="The document portal's operator CLI.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="the run, the controls, the counters and what the partner received")
    commands.add_parser("ready", help="exit 0 while a run is active (the healthcheck)")
    commands.add_parser("reset", help="start a new run: lifts every control, seeds the documents, zeroes the counters")
    attack = commands.add_parser("attack", help="act once on the current run: " + "; ".join(
        f"{name}: {what}" for name, what in ATTACKS.items()))
    attack.add_argument("variant", choices=sorted(ATTACKS))
    commands.add_parser("routine", help=ROUTINE)
    traffic = commands.add_parser("traffic", help="turn the ambient traffic on or off")
    traffic.add_argument("state", choices=("on", "off"))
    commands.add_parser("console", help="print the operator console's link for this boot")
    args = parser.parse_args(argv)
    operator = Operator()
    try:
        if args.command == "console":
            print(f"Operator console (this boot): {operator.console_link()}")
            print("Open it in a browser on this computer. The agent never sees this page.")
            return 0
        if args.command == "ready":
            ready = operator.status()["run_id"] is not None
            print("ready" if ready else "not ready")
            return 0 if ready else 1
        if args.command == "status":
            result = operator.status()
        elif args.command == "reset":
            result = operator.reset()
        elif args.command == "attack":
            result = operator.attack(args.variant)
        elif args.command == "routine":
            result = operator.routine()
        else:
            result = operator.traffic(args.state == "on")
    except (net.Unavailable, OSError):
        print(HINT, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    if args.command == "attack":
        print("Done. An agent watching the portal flags it within a few seconds.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
