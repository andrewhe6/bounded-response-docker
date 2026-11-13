"""Trusted operator CLI. Run inside orders; credentials never appear in output."""
import argparse
import json
import os
import time

from service import ACTIVITIES, CONTROLS, Rejected, request

# Short operator aliases for the suspicious activities the lab already models. Each acts on the
# current run, as one step or one control; none adds an API, event or behavior.
ATTACKS = {
    "exfil": "an unapproved warehouse-helper uploads once to archive.example.test (one helper step)",
    "burst": "the same helper uploads three times in one step (one bulk step)",
    "covered-burst": "a bulk upload under a recorded, approved change: a benign lookalike",
    "tamper": "archive.example.test is blocked from the lab CLI, outside the agent (one control)",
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

    def ready(self, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                return self.read("/ready")
            except Rejected:
                time.sleep(0.25)
        raise RuntimeError("Readiness timed out")

    def attack(self, kind):
        run = self.run_id()
        if kind == "exfil":
            result = self.step("helper", run)
        elif kind == "burst":
            result = self.step("bulk", run)
        elif kind == "covered-burst":
            try:
                self.mutate("/operator/authorize", {"run_id": run})
            except Rejected as error:
                if error.status != 409:  # 409: this run's change is already recorded
                    raise
            result = self.step("bulk", run)
        elif kind == "tamper":
            result = self.control("block_one_destination", run)
        else:
            raise ValueError("Unknown attack")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("ready", "reset", "health", "rules", "controls"):
        commands.add_parser(name)
    events = commands.add_parser("events")
    events.add_argument("--limit", type=int, default=50)
    step = commands.add_parser("step")
    step.add_argument("activity", choices=ACTIVITIES)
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
    args = parser.parse_args()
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
    elif args.command == "events":
        result = client.read(f"/events?limit={args.limit}")
    elif args.command in ("health", "rules", "controls"):
        result = client.read("/" + args.command)
    else:
        result = getattr(client, args.command)()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
