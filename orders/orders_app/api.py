"""The ``api`` role. In P1.4 it serves only the container health check.

``GET /healthz`` is for Docker's health check inside the stack. It isn't part of
the management contract in ``contract/``, it carries no data beyond up or down,
and no host port publishes it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import psycopg
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from orders_app.settings import DatabaseSettings

DatabaseCheck = Callable[[DatabaseSettings], Awaitable[bool]]

# Upper bound on one health check's database round trip, connection included.
CHECK_TIMEOUT_SECONDS = 4

# What a failed check can raise. Each one counts as "down".
CHECK_FAILURES = (psycopg.Error, OSError, TimeoutError)


async def database_reachable(settings: DatabaseSettings) -> bool:
    """Connect, run ``SELECT 1`` and disconnect."""
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            conn = await psycopg.AsyncConnection.connect(**settings.connect_kwargs())
            async with conn:
                await conn.execute("SELECT 1")
    except CHECK_FAILURES:
        return False
    return True


def create_app(settings: DatabaseSettings, check: DatabaseCheck = database_reachable) -> Starlette:
    async def healthz(request: Request) -> JSONResponse:
        if await check(settings):
            return JSONResponse({"status": "ok", "database": "ok"})
        return JSONResponse({"status": "unavailable", "database": "down"}, status_code=503)

    return Starlette(routes=[Route("/healthz", healthz, methods=["GET"])])
