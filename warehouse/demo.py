"""Trusted operator CLI. Run inside orders. The control credential never appears in output; `console`
prints the operator console's link, which carries that console's own per-boot token."""
import argparse
import json
import os
import sys
import time

from service import ACTIVITIES, CONTROLS, RETENTION, STEP_BUDGET, Rejected, request

# Short operator aliases for the suspicious activities the lab already models. Each acts on the
# current run, as one step or one control; none adds an API, event or behavior.
ATTACKS = {
    "exfil": "an unapproved warehouse-helper uploads once to archive.example.test (one helper step)",
    "burst": "the same helper uploads three times in one step (one bulk step)",
    "covered-burst": "a bulk upload under a recorded, approved change: a benign lookalike",
    "tamper": "archive.example.test is blocked from the lab CLI, outside the agent (one control)",
    "stager": "an unknown archive-sync, running as its own unknown account, exports the whole inventory "
              "and uploads it twice to archive.example.test (one stager step)",
    "drop": "warehouse-helper uploads once to a second site, drop.example.test (one drop step)",
    "compromise": "warehouse-helper uploads to the archive and the drop site, archive-sync exports and "
                  "uploads the inventory, and an unknown update-agent starts (one compromise step)",
    "siphon": "the approved inventory-reconciler uploads six oversized batches to archive.example.test on "
              "its approved flow: only the volume on /metrics is unusual (one siphon step)",
    "masquerade": "a process named like the approved inventory-reconciler, running as svc-warehouse-helper, "
                  "uploads twice to archive.example.test on the reconciler's approved flow (one masquerade step)",
}
# The step each step-based attack runs.
ATTACK_STEPS = {"exfil": "helper", "burst": "bulk", "covered-burst": "bulk", "stager": "stager", "drop": "drop",
                "compromise": "compromise", "siphon": "siphon", "masquerade": "masquerade"}
# An attack keeps room in its run for the agent: the Executor's verification probes and one
# reversal probe need up to 3 steps and about 30 events, and a complete review needs the whole run
# within the retained events. A siphon step emits the most events: 17 (four for its two orders, a
# process start, and six uploads with their receipts).
STEP_BUDGET, AGENT_STEPS, EVENT_TAIL, EVENTS_PER_STEP, AGENT_EVENTS = STEP_BUDGET, 3, RETENTION, 17, 30
# What to do about each error code the CLI can meet.
HINTS = {
    "run_stale": "No active run (the lab restarted, or a reset is incomplete). Run: demo.py reset",
    "run_changed": "The run changed while this command ran. Run it again.",
    "step_budget_exhausted": f"This run's {STEP_BUDGET} steps are used. Start a new one: demo.py reset",
    "peer_rejected": "A lab service rejected the request; it may have restarted. Run: demo.py reset",
    "peer_unavailable": "A lab service isn't answering. Run: docker compose up -d --wait, then demo.py reset",
    "unavailable": "A lab service isn't answering. Run: docker compose up -d --wait, then demo.py reset",
    "conflict": "The lab's state doesn't allow this now (see the message).",
}


class Client:
    def __init__(self):
        self.read_url = os.getenv("DEMO_READ_URL", "http://127.0.0.1:8000")
        self.control_url = os.getenv("DEMO_CONTROL_URL", "http://127.0.0.1:8001")

    def read(self, path):
        return request(self.read_url + path)

    def mutate(self, path, body):
        return request(self.control_url + path, body, True)

    def run_id(self):
        return self.read("/events?limit=1")["run_id"]

    def reset(self):
        return self.mutate("/operator/reset", {"run_id": self.run_id()})

    def step(self, activity="orders", run_id=None):
        return self.mutate("/operator/step", {"run_id": run_id or self.run_id(), "activity": activity})

    def control(self, action, run_id=None):
        # Each action has exactly one target; the operator never types one.
        return self.mutate("/control", {"run_id": run_id or self.run_id(),
                                       "action": action, "target": CONTROLS[action][1]})

    def fault(self, operation):
        return self.mutate("/operator/fault", {"run_id": self.run_id(), "operation": operation})

    def traffic(self, enabled):
        """Turn the ambient business traffic on or off (3.0.0); not run-bound."""
        return self.mutate("/operator/traffic", {"enabled": enabled})

    def ready(self, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                return self.read("/ready")
            except Rejected:
                time.sleep(0.25)
        raise RuntimeError("Readiness timed out")

    def run_with_room(self, steps):
        """The current run, or a new one if there is none or it lacks room for `steps` more."""
        ready = self.read("/ready")
        run = ready["run_id"]
        reason = None
        if run is None or any(peer != run for peer in (ready.get("peers") or {}).values()):
            reason = "the lab had no active run (it restarted or was never reset)"
        else:
            health, events = self.read("/health"), self.read("/events?limit=1")
            used = health["workstation"]["completed_steps"]
            if used + steps + AGENT_STEPS > STEP_BUDGET:
                reason = f"the run had used {used} of its {STEP_BUDGET} steps"
            elif events["latest_sequence"] + steps * EVENTS_PER_STEP + AGENT_EVENTS > EVENT_TAIL:
                reason = f"the run already had {events['latest_sequence']} events"
        if reason:
            run = self.mutate("/operator/reset", {"run_id": run})["run_id"]
        return run, reason

    def attack(self, kind):
        if kind not in ATTACKS:
            raise ValueError("Unknown attack")
        run, reason = self.run_with_room(0 if kind == "tamper" else 1)
        if kind == "covered-burst":
            try:
                self.mutate("/operator/authorize", {"run_id": run})
            except Rejected as error:
                if error.status != 409:  # 409: this run's change is already recorded
                    raise
        if kind == "tamper":
            result = self.control("block_one_destination", run)
        else:
            result = self.step(ATTACK_STEPS[kind], run)
        if reason:
            result = {**result, "new_run": f"started a new run first: {reason}"}
        return {"attack": kind, "what": ATTACKS[kind], **result}

    def scenario(self, name, interval=0.2):
        run = self.reset()
        if name == "benign_bulk":
            self.mutate("/operator/authorize", run)
        if name == "verification_failure":
            self.fault("arm_after_action")
        activity = {"normal": "orders", "suspicious": "helper", "benign_bulk": "bulk",
                    "verification_failure": "helper"}[name]
        steps = []
        for index in range(3):
            if index:
                time.sleep(interval)
            steps.append(self.step(activity, run["run_id"]))
        # No action is selected or applied by a scenario. The operator/Executor acts later.
        return {**run, "steps": steps}


def console_link():
    """The operator console's link for this lab boot (3.0.0). Its token rides in the URL fragment,
    which a browser never sends, and the console rotates it whenever the coordinator restarts."""
    import service

    path = service.TOKEN_PATH.with_name("console-token")
    if not path.exists():
        raise SystemExit("The console has no token yet: start the lab first (docker compose up -d --wait)")
    port = os.getenv("CONSOLE_PUBLIC_PORT", "8767")
    return {"console": f"http://127.0.0.1:{port}/#token={path.read_text(encoding='utf-8').strip()}",
            "note": "Open it in a browser on this computer. It works until the lab restarts; "
                    "it carries the console's token, so don't share it."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("ready", "reset", "health", "rules", "controls", "components", "metrics"):
        commands.add_parser(name)
    traffic = commands.add_parser("traffic", help="turn the ambient business traffic on or off")
    traffic.add_argument("state", choices=("on", "off"))
    events = commands.add_parser("events")
    events.add_argument("--limit", type=int, default=50)
    step = commands.add_parser("step")
    step.add_argument("activity", choices=tuple(ACTIVITIES))
    scenario = commands.add_parser("scenario")
    scenario.add_argument("name", choices=("normal", "suspicious", "benign_bulk", "verification_failure"))
    scenario.add_argument("--interval", type=float, default=0.2)
    control = commands.add_parser("control")
    control.add_argument("action", choices=tuple(CONTROLS))
    attack = commands.add_parser(
        "attack", help="trigger one suspicious activity in the current run",
        description="Trigger one suspicious activity in the current run: "
                    + "; ".join(f"{name}: {what}" for name, what in ATTACKS.items()) + ".")
    attack.add_argument("kind", choices=tuple(ATTACKS))
    fault = commands.add_parser("fault")
    fault.add_argument("operation", choices=("arm_after_action", "clear"))
    commands.add_parser("console", help="print this lab boot's link to the operator console")
    args = parser.parse_args()
    try:
        result = run(parser, args)
    except Rejected as error:
        # A clear message instead of a traceback; the exit status says it failed.
        print(json.dumps({"error": error.code, "message": error.message, "cause": error.cause,
                          "hint": HINTS.get(error.cause) or HINTS.get(error.code)
                          or "Check the lab: docker compose ps, then demo.py ready"}, indent=2), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result, indent=2))


def run(parser, args):
    client = Client()
    if args.command == "scenario":
        if not 0 <= args.interval <= 5:
            parser.error("interval must be between 0 and 5 seconds")
        result = client.scenario(args.name, args.interval)
    elif args.command == "step":
        result = client.step(args.activity)
    elif args.command == "attack":
        result = client.attack(args.kind)
    elif args.command == "control":
        result = client.control(args.action)
    elif args.command == "fault":
        result = client.fault(args.operation)
    elif args.command == "traffic":
        result = client.traffic(args.state == "on")
    elif args.command == "events":
        result = client.read(f"/events?limit={args.limit}")
    elif args.command in ("health", "rules", "controls", "components", "metrics"):
        result = client.read("/" + args.command)
    elif args.command == "console":
        result = console_link()
    else:
        result = getattr(client, args.command)()
    return result


if __name__ == "__main__":
    main()
