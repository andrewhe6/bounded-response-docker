"""The demo sign-in app: a small web app with synthetic accounts that the bounded response agent watches.

People sign in with a name and a password and get a session; every attempt is the agent contract's
standard `login` event (contract 1.1.0), with the account tried and the client's address, and a change of
password is a `credential_change` event. The app serves the agent contract 1.5.0 natively through its
vendored `contract_kit`, with five operations whose target the request names, each declaring the targets
it always refuses (`protected_targets`, 1.2.0):

- `rate_limit_logins` limits one client's sign-in attempts per minute, for a while: a temporary
  control the app lifts by itself when its time is up, with or without an agent running. The app's
  own health checker (`127.0.0.1`, `::1`) is never limited.
- `disable_account` disables one demo account until it is enabled again. The `admin` account is
  never disabled.
- 1.1.0 (agent contract 1.3.0): `block_client` refuses every request from one client for a while;
  `end_sessions` ends one account's sessions and holds its sign-ins for a while; `reset_credential`
  makes one account set a new password before it signs in again, until it does (the app ends the
  control itself then) or the reset is lifted. Each has a reversal, and `admin` and the health
  checker are never their targets.
- 1.3.0 (agent contract 1.5.0): a sign-in that works also gives a refresh token, which `/refresh` turns into a
  new session (a `login` event with method `refresh`); `purge_sessions` forgets every refresh token of one
  account for good, once `end_sessions` holds it: a change with no undo, so the account signs in fresh.

Client addresses: inside Docker every request seems to come from the Docker network, so the
operator CLI and the ambient traffic name a synthetic client address in the `X-Demo-Client`
header, which the app honors only from loopback (inside its own container). Test clients use the
documentation range `198.51.100.0/24`; nothing here is a real address or a real account.

Run it with `python signin.py serve` (Docker runs that), and drive it with `python signin.py
attack|spread|routine|status|reset` from inside the container (`attack --succeed` signs in at the end with
the right password; `spread` tries one account from many clients). Standard library and the vendored kit only.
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

VERSION = "1.3.0"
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
        self.passwords = dict(ACCOUNTS)                # a person may set a new one
        self.blocked: set[str] = set()                 # clients refused for a while
        self.held: set[str] = set()                    # accounts whose sign-ins are held after their sessions ended
        self.reset_required: set[str] = set()          # accounts that must set a new password first
        self.sessions: dict[str, tuple[str, str]] = {}  # session -> (account, client)
        self.refresh: dict[str, tuple[str, str]] = {}   # 1.3.0: refresh token -> (account, client)
        self.purged: set[str] = set()                   # 1.3.0: accounts whose refresh tokens were forgotten
        self.last_refresh: str | None = None            # the refresh token the newest sign-in gave
        self.contract = ContractSystem(
            system="signin", event_prefix="sgn", deployment_id=deployment_id or "signin-dep-0001",
            business_unit="sign_ins", health=self.health,
            # Without a provisioned control identity the app makes one nobody else knows: no control runs.
            control_token=control_token or secrets.token_urlsafe(32), read_token=read_token,
            event_types=["login", "credential_change"], functions=[{"id": "sign-in", "label": "Signing in"}],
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
        self.contract.add_action(TargetedAction(
            name="block_client", kind="block_client", target_type="client", target_format="ip_address",
            target_description="one client address, named in the request",
            description="Refuse every request from one client, for a while.", disruption=2,
            switch=self._block, state=lambda client: client in self.blocked,
            eligible=lambda client: client not in HEALTH_CHECKERS, protected_targets=HEALTH_CHECKERS,
            max_duration_seconds=3600, reversal="unblock_client",
            reversal_description="Accept the client's requests again."))
        self.contract.add_action(TargetedAction(
            name="end_sessions", kind="end_sessions", target_type="account", target_format="identifier",
            target_description="one demo account, named in the request",
            description="End one account's sessions and hold its sign-ins for a while.", disruption=2,
            switch=self._end_sessions, state=lambda account: account in self.held,
            eligible=lambda account: account in ACCOUNTS and account != ADMIN, protected_targets=(ADMIN,),
            max_duration_seconds=900, reversal="lift_session_hold",
            reversal_description="Let the account sign in again."))
        self.contract.add_action(TargetedAction(
            name="reset_credential", kind="reset_credential", target_type="account", target_format="identifier",
            target_description="one demo account, named in the request",
            description="The account must set new credentials before it signs in again.", disruption=3,
            switch=self._reset, state=lambda account: account in self.reset_required,
            eligible=lambda account: account in ACCOUNTS and account != ADMIN, protected_targets=(ADMIN,),
            reversal="cancel_reset", reversal_description="Accept the account's current credentials again."))
        # 1.3.0 (agent contract 1.5.0, decision D74): a change with no undo, once its reversible step holds.
        self.contract.add_action(TargetedAction(
            name="purge_sessions", kind="purge", target_type="account", target_format="identifier",
            target_description="one demo account, named in the request",
            description="Forget every refresh token of one account: it signs in again with its password.",
            disruption=4, switch=self._purge, state=lambda account: account in self.purged,
            eligible=lambda account: account in ACCOUNTS and account != ADMIN, protected_targets=(ADMIN,),
            permanent_reason="The refresh tokens are destroyed, not set aside: none can be given back, so every "
                             "device signs in again.",
            requires="end_sessions"))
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

    def _block(self, on: bool, client: str, parameters: dict[str, int]) -> None:
        with self.lock:
            (self.blocked.add if on else self.blocked.discard)(client)

    def _end_sessions(self, on: bool, account: str, parameters: dict[str, int]) -> None:
        with self.lock:
            if on:
                self.held.add(account)
                for session in [key for key, (user, _) in self.sessions.items() if user == account]:
                    del self.sessions[session]
            else:
                self.held.discard(account)

    def _purge(self, on: bool, account: str, parameters: dict[str, int]) -> None:
        with self.lock:
            if on:
                self.purged.add(account)
                for token in [key for key, (user, _) in self.refresh.items() if user == account]:
                    del self.refresh[token]

    def _reset(self, on: bool, account: str, parameters: dict[str, int]) -> None:
        with self.lock:
            (self.reset_required.add if on else self.reset_required.discard)(account)

    # ----- the app -----

    def health(self) -> Health:
        return Health(True, "People can sign in to the demo app.", {"web": True}, self.signed_in)

    def sign_in(self, user: str, password: str, client: str) -> str:
        """One attempt: `allowed`, or `denied` for a client refused or over its limit, a disabled or held
        account, a password that must be changed first, or a wrong password or unknown account.
        Recorded as a standard `login` event; a sign-in that works opens a session."""
        return self.attempt(user, password, client)[0]

    def attempt(self, user: str, password: str, client: str) -> tuple[str, str | None]:
        """`sign_in`, with the session a sign-in that works opens."""
        with self.lock:
            self.contract.sweep()
            now = self.clock()
            recent = [moment for moment in self.attempts.get(client, []) if now - moment < timedelta(minutes=1)]
            self.attempts[client] = [*recent, now][-100:]
            limited = client in self.limits and len(recent) >= self.limits[client]
            known = user in self.passwords
            right = known and self.passwords[user] == password
            reason = ("blocked" if client in self.blocked else "limited" if limited
                      else "disabled" if user in self.disabled else "held" if user in self.held
                      else "bad_credentials" if not right else "reset_required" if user in self.reset_required
                      else None)
            ok = reason is None
            self.signed_in += ok
            self.contract.record("login", "web", "allowed" if ok else "denied", user=user[:40] if known or user else None,
                                 address=client, method="password", reason=reason)
            self.contract.count("logins", outcome="allowed" if ok else "denied")
            session = None
            if ok:
                session = "ses-" + secrets.token_hex(8)
                self.sessions[session] = (user, client)
                while len(self.sessions) > 500:
                    self.sessions.pop(next(iter(self.sessions)))
                self.last_refresh = "ref-" + secrets.token_hex(8)
                self.refresh[self.last_refresh] = (user, client)
                while len(self.refresh) > 500:
                    self.refresh.pop(next(iter(self.refresh)))
            return ("allowed" if ok else "denied"), session

    def renew(self, token: str, client: str) -> tuple[str, str | None]:
        """1.3.0: a refresh token for a new session, recorded as a standard `login` event with method `refresh`:
        refused for a blocked client, a disabled or held account, or a token the app doesn't hold (never issued, or
        forgotten by `purge_sessions`)."""
        with self.lock:
            self.contract.sweep()
            found = self.refresh.get(token)
            user = found[0] if found else None
            reason = ("blocked" if client in self.blocked else "unknown_token" if user is None
                      else "disabled" if user in self.disabled else "held" if user in self.held else None)
            ok = reason is None
            self.signed_in += ok
            self.contract.record("login", "web", "allowed" if ok else "denied", user=user, address=client,
                                 method="refresh", reason=reason)
            self.contract.count("logins", outcome="allowed" if ok else "denied")
            if not ok or user is None:
                return "denied", None
            session = "ses-" + secrets.token_hex(8)
            self.sessions[session] = (user, client)
            return "allowed", session

    def use_session(self, session: str, client: str) -> str:
        """Whether a session still lets its account in: `allowed` or `denied`. Never recorded."""
        with self.lock:
            self.contract.sweep()
            found = self.sessions.get(session)
            ok = (found is not None and client not in self.blocked and found[0] not in self.disabled
                  and found[0] not in self.held)
            return "allowed" if ok else "denied"

    def change_password(self, user: str, old: str, new: str, client: str) -> str:
        """A person sets a new password with the current one: `allowed` or `denied`, recorded as a
        `credential_change` event. A reset in effect for the account ends then, as the app's own act."""
        with self.lock:
            self.contract.sweep()
            ok = (client not in self.blocked and user in self.passwords and user not in self.disabled
                  and self.passwords[user] == old and 8 <= len(new) <= 80 and new != old)
            self.contract.record("credential_change", "web", "allowed" if ok else "denied",
                                 user=user[:40] if user in self.passwords else None, address=client)
            if ok:
                self.passwords[user] = new
                if user in self.reset_required:
                    self.contract.end("reset_credential", user, "credentials_changed")
            return "allowed" if ok else "denied"

    def routine(self, rng: random.Random) -> str:
        """One ambient sign-in: mostly right, now and then one mistyped password."""
        user = rng.choice([name for name in ACCOUNTS if name != ADMIN])
        password = self.passwords[user] if rng.random() > 0.1 else "mistyped"
        return self.sign_in(user, password, rng.choice(AMBIENT_CLIENTS))

    def reset(self) -> str:
        """A new run: the app lifts its own controls first."""
        with self.lock:
            self.limits.clear()
            self.disabled.clear()
            self.attempts.clear()
            self.blocked.clear()
            self.held.clear()
            self.reset_required.clear()
            self.sessions.clear()
            self.refresh.clear()
            self.purged.clear()
            self.passwords = dict(ACCOUNTS)
            return self.contract.new_run()

    def status(self) -> dict[str, Any]:
        with self.lock:
            self.contract.sweep()
            return {"run_id": self.contract.run_id, "limits": dict(self.limits), "disabled": sorted(self.disabled),
                    "blocked": sorted(self.blocked), "held": sorted(self.held),
                    "reset_required": sorted(self.reset_required), "sessions": len(self.sessions),
                    "refresh_tokens": len(self.refresh), "purged": sorted(self.purged),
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
                with app.lock:
                    outcome, session = app.attempt(user, password, self._client())
                    refresh = app.last_refresh if session else None
                self._answer(200 if outcome == "allowed" else 401,
                             {"outcome": outcome, **({"session": session, "refresh": refresh} if session else {})})
            elif self.path == "/refresh":
                try:
                    token = str(json.loads(body)["refresh"])[:40]
                except (ValueError, KeyError, TypeError):
                    self._answer(400, {"error": "Send a refresh token."})
                    return
                outcome, session = app.renew(token, self._client())
                self._answer(200 if outcome == "allowed" else 401,
                             {"outcome": outcome, **({"session": session} if session else {})})
            elif self.path == "/session":
                try:
                    session = str(json.loads(body)["session"])[:40]
                except (ValueError, KeyError, TypeError):
                    self._answer(400, {"error": "Send a session."})
                    return
                outcome = app.use_session(session, self._client())
                self._answer(200 if outcome == "allowed" else 401, {"outcome": outcome})
            elif self.path == "/password":
                try:
                    data = json.loads(body)
                    user, old, new = str(data["user"])[:40], str(data["password"])[:80], str(data["new_password"])[:80]
                except (ValueError, KeyError, TypeError):
                    self._answer(400, {"error": "Send a user, the password and a new password."})
                    return
                outcome = app.change_password(user, old, new, self._client())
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
    attack.add_argument("--succeed", action="store_true", help="then sign in with the right password")
    spread = sub.add_parser("spread", help="one failed sign-in for one account from each of several test clients")
    spread.add_argument("--user", default="carol")
    spread.add_argument("--clients", type=int, default=5)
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
        if args.succeed:
            answer = _post("/login", {"user": args.user, "password": ACCOUNTS.get(args.user, "")}, args.client)[1]
            print(f"then the right password: {answer.get('outcome')}", flush=True)
        return 0
    if args.command == "spread":
        clients = [f"198.51.100.{40 + number}" for number in range(max(1, min(args.clients, 20)))]
        outcomes = [_post("/login", {"user": args.user, "password": "not-the-password"}, client)[1].get("outcome")
                    for client in clients]
        print(f"one failed sign-in as {args.user} from each of {len(clients)} clients: "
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
