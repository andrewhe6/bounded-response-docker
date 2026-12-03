"""HTTP listeners for a `ContractSystem` (O13a): reads and controls, standard library only.

`serve(system, host, port)` starts one threaded listener that answers every route through
`system.handle`. A system may run two (one for reads, one for controls, so the control port can
stay on an internal network) or one for both: the identities, not the ports, decide who may do
what. Each listener checks the `Host` header against the names it was started with, so a page in
a browser on the same computer can't reach it through a rebound DNS name, and it sends no CORS
header. In a container, bind `0.0.0.0` and let Compose publish the port on `127.0.0.1` only.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Iterable

from contract_kit.system import MAX_BODY, ContractSystem

HEADERS = {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store",
           "X-Content-Type-Options": "nosniff"}


class _Handler(BaseHTTPRequestHandler):
    server_version = "contract-kit"
    sys_version = ""
    system: ContractSystem
    hosts: frozenset[str]

    def log_message(self, *args) -> None:  # requests aren't logged: a line could carry a token
        return

    def _answer(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        for name, value in HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _serve(self, method: str) -> None:
        if self.headers.get("Host", "") not in self.hosts:
            self._answer(403, {"error": "forbidden", "message": "Unexpected Host."})
            return
        body = b""
        if method == "POST":
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                # Read a body that is only somewhat too long before refusing it: a socket closed with
                # unread data is reset, and the client could lose the answer.
                if 0 < length <= 16 * MAX_BODY:
                    self.rfile.read(length)
                self.close_connection = True
                self._answer(400, {"error": "invalid_request", "message": "The body is 1-4096 bytes of JSON."})
                return
            body = self.rfile.read(length)
        status, payload = self.system.handle(method, self.path, dict(self.headers.items()), body)
        self._answer(status, payload)

    def do_GET(self) -> None:  # noqa: N802 - http.server's naming
        self._serve("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._serve("POST")

    def _refuse(self) -> None:
        self._answer(404, {"error": "not_found", "message": "No such route."})

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _refuse  # noqa: N815


def serve(system: ContractSystem, host: str, port: int, *, names: Iterable[str] = ()) -> ThreadingHTTPServer:
    """Start a listener on (host, port) in a daemon thread; `names` are extra Host names it accepts
    (a Compose service name, say), besides 127.0.0.1 and localhost on the bound port."""
    handler: type[_Handler] = type("Handler", (_Handler,), {})
    server = ThreadingHTTPServer((host, port), handler)
    bound = server.server_address[1]
    handler.system = system
    handler.hosts = frozenset({f"127.0.0.1:{bound}", f"localhost:{bound}",
                               *(f"{name}:{bound}" for name in names), *names})
    threading.Thread(target=server.serve_forever, name=f"contract-kit-{bound}", daemon=True).start()
    return server
