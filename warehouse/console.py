"""The lab's operator console (3.0.0): a page for the trusted operator, outside the API contract.

The coordinator serves it on container port 8002, which compose.yaml publishes on 127.0.0.1:8767
(or LAB_CONSOLE_PORT). The agent never reads, links to or proxies it. It acts on the lab
in-process, through the same operator and control routes as demo.py, and keeps a journal of what
it triggered: the ground truth a presenter sees, which never reaches the read API.

Its defenses, every one required:
- Host must be 127.0.0.1 or localhost at the published port (DNS rebinding).
- Every /api/ request carries this boot's console token in X-Console-Token. The coordinator writes
  the token next to the control token (mode 600); `demo.py console` prints the link that carries it
  in the URL fragment, which no request line, log or Referer ever contains.
- An action is a POST of JSON whose Origin is the console itself, never a cross-site request (CSRF).
- The page loads nothing external. Its CSP allows only its own script and style, by a nonce made
  for each response; it renders lab data as text, never as markup.
- Nothing is logged.
"""
from __future__ import annotations

import hmac
import json
import secrets
import urllib.parse
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import demo
import service
from service import Rejected, require

PAGE = Path(__file__).with_name("console.html")
JOURNAL = 40  # console actions kept in memory
FEED = 30  # newest events shown, each labelled from the journal
CSP = ("default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
       "img-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
           "X-Frame-Options": "DENY", "Cross-Origin-Opener-Policy": "same-origin",
           "Cross-Origin-Resource-Policy": "same-origin"}


def token_path():
    """The console token's file: next to the control token, so each mode keeps both together."""
    return service.TOKEN_PATH.with_name("console-token")


def _actions():
    """Every button: key -> (group, label, what it does, the call on an operator client)."""
    actions = {"new-run": ("Session", "New run", "Start a new run: clears events, counts, controls and faults",
                           lambda c: c.reset())}
    for kind, what in demo.ATTACKS.items():
        actions[kind] = ("Attack", kind, what, lambda c, kind=kind: c.attack(kind))
    for name, what in (("normal", "Three ordinary order steps in a new run"),
                       ("suspicious", "Three helper uploads in a new run"),
                       ("benign_bulk", "An approved change, then three bulk uploads, in a new run"),
                       ("verification_failure", "A fault armed for the next forward control, then three "
                                                "helper uploads, in a new run")):
        actions[name] = ("Scenario", name, what, lambda c, name=name: c.scenario(name, 0))
    actions.update({
        "traffic-on": ("Traffic", "Traffic on", "Start the ambient business traffic", lambda c: c.traffic(True)),
        "traffic-off": ("Traffic", "Traffic off", "Stop the ambient business traffic", lambda c: c.traffic(False)),
        "fault-arm": ("Fault", "Arm fault", "The next forward control makes the order service fail",
                      lambda c: c.fault("arm_after_action")),
        "fault-clear": ("Fault", "Clear fault", "Clear an armed or active fault", lambda c: c.fault("clear"))})
    return actions


ACTIONS = _actions()


class LabClient(demo.Client):
    """demo.py's operator client, acting on the coordinator in-process instead of over HTTP."""

    def __init__(self, lab):
        self.lab = lab

    def read(self, path):
        parts = urllib.parse.urlsplit(path)
        return self.lab.get(parts.path, urllib.parse.parse_qs(parts.query, keep_blank_values=True))

    def mutate(self, path, body):
        return self.lab.post(path, body, control=True)


class Console:
    def __init__(self, lab, public_port):
        self.lab, self.client = lab, LabClient(lab)
        self.hosts = {f"127.0.0.1:{public_port}", f"localhost:{public_port}"}
        self.origins = {"http://" + host for host in self.hosts}
        self.token = secrets.token_urlsafe(32)
        path = token_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.token, encoding="utf-8")
        path.chmod(0o600)
        self.journal = deque(maxlen=JOURNAL)
        self.template = PAGE.read_text(encoding="utf-8")
        menu = [{"key": key, "group": group, "label": label, "what": what}
                for key, (group, label, what, _call) in ACTIONS.items()]
        # Data, not script: JSON in a non-executable block, with "<" escaped so it can't end the block.
        self.menu = json.dumps(menu).replace("<", "\\u003c")

    def page(self, nonce):
        return self.template.replace("{{nonce}}", nonce).replace("{{actions}}", self.menu)

    def authorized(self, supplied):
        return hmac.compare_digest(supplied.encode("latin-1", "replace"), self.token.encode())

    def act(self, key):
        """Run one action as one uninterrupted series of requests, and journal the events it made."""
        group, label, what, call = ACTIONS[key]
        lab = self.lab
        with lab.mutations:
            with lab.lock:
                run, start = lab.run_id, lab.sequence
            try:
                result, outcome = call(self.client), "done"
            except Rejected as exc:
                result, outcome = {"error": exc.message, "code": exc.code}, "refused"
            except Exception as exc:  # the console must outlive any failed action
                result, outcome = {"error": type(exc).__name__}, "failed"
            with lab.lock:
                after_run, last = lab.run_id, lab.sequence
        after = start if after_run == run else 0  # a new run numbers its events from 1
        entry = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "action": key,
                 "group": group, "label": label, "what": what, "outcome": outcome, "run_id": after_run,
                 "events": {"after": after, "last": last} if last > after else None}
        self.journal.append(entry)
        return {"entry": entry, "result": result}

    def status(self):
        lab = self.lab

        def read(path):
            try:
                return lab.get(path, {})
            except Rejected as exc:
                return {"error": exc.message}
            except Exception as exc:  # a status page that fails to render helps nobody
                return {"error": type(exc).__name__}

        with lab.lock:
            run, fault = lab.run_id, {"armed": lab.armed, "active": lab.fault}
            events = list(lab.events)[-FEED:]
        journal = list(self.journal)
        return {"run_id": run, "health": read("/health"), "controls": read("/controls"),
                "more_controls": read("/more-controls"), "components": read("/components"), "fault": fault, "journal": journal[::-1],
                "feed": [self.labelled(event, journal) for event in reversed(events)]}

    @staticmethod
    def labelled(event, journal):
        """An event as the feed shows it, with the console action that produced it, if any."""
        sequence = int(event["event_id"][4:])
        label = next((f"{entry['group']}: {entry['label']}" for entry in reversed(journal)
                      if entry["events"] and entry["run_id"] == event["run_id"]
                      and entry["events"]["after"] < sequence <= entry["events"]["last"]), "")
        return {"event_id": event["event_id"], "time": event["timestamp"], "source": event["source_asset"],
                "type": event["event_type"], "outcome": event["outcome"],
                "detail": ", ".join(f"{key}={value}" for key, value in event["detail"].items()), "label": label}


def handler(console):
    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # seconds a connection may stay idle
        server_version, sys_version = "lab-console", ""

        def log_message(self, *_args):
            pass  # Never log requests, headers or the token.

        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        def route(self, method):
            try:
                require(self.headers.get("Host", "") in console.hosts, "Unknown host", 403)
                path = urllib.parse.urlsplit(self.path).path
                if path == "/favicon.ico":  # no icon: answer the browser's request with nothing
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
                require(0 < size <= 1024, "Body must be 1-1024 bytes")
                body = json.loads(self.rfile.read(size))
                require(type(body) is dict and set(body) == {"action"} and body["action"] in ACTIONS,
                        "Unknown action")
                self.json(200, console.act(body["action"]))
            except Rejected as exc:
                self.json(exc.status, {"error": exc.message})
            except (ValueError, TypeError):
                self.json(400, {"error": "Malformed request"})

        def json(self, status, result):
            self.reply(status, json.dumps(result).encode(), "application/json",
                       "default-src 'none'; frame-ancestors 'none'")

        def reply(self, status, data, content_type, policy):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Security-Policy", policy)
            for name, value in HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

    return Handler
