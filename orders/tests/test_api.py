from __future__ import annotations

import asyncio
import json
import unittest

from orders_app.api import create_app, database_reachable
from orders_app.settings import DatabaseSettings

SETTINGS = DatabaseSettings(
    host="127.0.0.1", port=1, dbname="orders", user="orders", password="synthetic"
)


def get(app, path: str, method: str = "GET") -> tuple[int, bytes]:
    """Send one request straight to the ASGI app, with no network and no extra library."""
    messages: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 8000),
    }
    asyncio.run(app(scope, receive, send))
    start = next(m for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return start["status"], body


def fixed_check(result: bool):
    async def check(settings: DatabaseSettings) -> bool:
        return result

    return check


class HealthzTests(unittest.TestCase):
    def test_ok_when_the_database_answers(self) -> None:
        status, body = get(create_app(SETTINGS, fixed_check(True)), "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "ok", "database": "ok"})

    def test_unavailable_when_the_database_does_not(self) -> None:
        status, body = get(create_app(SETTINGS, fixed_check(False)), "/healthz")
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body), {"status": "unavailable", "database": "down"})

    def test_no_other_route_or_method(self) -> None:
        app = create_app(SETTINGS, fixed_check(True))
        self.assertEqual(get(app, "/")[0], 404)
        self.assertEqual(get(app, "/v1/ready")[0], 404)
        self.assertEqual(get(app, "/healthz", method="POST")[0], 405)


class DatabaseCheckTests(unittest.TestCase):
    def test_unreachable_database_counts_as_down(self) -> None:
        # Port 1 on loopback refuses at once, even with networking disabled.
        self.assertIs(asyncio.run(database_reachable(SETTINGS)), False)


if __name__ == "__main__":
    unittest.main()
