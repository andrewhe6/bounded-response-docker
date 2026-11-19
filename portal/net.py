"""The small HTTP pieces the portal's services share (portal 1.0.0): one JSON request to a peer, and
a JSON listener that answers only the Host names it expects.

Standard library only. Nothing here logs a request, a header or a token. `request` is looked up on
this module at every call, so verify.py's in-process mode can put an in-memory transport in its place.
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never a proxy
MAX_BODY = 4096
MAX_ANSWER = 256 * 1024
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class Unavailable(Exception):
    """A peer didn't answer, or answered with an error or something that isn't JSON."""


def request(url, body=None, token=None, timeout=5.0):
    """One JSON request: GET without a body, POST with one. The answer, or Unavailable."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = None if body is None else json.dumps(body).encode()
    try:
        with OPENER.open(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as response:
            return json.loads(response.read(MAX_ANSWER + 1))
    except (OSError, ValueError) as error:  # URLError and HTTPError are OSErrors
        raise Unavailable(type(error).__name__) from None


def listen(app, host, port, hosts=()):
    """Serve `app.handle(method, target, headers, body) -> (status, answer)` on (host, port) in a
    daemon thread. It answers only `127.0.0.1` and `localhost` at the bound port and the extra Host
    names given, and refuses a body over 4096 bytes. Returns the server."""
    allowed = set()

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version = "portal", ""
        timeout = 10  # seconds a connection may stay idle

        def log_message(self, *_args):
            pass  # never log a request line or a header

        def do_GET(self):  # noqa: N802 - http.server's naming
            self.serve("GET")

        def do_POST(self):  # noqa: N802
            self.serve("POST")

        def serve(self, method):
            if self.headers.get("Host", "") not in allowed:
                return self.reply(403, {"error": "forbidden"})
            body = b""
            if method == "POST":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = -1
                if not 0 <= length <= MAX_BODY:
                    return self.reply(400, {"error": "invalid_request"})
                body = self.rfile.read(length)
            headers = {name.lower(): value for name, value in self.headers.items()}
            try:
                status, answer = app.handle(method, self.path, headers, body)
            except Exception:  # noqa: BLE001 - never leak exception text
                status, answer = 503, {"error": "unavailable"}
            self.reply(status, answer)

        def reply(self, status, answer):
            data = json.dumps(answer, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            for name, value in HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer((host, port), Handler)
    bound = server.server_address[1]
    allowed.update({f"127.0.0.1:{bound}", f"localhost:{bound}", *hosts})
    threading.Thread(target=server.serve_forever, name=f"listener-{bound}", daemon=True).start()
    return server
