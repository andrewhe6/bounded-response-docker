"""A synthetic SSH host's authentication log, replayed to standard output: the bounded response agent's
second event source in its plan revision 9 (Q15), observed only.

The host writes sshd lines as syslog would (`Failed password for dana from 198.51.100.7 ...`,
`Accepted publickey for alice ...`) to its own standard output, which Docker's logging driver
carries (the agent's generated adapter reads them through GELF). Ambient lines: now and then a
user signs in, and once in a while mistypes a password. Nothing here offers a control: the agent
can only watch it. Every name and address is synthetic (the documentation range 198.51.100.0/24).

    python bastion.py serve                     the host (Docker runs this)
    python bastion.py attack [--count 8]        ask the running host for a burst of failed sign-ins
    python bastion.py lines --count 3           print sample lines (for a log file)

The CLI asks the running process over loopback, because only that process's output reaches the
container's log. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

VERSION = "1.0.0"
HOST = "bastion"
USERS = ("alice", "bob", "carol", "dana")
CLIENTS = tuple(f"198.51.100.{number}" for number in range(20, 30))
ATTACKER = "198.51.100.7"
PORT = 8000


class Host:
    """The log's lines, written through `write` (standard output in Docker)."""

    def __init__(self, write: Callable[[str], None], clock: Callable[[], datetime] | None = None) -> None:
        self.write, self.clock = write, clock or (lambda: datetime.now(timezone.utc))
        self.pid, self.lock = 1200, threading.Lock()

    def _line(self, text: str) -> None:
        with self.lock:
            self.pid += 1
            stamp = self.clock().strftime("%b %d %H:%M:%S")
            self.write(f"{stamp} {HOST} sshd[{self.pid}]: {text}")

    def failed(self, user: str, client: str, *, invalid: bool = False) -> None:
        port = 40000 + self.pid % 20000
        self._line(f"Failed password for {'invalid user ' if invalid else ''}{user} from {client} port {port} ssh2")

    def accepted(self, user: str, client: str, method: str = "publickey") -> None:
        self._line(f"Accepted {method} for {user} from {client} port {40000 + self.pid % 20000} ssh2")

    def routine(self, rng: random.Random) -> None:
        user, client = rng.choice(USERS), rng.choice(CLIENTS)
        if rng.random() < 0.1:
            self.failed(user, client)  # a mistyped password, now and then
        self.accepted(user, client, rng.choice(("publickey", "password")))

    def attack(self, client: str = ATTACKER, user: str = "dana", count: int = 8, every: float = 0.5) -> int:
        for index in range(count):
            self.failed(user if index % 3 else "admin", client, invalid=not index % 3)
            time.sleep(every)
        return count


def handler(host: Host) -> type[BaseHTTPRequestHandler]:
    class Requests(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # only the auth log goes to standard output
            return

        def _answer(self, status: int, payload: dict) -> None:
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            self._answer(200, {"ready": True, "version": VERSION}) if self.path == "/health" else self._answer(404, {})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/attack" or self.client_address[0] not in ("127.0.0.1", "::1"):
                self._answer(404, {})
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}") if length <= 512 else {}
                client, user = str(data.get("client") or ATTACKER)[:45], str(data.get("user") or "dana")[:40]
                count = max(1, min(int(data.get("count") or 8), 200))
            except (ValueError, TypeError):
                self._answer(400, {})
                return
            threading.Thread(target=host.attack, args=(client, user, count), daemon=True).start()
            self._answer(202, {"started": count})
    return Requests


def serve(host: Host, *, port: int = PORT, bind: str = "0.0.0.0", traffic: bool = True,
          interval: float = 6.0) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((bind, port), handler(host))
    threading.Thread(target=server.serve_forever, name="bastion-http", daemon=True).start()

    def ambient() -> None:
        rng = random.Random()
        while traffic:
            time.sleep(interval)
            host.routine(rng)
    threading.Thread(target=ambient, name="bastion-ambient", daemon=True).start()
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A synthetic SSH host's authentication log.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    attack = sub.add_parser("attack", help="ask the running host for a burst of failed sign-ins")
    attack.add_argument("--client", default=ATTACKER)
    attack.add_argument("--user", default="dana")
    attack.add_argument("--count", type=int, default=8)
    lines = sub.add_parser("lines", help="print sample lines")
    lines.add_argument("--count", type=int, default=3)
    args = parser.parse_args(argv)
    if args.command == "serve":
        host = Host(lambda text: print(text, flush=True))
        serve(host, traffic=os.environ.get("BASTION_TRAFFIC", "on") != "off",
              interval=max(1.0, min(60.0, float(os.environ.get("BASTION_TRAFFIC_INTERVAL", "6")))))
        while True:
            time.sleep(3600)
    if args.command == "attack":
        body = json.dumps({"client": args.client, "user": args.user, "count": args.count}).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{PORT}/attack", data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            print(f"the host writes {json.loads(response.read())['started']} failed sign-ins from {args.client}")
        return 0
    host = Host(lambda text: print(text))
    for _ in range(max(1, min(args.count, 100))):
        host.failed("dana", ATTACKER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
