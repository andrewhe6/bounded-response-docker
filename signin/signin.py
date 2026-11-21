"""The demo sign-in app: a small web app with synthetic accounts that the bounded response agent watches.

People sign in with a name and a password; every attempt is the agent contract's standard `login`
event (contract 1.1.0), with the account tried and the client's address. The app serves the agent
contract 1.2.0 natively through its vendored `contract_kit`, with two operations whose target the
request names, each declaring the targets it always refuses (`protected_targets`, 1.2.0):

- `rate_limit_logins` limits one client's sign-in attempts per minute, for a while: a temporary
  control the app lifts by itself when its time is up, with or without an agent running. The app's
  own health checker (`127.0.0.1`, `::1`) is never limited.
- `disable_account` disables one demo account until it is enabled again. The `admin` account is
  never disabled.

Client addresses: inside Docker every request seems to come from the Docker network, so the
operator CLI and the ambient traffic name a synthetic client address in the `X-Demo-Client`
header, which the app honors only from loopback (inside its own container). Test clients use the
documentation range `198.51.100.0/24`; nothing here is a real address or a real account.

Run it with `python signin.py serve` (Docker runs that), and drive it with `python signin.py
attack|routine|status|reset` from inside the container. Standard library and the vendored kit only.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from contract_kit.listener import serve
from contract_kit.system import ContractSystem, Health, TargetedAction

VERSION = "1.0.0"
ACCOUNTS = {"alice": "alice-pass", "bob": "bob-pass", "carol": "carol-pass", "dana": "dana-pass",
            "admin": "admin-pass"}
ADMIN = "admin"
HEALTH_CHECKERS = ("127.0.0.1", "::1")
AMBIENT_CLIENTS = tuple(f"198.51.100.{number}" for number in range(20, 30))
ATTACKER = "198.51.100.7"
STATE = Path(os.environ.get("SIGNIN_STATE_DIR", "/state"))
SECRETS = Path(os.environ.get("SIGNIN_SECRETS_DIR", "/run/secrets"))
CONTRACT_PORT, WEB_PORT = 8000, 8001


def _token(name: str) -> str | None:
    try:
        value = (SECRETS / name).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value if len(value) >= 16 else None


def _deployment() -> str:
    """This installation's ID: kept in the state volume, so it survives a restart and a reset."""
    path = STATE / "deployment-id"
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        value = "signin-" + secrets.token_hex(6)
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            path.write_text(value + "\n", encoding="utf-8")
        except OSError:
            pass
        return value


class SignInApp:
    """The app's state and its contract side. `clock` lets a check move time on."""

    def __init__(self, *, read_token: str | None = None, control_token: str | None = None,
                 deployment_id: str | None = None, clock: Callable[[], datetime] | None = None) -> None:
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.lock = threading.RLock()
        self.limits: dict[str, int] = {}               # client -> attempts allowed per minute
        self.attempts: dict[str, list[datetime]] = {}  # client -> its recent attempts
        self.disabled: set[str] = set()
        self.signed_in = 0
        self.contract = ContractSystem(
            system="signin", event_prefix="sgn", deployment_id=deployment_id or "signin-dep-0001",
            business_unit="sign_ins", health=self.health,
            # Without a provisioned control identity the app makes one nobody else knows: no control runs.
            control_token=control_token or secrets.token_urlsafe(32), read_token=read_token,
            event_types=["login"], functions=[{"id": "sign-in", "label": "Signing in"}],
            counters=[{"series": "logins", "labels": ["outcome"], "unit": "attempts"}], clock=self.clock)
        self.contract.add_action(TargetedAction(
            name="rate_limit_logins", kind="rate_limit", target_type="client", target_format="ip_address",
            target_description="one client address, named in the request",
            description="Limit how often one client may try to sign in, for a while.", disruption=1,
            switch=self._limit, state=lambda client: client in self.limits,
            eligible=lambda client: client not in HEALTH_CHECKERS, protected_targets=HEALTH_CHECKERS,
            parameters={"per_minute": (1, 30, "Sign-in attempts allowed per minute")}, max_duration_seconds=3600,
            reversal="lift_login_limit", reversal_description="Lift one client's sign-in limit."))
        self.contract.add_action(TargetedAction(
            name="disable_account", kind="disable_account", target_type="account", target_format="identifier",
            target_description="one demo account, named in the request", description="Disable one demo account.",
            disruption=3, switch=self._disable, state=lambda account: account in self.disabled,
            eligible=lambda account: account in ACCOUNTS and account != ADMIN, protected_targets=(ADMIN,),
            reversal="enable_account", reversal_description="Enable the account again."))
        self.contract.new_run()

    # ----- the controls -----

    def _limit(self, on: bool, client: str, parameters: dict[str, int]) -> None:
        with self.lock:
            if on:
                self.limits[client] = parameters["per_minute"]
            else:
                self.limits.pop(client, None)

    def _disable(self, on: bool, account: str, parameters: dict[str, int]) -> None:
        with self.lock:
            if on:
                self.disabled.add(account)
            else:
                self.disabled.discard(account)

    # ----- the app -----

    def health(self) -> Health:
        return Health(True, "People can sign in to the demo app.", {"web": True}, self.signed_in)

    def sign_in(self, user: str, password: str, client: str) -> str:
        """One attempt: `allowed`, or `denied` for a wrong password, an unknown or disabled account, or
        a client over its limit. Recorded as a standard `login` event."""
        with self.lock:
            self.contract.sweep()
            now = self.clock()
            recent = [moment for moment in self.attempts.get(client, []) if now - moment < timedelta(minutes=1)]
            self.attempts[client] = [*recent, now][-100:]
            limited = client in self.limits and len(recent) >= self.limits[client]
            known = user in ACCOUNTS
            ok = not limited and known and user not in self.disabled and ACCOUNTS[user] == password
            self.signed_in += ok
            reason = (None if ok else "limited" if limited else "disabled" if user in self.disabled
                      else "bad_credentials")
            self.contract.record("login", "web", "allowed" if ok else "denied", user=user[:40] if known or user else None,
                                 address=client, method="password", reason=reason)
            self.contract.count("logins", outcome="allowed" if ok else "denied")
            return "allowed" if ok else "denied"

    def routine(self, rng: random.Random) -> str:
        """One ambient sign-in: mostly right, now and then one mistyped password."""
        user = rng.choice([name for name in ACCOUNTS if name != ADMIN])
        password = ACCOUNTS[user] if rng.random() > 0.1 else "mistyped"
        return self.sign_in(user, password, rng.choice(AMBIENT_CLIENTS))

    def reset(self) -> str:
        """A new run: the app lifts its own controls first."""
        with self.lock:
            self.limits.clear()
            self.disabled.clear()
            self.attempts.clear()
            return self.contract.new_run()

    def status(self) -> dict[str, Any]:
        with self.lock:
            self.contract.sweep()
            return {"run_id": self.contract.run_id, "limits": dict(self.limits), "disabled": sorted(self.disabled),
                    "signed_in": self.signed_in}


# ----- HTTP -----

def web_handler(app: SignInApp) -> type[BaseHTTPRequestHandler]:
    class Web(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # no request is logged: a line could carry a password
            return

        def _answer(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _client(self) -> str:
            peer = self.client_address[0]
            given = self.headers.get("X-Demo-Client", "")
            # The synthetic client address, honored only from inside the app's own container.
            return given[:45] if peer in HEALTH_CHECKERS and given else peer

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/ready":
                self._answer(200, {"ready": True, "version": VERSION})
            elif self.path == "/status" and self.client_address[0] in HEALTH_CHECKERS:
                self._answer(200, app.status())
            else:
                self._answer(404, {"error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if 0 < length <= 1024 else b""
            peer_ok = self.client_address[0] in HEALTH_CHECKERS
            if self.path == "/login":
                try:
                    data = json.loads(body)
                    user, password = str(data["user"])[:40], str(data["password"])[:80]
                except (ValueError, KeyError, TypeError):
                    self._answer(400, {"error": "Send a user and a password."})
                    return
                outcome = app.sign_in(user, password, self._client())
                self._answer(200 if outcome == "allowed" else 401, {"outcome": outcome})
            elif self.path == "/reset" and peer_ok:
                self._answer(200, {"run_id": app.reset()})
            else:
                self._answer(404, {"error": "not_found"})
    return Web


def run(app: SignInApp, *, contract_port: int = CONTRACT_PORT, web_port: int = WEB_PORT, host: str = "0.0.0.0",
        names: tuple[str, ...] = (), traffic: bool = True, interval: float = 5.0) -> tuple[Any, Any]:
    contract = serve(app.contract, host, contract_port, names=names)
    web = ThreadingHTTPServer((host, web_port), web_handler(app))
    threading.Thread(target=web.serve_forever, name="signin-web", daemon=True).start()

    def clock_loop() -> None:
        rng = random.Random()
        last = time.monotonic()
        while True:
            time.sleep(1)
            app.contract.sweep()  # the app's own clock lifts a limit whose time is up, agent or not
            if traffic and time.monotonic() - last >= interval:
                last = time.monotonic()
                app.routine(rng)
    threading.Thread(target=clock_loop, name="signin-clock", daemon=True).start()
    return contract, web


# ----- the operator CLI -----

def _post(path: str, payload: dict[str, Any], client: str | None = None, port: int = WEB_PORT) -> tuple[int, Any]:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(payload).encode(),
                                     method="POST", headers={"Content-Type": "application/json",
                                                             **({"X-Demo-Client": client} if client else {})})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The demo sign-in app and its operator CLI.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="run the app (Docker runs this)")
    attack = sub.add_parser("attack", help="repeated failed sign-ins from one test client")
    attack.add_argument("--client", default=ATTACKER)
    attack.add_argument("--user", default="dana")
    attack.add_argument("--count", type=int, default=8)
    attack.add_argument("--every", type=float, default=1.0, help="seconds between attempts")
    routine = sub.add_parser("routine", help="one ordinary sign-in")
    routine.add_argument("--user", default="alice")
    routine.add_argument("--client", default=AMBIENT_CLIENTS[0])
    sub.add_parser("status", help="the app's limits and disabled accounts")
    sub.add_parser("reset", help="a new run: every control lifted")
    args = parser.parse_args(argv)
    if args.command == "serve":
        public = os.environ.get("SIGNIN_CONTRACT_PUBLIC_PORT", "8780")
        app = SignInApp(read_token=_token("agent_read_token"), control_token=_token("agent_control_token"),
                        deployment_id=_deployment())
        run(app, names=(f"127.0.0.1:{public}", f"localhost:{public}", "signin"),
            traffic=os.environ.get("SIGNIN_TRAFFIC", "on") != "off",
            interval=max(1.0, min(60.0, float(os.environ.get("SIGNIN_TRAFFIC_INTERVAL", "5")))))
        print(f"signin {VERSION}: contract on {CONTRACT_PORT}, web on {WEB_PORT}", flush=True)
        while True:
            time.sleep(3600)
    if args.command == "attack":
        outcomes = []
        for _ in range(max(1, min(args.count, 500))):
            outcomes.append(_post("/login", {"user": args.user, "password": "not-the-password"}, args.client)[1]
                            .get("outcome"))
            time.sleep(max(0.0, min(args.every, 10.0)))
        print(f"{len(outcomes)} failed sign-ins as {args.user} from {args.client}: "
              f"{outcomes.count('denied')} denied", flush=True)
        return 0
    if args.command == "routine":
        print(_post("/login", {"user": args.user, "password": ACCOUNTS.get(args.user, "")}, args.client)[1])
        return 0
    if args.command == "status":
        with urllib.request.urlopen(f"http://127.0.0.1:{WEB_PORT}/status", timeout=5) as response:
            print(json.dumps(json.loads(response.read()), indent=2))
        return 0
    print(_post("/reset", {})[1])
    return 0


if __name__ == "__main__":
    sys.exit(main())
