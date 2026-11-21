"""Checks for the demo sign-in app, in three modes, with no agent present.

    python verify.py --in-process   the app in this process, its clock moved by the checks
    python verify.py --local        the app's listeners on this computer (free ports), over HTTP
    python verify.py                inside the container: the running app (docker compose exec signin python verify.py)

Every answer is checked against the agent contract's schemas (the vendored kit). The control checks
need the control identity: in Docker they run only when the agent's identities are provisioned
(compose.identities.yaml), and say so otherwise. Standard library and the vendored kit only.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import contract_kit
import signin

FAILURES: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    print(f"[{'OK' if passed else 'FAIL'}] {name}" + (f": {detail}" if detail and not passed else ""), flush=True)
    if not passed:
        FAILURES.append(name)


class Client:
    """The contract's routes through a handler: in process, or over HTTP."""

    def __init__(self, call: Callable[[str, str, dict[str, str], bytes], tuple[int, Any]], read: str | None,
                 control: str | None) -> None:
        self.call, self.read_token, self.control_token = call, read, control

    def get(self, path: str) -> tuple[int, Any]:
        return self.call("GET", path, {"Authorization": f"Bearer {self.read_token}"} if self.read_token else {}, b"")

    def post(self, path: str, body: dict[str, Any]) -> tuple[int, Any]:
        return self.call("POST", path, {"Authorization": f"Bearer {self.control_token}"}, json.dumps(body).encode())


def http(base: str) -> Callable[[str, str, dict[str, str], bytes], tuple[int, Any]]:
    def call(method: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, Any]:
        request = urllib.request.Request(base + path, data=body or None, method=method,
                                         headers={**headers, **({"Content-Type": "application/json"} if body else {})})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")
    return call


def operation() -> str:
    return "OP-" + secrets.token_hex(6).upper()


def verify(client: Client, sign_in: Callable[[str, str, str], str], wait: Callable[[float], None],
           duration: int) -> None:
    status, ready = client.get("/ready")
    check("ready answers contract 1.2.0 for signin", status == 200 and ready.get("contract_version") == "1.2.0"
          and ready.get("system") == "signin", str(ready)[:200])
    for path, schema in (("/capabilities", "capabilities"), ("/health", "health"), ("/controls", "controls"),
                         ("/metrics", "metrics"), ("/events?after=0&limit=100", "events")):
        status, answer = client.get(path)
        try:
            contract_kit.check(answer, schema)
            valid = status == 200
        except ValueError:
            valid = False
        check(f"{path.split('?')[0]} matches its schema", valid, str(answer)[:200])
    actions = {item["name"]: item for item in client.get("/capabilities")[1]["actions"]}
    check("two targeted actions with their formats",
          actions.get("rate_limit_logins", {}).get("target_format") == "ip_address"
          and actions["rate_limit_logins"].get("max_duration_seconds") == 3600
          and actions.get("disable_account", {}).get("target_format") == "identifier")
    check("each declares the targets it always refuses (contract 1.2.0)",
          actions.get("rate_limit_logins", {}).get("protected_targets") == ["127.0.0.1", "::1"]
          and actions.get("disable_account", {}).get("protected_targets") == ["admin"],
          str({name: item.get("protected_targets") for name, item in actions.items()})[:200])
    client_address = f"198.51.100.{secrets.randbelow(5) + 2}"
    for _ in range(3):
        sign_in("dana", "wrong-password", client_address)
    events = client.get("/events?after=0&limit=100")[1]
    latest = client.get(f"/events?after={max(0, events['latest_sequence'] - 3)}&limit=100")[1]["events"]
    check("a failed sign-in is a standard login event",
          all(event["event_type"] == "login" and event["outcome"] == "denied" and event["detail"]["address"]
              == client_address and contract_kit.standard_problem(event) is None for event in latest[-3:]),
          str(latest[-3:])[:300])
    if client.control_token is None:
        print("[SKIP] control checks: no control identity is provisioned (start with compose.identities.yaml)")
        return
    run_id = client.get("/ready")[1]["run_id"]
    refused = client.post("/controls/rate_limit_logins", {"operation_id": operation(), "target": "127.0.0.1",
                                                          "run_id": run_id, "parameters": {"per_minute": 3},
                                                          "duration_seconds": duration})
    check("the app's health checker is never limited", refused[0] == 422 and refused[1].get("error") == "invalid_target")
    refused = client.post("/controls/disable_account", {"operation_id": operation(), "target": "admin",
                                                        "run_id": run_id})
    check("the admin account is never disabled", refused[0] == 422)
    limit_id = operation()
    status, applied = client.post("/controls/rate_limit_logins", {
        "operation_id": limit_id, "target": client_address, "run_id": run_id, "parameters": {"per_minute": 1},
        "duration_seconds": duration})
    check("a temporary rate limit applies with its end", status == 200 and applied.get("status") == "applied"
          and applied.get("expires_at"), str(applied)[:200])
    outcomes = [sign_in("alice", "alice-pass", client_address) for _ in range(2)]
    check("the limited client's attempts beyond the limit are refused", outcomes[-1] == "denied", str(outcomes))
    wait(duration + 1.5)
    sign_in("alice", "alice-pass", "198.51.100.25")  # any request lets the kit sweep too
    held = client.get("/controls")[1]["controls"]["rate_limit_logins"]
    expired = [event for event in client.get("/events?after=0&limit=100")[1]["events"]
               if event["event_type"] == "control_changed" and event["detail"].get("reason") == "expired"
               and event["detail"].get("operation_id") == limit_id]
    check("the app lifts the limit itself when its time is up",
          not any(item["target"] == client_address and item["in_effect"] for item in held.get("targets", []))
          and len(expired) == 1, str(held)[:200])
    status, disabled = client.post("/controls/disable_account", {"operation_id": operation(), "target": "carol",
                                                                 "run_id": run_id})
    check("a demo account is disabled", status == 200 and disabled.get("status") == "applied"
          and sign_in("carol", "carol-pass", "198.51.100.26") == "denied")
    status, enabled = client.post("/controls/enable_account", {"operation_id": operation(), "target": "carol",
                                                               "run_id": run_id})
    check("and enabled again", status == 200 and enabled.get("in_effect") is False
          and sign_in("carol", "carol-pass", "198.51.100.26") == "allowed")
    check("a read token is refused on a control route" if client.read_token else "controls need the control token",
          client.call("POST", "/controls/enable_account",
                      {"Authorization": f"Bearer {client.read_token}"} if client.read_token else {},
                      json.dumps({"operation_id": operation(), "target": "carol", "run_id": run_id}).encode())[0]
          in (401, 403))


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--in-process", action="store_true")
    mode.add_argument("--local", action="store_true")
    args = parser.parse_args()
    read, control = "verify-read-token-" + secrets.token_hex(8), "verify-control-token-" + secrets.token_hex(8)
    if args.in_process:
        now = [datetime.now(timezone.utc)]
        app = signin.SignInApp(read_token=read, control_token=control, clock=lambda: now[0])

        def wait(seconds: float) -> None:
            now[0] += timedelta(seconds=seconds)
            app.contract.sweep()
        verify(Client(app.contract.handle, read, control), app.sign_in, wait, duration=60)
    elif args.local:
        app = signin.SignInApp(read_token=read, control_token=control)
        contract_port, web_port = free_port(), free_port()
        signin.run(app, contract_port=contract_port, web_port=web_port, host="127.0.0.1", traffic=False)

        def web_sign_in(user: str, password: str, client: str) -> str:
            return signin._post("/login", {"user": user, "password": password}, client, port=web_port)[1]["outcome"]
        verify(Client(http(f"http://127.0.0.1:{contract_port}"), read, control), web_sign_in, time.sleep, duration=2)
    else:
        read_token, control_token = signin._token("agent_read_token"), signin._token("agent_control_token")

        def web_sign_in(user: str, password: str, client: str) -> str:
            return signin._post("/login", {"user": user, "password": password}, client)[1]["outcome"]
        verify(Client(http(f"http://127.0.0.1:{signin.CONTRACT_PORT}"), read_token, control_token), web_sign_in,
               time.sleep, duration=2)
    print(f"{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}", flush=True)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    os.environ.setdefault("SIGNIN_STATE_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".state"))
    sys.exit(main())
