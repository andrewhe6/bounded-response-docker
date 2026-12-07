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
import re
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


SECRET_WORDS = re.compile(r"(password|passwd|secret|api[_-]?key|private[_ ]key|BEGIN [A-Z ]*KEY|bearer\s+[A-Za-z0-9])",
                          re.IGNORECASE)  # the agent's system check (its conformance.py)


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


class Web:
    """The app's own web side, as a person uses it: a sign-in with its session, a session's use, a new password."""

    def __init__(self, attempt: Callable[[str, str, str], tuple[str, str | None]], use: Callable[[str, str], str],
                 change: Callable[[str, str, str, str], str],
                 remember: Callable[[str, str, str], str | None], renew: Callable[[str, str], str]) -> None:
        self.attempt, self.use, self.change = attempt, use, change
        self.remember, self.renew = remember, renew  # 1.3.0: a sign-in's refresh token, and its use


def verify(client: Client, sign_in: Callable[[str, str, str], str], wait: Callable[[float], None],
           duration: int, web: Web | None = None) -> None:
    status, ready = client.get("/ready")
    check("ready answers contract 1.5.0 for signin", status == 200 and ready.get("contract_version") == "1.5.0"
          and ready.get("system") == "signin", str(ready)[:200])
    newest = client.get("/events?after=0&limit=1")[1]["latest_sequence"]
    began = time.monotonic()
    status, page = client.get(f"/events?after={newest}&limit=1&wait=1")  # 1.2.0: contract 1.4.0's waiting read
    took = time.monotonic() - began
    check("a read of /events that waits answers within its wait", status == 200 and took < 2.5,
          f"{status} after {took:.1f} s")
    for path, schema in (("/capabilities", "capabilities"), ("/health", "health"), ("/controls", "controls"),
                         ("/metrics", "metrics"), ("/events?after=0&limit=100", "events")):
        status, answer = client.get(path)
        try:
            contract_kit.check(answer, schema)
            valid = status == 200
        except ValueError:
            valid = False
        check(f"{path.split('?')[0]} matches its schema", valid, str(answer)[:200])
    capabilities = client.get("/capabilities")[1]
    # 1.3.1: the agent's system check fails an answer that names a secret; so does this one
    check("no answer of /capabilities names a secret", not SECRET_WORDS.search(json.dumps(capabilities)))
    actions = {item["name"]: item for item in capabilities["actions"]}
    check("five targeted actions with their formats and kinds (1.1.0: contract 1.3.0's kinds)",
          actions.get("rate_limit_logins", {}).get("target_format") == "ip_address"
          and actions["rate_limit_logins"].get("max_duration_seconds") == 3600
          and actions.get("disable_account", {}).get("target_format") == "identifier"
          and [actions.get(name, {}).get("kind") for name in ("block_client", "end_sessions", "reset_credential")]
          == ["block_client", "end_sessions", "reset_credential"]
          and actions["block_client"].get("max_duration_seconds") == 3600
          and actions["end_sessions"].get("max_duration_seconds") == 900
          and actions["reset_credential"].get("max_duration_seconds") is None
          and all(actions[name].get("reversal") for name in ("block_client", "end_sessions", "reset_credential")),
          str({name: item.get("kind") for name, item in actions.items()})[:300])
    check("each declares the targets it always refuses (contract 1.2.0)",
          actions.get("rate_limit_logins", {}).get("protected_targets") == ["127.0.0.1", "::1"]
          and actions.get("block_client", {}).get("protected_targets") == ["127.0.0.1", "::1"]
          and all(actions.get(name, {}).get("protected_targets") == ["admin"]
                  for name in ("disable_account", "end_sessions", "reset_credential")),
          str({name: item.get("protected_targets") for name, item in actions.items()})[:300])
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
    verify_new_kinds(client, sign_in, wait, duration, web, run_id)
    verify_purge(client, sign_in, duration, web, run_id)
    check("a read token is refused on a control route" if client.read_token else "controls need the control token",
          client.call("POST", "/controls/enable_account",
                      {"Authorization": f"Bearer {client.read_token}"} if client.read_token else {},
                      json.dumps({"operation_id": operation(), "target": "carol", "run_id": run_id}).encode())[0]
          in (401, 403))


def verify_new_kinds(client: Client, sign_in: Callable[[str, str, str], str], wait: Callable[[float], None],
                     duration: int, web: Web | None, run_id: str) -> None:
    """1.1.0: refuse one client, end one account's sessions, make one account set a new password."""
    for name, target in (("block_client", "::1"), ("end_sessions", "admin"), ("reset_credential", "admin")):
        body = {"operation_id": operation(), "target": target, "run_id": run_id,
                **({"duration_seconds": duration} if name != "reset_credential" else {})}
        refused = client.post(f"/controls/{name}", body)
        check(f"{name} never takes {target}", refused[0] == 422 and refused[1].get("error") == "invalid_target")
    blocked = f"198.51.100.{secrets.randbelow(5) + 10}"
    block_id = operation()
    status, applied = client.post("/controls/block_client", {"operation_id": block_id, "target": blocked,
                                                             "run_id": run_id, "duration_seconds": duration})
    check("a client is refused for a while", status == 200 and applied.get("status") == "applied"
          and applied.get("expires_at") and sign_in("bob", "bob-pass", blocked) == "denied"
          and sign_in("bob", "bob-pass", "198.51.100.27") == "allowed", str(applied)[:200])
    status, lifted = client.post("/controls/unblock_client", {"operation_id": operation(), "target": blocked,
                                                              "run_id": run_id})
    check("and accepted again", status == 200 and lifted.get("in_effect") is False
          and sign_in("bob", "bob-pass", blocked) == "allowed")
    if web is not None:
        outcome, session = web.attempt("alice", "alice-pass", "198.51.100.28")
        check("a sign-in that works opens a session", outcome == "allowed" and bool(session)
              and web.use(session, "198.51.100.28") == "allowed")
    status, ended = client.post("/controls/end_sessions", {"operation_id": operation(), "target": "alice",
                                                           "run_id": run_id, "duration_seconds": duration})
    check("an account's sessions end and its sign-ins wait", status == 200 and ended.get("status") == "applied"
          and sign_in("alice", "alice-pass", "198.51.100.28") == "denied"
          and (web is None or web.use(session, "198.51.100.28") == "denied"), str(ended)[:200])
    wait(duration + 1.5)
    sign_in("bob", "bob-pass", "198.51.100.27")  # any request lets the kit sweep too
    check("the hold ends by itself", sign_in("alice", "alice-pass", "198.51.100.28") == "allowed")
    reset_id = operation()
    status, reset = client.post("/controls/reset_credential", {"operation_id": reset_id, "target": "dana",
                                                               "run_id": run_id})
    check("an account must set a new password first", status == 200 and reset.get("status") == "applied"
          and reset.get("expires_at") is None and sign_in("dana", "dana-pass", "198.51.100.29") == "denied",
          str(reset)[:200])
    status, cancelled = client.post("/controls/cancel_reset", {"operation_id": operation(), "target": "dana",
                                                               "run_id": run_id})
    check("and the reset can be lifted", status == 200 and cancelled.get("in_effect") is False
          and sign_in("dana", "dana-pass", "198.51.100.29") == "allowed")
    if web is None:
        return
    client.post("/controls/reset_credential", {"operation_id": operation(), "target": "dana", "run_id": run_id})
    changed = web.change("dana", "dana-pass", "dana-new-pass-1", "198.51.100.29")
    held = client.get("/controls")[1]["controls"]["reset_credential"]
    events = client.get("/events?after=0&limit=1")[1]
    latest = client.get(f"/events?after={max(0, events['latest_sequence'] - 4)}&limit=100")[1]["events"]
    ended_events = [event for event in latest if event["event_type"] == "control_changed"
                    and event["detail"].get("reason") == "credentials_changed"]
    check("a new password ends the reset, as the app's own act, and says so",
          changed == "allowed" and not any(item["target"] == "dana" and item["in_effect"] for item in held["targets"])
          and len(ended_events) == 1 and ended_events[0]["detail"]["in_effect"] is False
          and sign_in("dana", "dana-new-pass-1", "198.51.100.29") == "allowed", str(latest)[:300])


def verify_purge(client: Client, sign_in: Callable[[str, str, str], str], duration: int, web: Web | None,
                 run_id: str) -> None:
    """1.3.0 (agent contract 1.5.0): purge_sessions forgets an account's refresh tokens for good, and only once
    end_sessions holds the account."""
    purge = {item["name"]: item for item in client.get("/capabilities")[1]["actions"]}.get("purge_sessions", {})
    check("purge_sessions is permanent: no reversal, its reason, and end_sessions first (contract 1.5.0)",
          purge.get("kind") == "purge" and purge.get("reversal") is None and bool(purge.get("permanent_reason"))
          and purge.get("requires") == "end_sessions" and purge.get("protected_targets") == ["admin"], str(purge)[:300])
    latest = client.get("/events?after=0&limit=1")[1]["latest_sequence"]
    status, refused = client.post("/controls/purge_sessions", {"operation_id": operation(), "target": "bob",
                                                               "run_id": run_id})
    check("it is refused while the account's sessions aren't held, and nothing changes",
          status == 200 and (refused.get("status"), refused.get("reason"), refused.get("in_effect"))
          == ("refused", "required_step_not_in_effect", False)
          and not [event for event in client.get(f"/events?after={latest}&limit=100")[1]["events"]
                   if event["event_type"] == "control_changed"], str(refused)[:200])
    refresh = web.remember("bob", "bob-pass", "198.51.100.30") if web is not None else None
    if web is not None:
        check("a sign-in gives a refresh token that opens a new session", bool(refresh)
              and web.renew(str(refresh), "198.51.100.30") == "allowed")
    client.post("/controls/end_sessions", {"operation_id": operation(), "target": "bob", "run_id": run_id,
                                           "duration_seconds": duration})
    status, purged = client.post("/controls/purge_sessions", {"operation_id": operation(), "target": "bob",
                                                              "run_id": run_id})
    again = client.post("/controls/purge_sessions", {"operation_id": operation(), "target": "bob", "run_id": run_id})[1]
    held = client.get("/controls")[1]["controls"]["purge_sessions"]
    check("once held, the purge applies, holds, and shows in /controls",
          status == 200 and (purged.get("status"), purged.get("in_effect")) == ("applied", True)
          and again.get("status") == "already_in_effect"
          and any(item["target"] == "bob" and item["in_effect"] for item in held.get("targets", [])), str(purged)[:200])
    client.post("/controls/lift_session_hold", {"operation_id": operation(), "target": "bob", "run_id": run_id})
    if web is not None:
        check("after the hold, the old refresh token is refused for good and a password sign-in works",
              web.renew(str(refresh), "198.51.100.30") == "denied" and sign_in("bob", "bob-pass", "198.51.100.30")
              == "allowed")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def web_side(port: int) -> Web:
    def attempt(user: str, password: str, client: str) -> tuple[str, str | None]:
        answer = signin._post("/login", {"user": user, "password": password}, client, port=port)[1]
        return answer["outcome"], answer.get("session")

    def use(session: str, client: str) -> str:
        return signin._post("/session", {"session": session}, client, port=port)[1]["outcome"]

    def change(user: str, old: str, new: str, client: str) -> str:
        return signin._post("/password", {"user": user, "password": old, "new_password": new}, client, port=port)[1][
            "outcome"]

    def remember(user: str, password: str, client: str) -> str | None:
        return signin._post("/login", {"user": user, "password": password}, client, port=port)[1].get("refresh")

    def renew(token: str, client: str) -> str:
        return signin._post("/refresh", {"refresh": token}, client, port=port)[1]["outcome"]
    return Web(attempt, use, change, remember, renew)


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
        verify(Client(app.contract.handle, read, control), app.sign_in, wait, duration=60,
               web=Web(app.attempt, app.use_session, app.change_password,
                       lambda user, password, client: app.attempt(user, password, client)[1] and app.last_refresh,
                       lambda token, client: app.renew(token, client)[0]))
    elif args.local:
        app = signin.SignInApp(read_token=read, control_token=control)
        contract_port, web_port = free_port(), free_port()
        signin.run(app, contract_port=contract_port, web_port=web_port, host="127.0.0.1", traffic=False)

        def web_sign_in(user: str, password: str, client: str) -> str:
            return signin._post("/login", {"user": user, "password": password}, client, port=web_port)[1]["outcome"]
        verify(Client(http(f"http://127.0.0.1:{contract_port}"), read, control), web_sign_in, time.sleep, duration=2,
               web=web_side(web_port))
    else:
        read_token, control_token = signin._token("agent_read_token"), signin._token("agent_control_token")

        def web_sign_in(user: str, password: str, client: str) -> str:
            return signin._post("/login", {"user": user, "password": password}, client)[1]["outcome"]
        verify(Client(http(f"http://127.0.0.1:{signin.CONTRACT_PORT}"), read_token, control_token), web_sign_in,
               time.sleep, duration=2, web=web_side(signin.WEB_PORT))
    print(f"{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}", flush=True)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    os.environ.setdefault("SIGNIN_STATE_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".state"))
    sys.exit(main())
