"""The attack range's console: the lab operator's page, outside the agent contract.

The range serves it on container port 8002, which compose.yaml publishes on 127.0.0.1:8787 (or
RANGE_CONSOLE_PORT). The agent never reads, links to or proxies it. It launches catalogue entries (one, a
selection together or staggered, a random pick, Random xN), stops them, arms the faults, turns ordinary work on
and off and starts a new run; it keeps the ground truth: each launch with its technique, its seed, the events it
made and the actions that would counter it.

Its defenses, every one required (as the warehouse lab's console):
- Host must be 127.0.0.1 or localhost at the published port, or 127.0.0.1 at the container port for the CLI
  inside the container (DNS rebinding).
- Every /api/ request carries this boot's token in X-Console-Token. The range writes the token in its state
  folder (mode 600); `python range_app.py console` prints the link that carries it in the URL fragment, which no
  request line, log or Referer ever contains.
- An action is a POST of JSON whose Origin is the console itself (CSRF), of at most 2048 bytes, strictly checked.
- The page loads nothing external. Its CSP allows only its own script and style, by a nonce made for each
  response; it renders range data as text, never as markup.
- Nothing is logged.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import catalogue
import range_app

PAGE = Path(__file__).with_name("console.html")
FEED = 40
CSP = ("default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
       "img-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
           "X-Frame-Options": "DENY", "Cross-Origin-Opener-Policy": "same-origin",
           "Cross-Origin-Resource-Policy": "same-origin"}
ACTIONS = {"launch": {"entries", "stagger"}, "random": {"count", "tactic", "stagger"}, "stop": set(), "reset": set(),
           "traffic": {"on"}, "fault": {"fault"}}


class Refusal(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


def require(condition: bool, message: str, status: int = 400) -> None:
    if not condition:
        raise Refusal(status, message)


def token_path() -> Path:
    return range_app.STATE / "console-token"


def link(public_port: int) -> str:
    """The console's link for this boot: its token rides in the fragment."""
    token = token_path().read_text(encoding="utf-8").strip()
    return f"http://127.0.0.1:{public_port}/#token={token}"


def _number(value: Any, low: float, high: float, name: str) -> float:
    require(type(value) in (int, float) and low <= value <= high, f"{name} is a number from {low:g} to {high:g}.")
    return float(value)


class Console:
    def __init__(self, company: range_app.Range, launcher: range_app.Launcher, public_port: int,
                 *, token: str | None = None, write_token: bool = True) -> None:
        self.range, self.launcher = company, launcher
        self.hosts = {f"127.0.0.1:{public_port}", f"localhost:{public_port}", f"127.0.0.1:{range_app.CONSOLE_PORT}"}
        self.origins = {"http://" + host for host in self.hosts}
        self.token = token or secrets.token_urlsafe(32)
        if write_token:
            path = token_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.token, encoding="utf-8")
            path.chmod(0o600)
        self.template = PAGE.read_text(encoding="utf-8")
        cards = {"entries": [item.card() for item in catalogue.CATALOGUE], "tactics": list(catalogue.TACTICS),
                 "faults": [*range_app.FAULTS, "clear"]}
        # Data, not script: JSON in a non-executable block, with "<" escaped so it can't end the block.
        self.cards = json.dumps(cards).replace("<", "\\u003c")

    def page(self, nonce: str) -> str:
        return self.template.replace("{{nonce}}", nonce).replace("{{catalogue}}", self.cards)

    def authorized(self, supplied: str) -> bool:
        return hmac.compare_digest(supplied.encode("latin-1", "replace"), self.token.encode())

    def act(self, body: Any) -> dict[str, Any]:
        """One checked action; its answer says what it did."""
        require(type(body) is dict and body.get("action") in ACTIONS, "Unknown action")
        action = body["action"]
        require(set(body) - {"action"} <= ACTIONS[action], "Unknown field")
        if action == "launch":
            entries = body.get("entries")
            require(type(entries) is list and 1 <= len(entries) <= 10 and all(
                type(item) is str and item in catalogue.BY_ID for item in entries), "Launch 1 to 10 catalogue entries.")
            launches = self.launcher.launch(entries, stagger=_number(body.get("stagger", 0), 0, 60, "stagger"))
            return {"launched": [launch.summary() for launch in launches]}
        if action == "random":
            tactic = body.get("tactic")
            require(tactic is None or tactic in catalogue.TACTICS, "Unknown tactic")
            count = body.get("count", 1)
            require(type(count) is int and 1 <= count <= 10, "count is 1 to 10.")
            try:
                launches = self.launcher.random(count, tactic=tactic,
                                                stagger=_number(body.get("stagger", 0), 0, 60, "stagger"))
            except ValueError as error:
                raise Refusal(400, str(error)) from None
            return {"launched": [launch.summary() for launch in launches]}
        if action == "stop":
            return {"stopped": self.launcher.stop()}
        if action == "reset":
            self.launcher.stop()
            return {"run_id": self.range.reset()}
        if action == "traffic":
            require(type(body.get("on")) is bool, "on is true or false.")
            self.range.traffic = body["on"]
            return {"traffic": self.range.traffic}
        require(body.get("fault") in (*range_app.FAULTS, "clear"), "Unknown fault")
        return self.range.arm(body["fault"])

    def status(self) -> dict[str, Any]:
        company = self.range
        now = company.health()
        health = {"healthy": now.healthy, "requirement": now.requirement, "services": now.services,
                  "business_count": now.business_count}
        with self.launcher.lock:
            launches = list(self.launcher.journal)
        made = {event_id: launch.id for launch in launches for event_id in launch.events}
        with company.contract._lock:  # noqa: SLF001 - the console reads its own range's newest events
            events = list(company.contract._events)[-FEED:]  # noqa: SLF001
        feed = [{"event_id": event["event_id"], "time": event["timestamp"], "source": event["source_asset"],
                 "type": event["event_type"], "outcome": event["outcome"],
                 "detail": ", ".join(f"{key}={value}" for key, value in event["detail"].items()),
                 "launch": made.get(event["event_id"], "")} for event in reversed(events)]
        return {"version": range_app.VERSION, "health": health, "range": company.status(),
                "launches": [launch.summary() for launch in reversed(launches)], "feed": feed}


def handler(console: Console) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        timeout = 10
        server_version, sys_version = "range-console", ""

        def log_message(self, *_args: Any) -> None:
            pass  # Never log requests, headers or the token.

        def do_GET(self) -> None:  # noqa: N802
            self.route("GET")

        def do_POST(self) -> None:  # noqa: N802
            self.route("POST")

        def route(self, method: str) -> None:
            try:
                require(self.headers.get("Host", "") in console.hosts, "Unknown host", 403)
                path = urllib.parse.urlsplit(self.path).path
                if path == "/favicon.ico":
                    return self.reply(204, b"", "text/plain", "default-src 'none'; frame-ancestors 'none'")
                if path == "/" and method == "GET":
                    nonce = secrets.token_urlsafe(18)
                    return self.reply(200, console.page(nonce).encode(), "text/html; charset=utf-8",
                                      CSP.format(nonce=nonce))
                require(path in ("/api/status", "/api/act"), "Not found", 404)
                require(console.authorized(self.headers.get("X-Console-Token", "")), "Unauthorized", 401)
                if path == "/api/status":
                    require(method == "GET", "Method not allowed", 405)
                    return self.json(200, console.status())
                require(method == "POST", "Method not allowed", 405)
                require(self.headers.get("Origin") in console.origins, "Cross-origin request refused", 403)
                require(self.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin",
                        "Cross-site request refused", 403)
                require(self.headers.get("Content-Type", "").split(";")[0].strip() == "application/json",
                        "JSON only", 415)
                size = int(self.headers.get("Content-Length", "0"))
                require(0 < size <= 2048, "Body must be 1-2048 bytes")
                self.json(200, console.act(json.loads(self.rfile.read(size))))
            except Refusal as refusal:
                self.json(refusal.status, {"error": refusal.message})
            except (ValueError, TypeError):
                self.json(400, {"error": "Malformed request"})

        def json(self, status: int, result: Any) -> None:
            self.reply(status, json.dumps(result).encode(), "application/json",
                       "default-src 'none'; frame-ancestors 'none'")

        def reply(self, status: int, data: bytes, content_type: str, policy: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Security-Policy", policy)
            for name, value in HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

    return Handler


def start(company: range_app.Range, launcher: range_app.Launcher, public_port: int, *, host: str = "0.0.0.0",
          port: int = range_app.CONSOLE_PORT, **options: Any) -> tuple[Console, ThreadingHTTPServer]:
    console = Console(company, launcher, public_port, **options)
    server = ThreadingHTTPServer((host, port), handler(console))
    threading.Thread(target=server.serve_forever, name="range-console", daemon=True).start()
    return console, server
