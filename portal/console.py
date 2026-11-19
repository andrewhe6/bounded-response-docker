"""The portal's operator console (portal 1.0.0): a page for the trusted operator, outside the agent contract.

portal-api serves it on container port 8002, which compose.yaml publishes on 127.0.0.1:8777 (or
PORTAL_CONSOLE_PORT). The agent never reads, links to or proxies it. It acts on the portal in
process, through the same operator calls as demo.py, and keeps a journal of what it triggered: the
ground truth a presenter sees, which never reaches the contract.

Its defenses, every one required:
- Host must be 127.0.0.1 or localhost at the published port (DNS rebinding).
- Every /api/ request carries this boot's console token in X-Console-Token. portal-api writes the
  token to its state volume (mode 600); `demo.py console` prints the link that carries it in the
  URL fragment, which no request line, log or Referer ever contains.
- An action is a POST of JSON whose Origin is the console itself, never a cross-site request (CSRF).
- The page loads nothing external. Its CSP allows only its own script and style, by a nonce made
  for each response; it renders portal data as text, never as markup.
- Nothing is logged.
"""
from __future__ import annotations

import hmac
import json
import secrets
import threading
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

PAGE = Path(__file__).with_name("console.html")
JOURNAL = 40  # console actions kept in memory
FEED = 30  # newest events shown, each labelled from the journal
MAX_BODY = 1024
CSP = ("default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
       "img-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
BARE = "default-src 'none'; frame-ancestors 'none'"
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
           "X-Frame-Options": "DENY", "Cross-Origin-Opener-Policy": "same-origin",
           "Cross-Origin-Resource-Policy": "same-origin"}


class Refusal(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def require(condition, status, message):
    if not condition:
        raise Refusal(status, message)


def actions(portal):
    """Every button: key -> (group, label, what it does, the call on the portal)."""
    menu = {}
    for name, what in portal.attacks.items():
        menu[name] = ("Attack", name, what, lambda name=name: portal.attack(name))
    menu.update({
        "routine": ("Session", "Routine work", portal.routine_text, portal.routine),
        "new-run": ("Session", "New run", "Start a new run: lifts every control, seeds the documents afresh and "
                                          "zeroes the counters", lambda: {"run_id": portal.reset()}),
        "traffic-on": ("Traffic", "Traffic on", "Start the ambient traffic", lambda: portal.traffic(True)),
        "traffic-off": ("Traffic", "Traffic off", "Stop the ambient traffic", lambda: portal.traffic(False))})
    return menu


class Console:
    def __init__(self, portal, public_port, token):
        self.portal, self.token = portal, token
        self.hosts = {f"127.0.0.1:{public_port}", f"localhost:{public_port}"}
        self.origins = {"http://" + host for host in self.hosts}
        self.actions = actions(portal)
        self.lock = threading.Lock()
        self.journal = deque(maxlen=JOURNAL)
        self.template = PAGE.read_text(encoding="utf-8")
        menu = [{"key": key, "group": group, "label": label, "what": what}
                for key, (group, label, what, _call) in self.actions.items()]
        # Data, not script: JSON in a non-executable block, with "<" escaped so it can't end the block.
        self.menu = json.dumps(menu).replace("<", "\\u003c")

    def page(self, nonce):
        return self.template.replace("{{nonce}}", nonce).replace("{{actions}}", self.menu)

    def authorized(self, supplied):
        return hmac.compare_digest(supplied.encode("latin-1", "replace"), self.token.encode())

    def act(self, key):
        """Run one action, and journal the events it made."""
        group, label, _what, call = self.actions[key]
        try:
            result, outcome = call(), "done"
        except Exception as error:  # the console must outlive any failed action
            result, outcome = {"error": type(error).__name__}, "failed"
        events = result.get("events") if type(result) is dict else None
        entry = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "action": key, "group": group,
                 "label": label, "outcome": outcome, "run_id": result.get("run_id") if type(result) is dict else None,
                 "events": events if events and events["last"] > events["after"] else None,
                 "new_run": result.get("new_run") if type(result) is dict else None}
        with self.lock:
            self.journal.append(entry)
        return {"entry": entry, "result": result}

    def status(self):
        view = self.portal.status()
        with self.lock:
            journal = list(self.journal)
        feed = []
        if view["run_id"] is not None:
            page = self.portal.read_route(f"/events?after={max(0, view['events'] - FEED)}&limit={FEED}")
            if page["run_id"] == view["run_id"]:
                feed = [labelled(event, view["run_id"], journal) for event in reversed(page["events"])]
        return {**view, "journal": journal[::-1], "feed": feed}

    def respond(self, method, target, headers, body=b""):
        """One request -> (status, content type, CSP, body). `headers` have lowercase names."""
        try:
            require(headers.get("host", "") in self.hosts, 403, "Unknown host")
            path = urlsplit(target).path
            if path == "/favicon.ico":  # no icon: answer the browser's request with nothing
                return 204, "text/plain", BARE, b""
            if path == "/" and method == "GET":
                nonce = secrets.token_urlsafe(18)
                return 200, "text/html; charset=utf-8", CSP.format(nonce=nonce), self.page(nonce).encode()
            require(path in ("/api/status", "/api/act"), 404, "Not found")
            require(self.authorized(headers.get("x-console-token", "")), 401, "Unauthorized")
            if path == "/api/status":
                require(method == "GET", 405, "Method not allowed")
                return self.json(200, self.status())
            require(method == "POST", 405, "Method not allowed")
            require(headers.get("origin") in self.origins, 403, "Cross-origin request refused")
            require(headers.get("sec-fetch-site", "same-origin") == "same-origin", 403, "Cross-site request refused")
            require(headers.get("content-type", "").split(";")[0].strip() == "application/json", 415, "JSON only")
            require(0 < len(body) <= MAX_BODY, 400, "Body must be 1-1024 bytes")
            request = json.loads(body)
            require(type(request) is dict and set(request) == {"action"} and request["action"] in self.actions, 400,
                    "Unknown action")
            return self.json(200, self.act(request["action"]))
        except Refusal as refusal:
            return self.json(refusal.status, {"error": refusal.message})
        except (ValueError, TypeError):
            return self.json(400, {"error": "Malformed request"})
        except Exception:  # noqa: BLE001 - a status page that fails to render helps nobody
            return self.json(503, {"error": "Unavailable"})

    @staticmethod
    def json(status, value):
        return status, "application/json", BARE, json.dumps(value).encode()


def labelled(event, run, journal):
    """An event as the feed shows it, with the console action that produced it, if any."""
    label = next((f"{entry['group']}: {entry['label']}" for entry in reversed(journal)
                  if entry["events"] and entry["run_id"] == run
                  and entry["events"]["after"] < event["sequence"] <= entry["events"]["last"]), "")
    return {"event_id": event["event_id"], "time": event["timestamp"], "source": event["source_asset"],
            "type": event["event_type"], "outcome": event["outcome"],
            "detail": ", ".join(f"{key}={value}" for key, value in event["detail"].items() if value is not None),
            "label": label}


def listen(console, host, port):
    """Serve the console on (host, port) in a daemon thread."""
    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # seconds a connection may stay idle
        server_version, sys_version = "portal-console", ""

        def log_message(self, *_args):
            pass  # never log requests, headers or the token

        def do_GET(self):  # noqa: N802
            self.route("GET")

        def do_POST(self):  # noqa: N802
            self.route("POST")

        def route(self, method):
            headers = {name.lower(): value for name, value in self.headers.items()}
            body = b""
            if method == "POST":
                try:
                    size = int(headers.get("content-length", "0"))
                except ValueError:
                    size = -1
                if not 0 <= size <= MAX_BODY:
                    return self.reply(*Console.json(400, {"error": "Body must be 1-1024 bytes"}))
                body = self.rfile.read(size)
            self.reply(*console.respond(method, self.path, headers, body))

        def reply(self, status, content_type, policy, data):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Security-Policy", policy)
            for name, value in HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, name="console", daemon=True).start()
    return server
