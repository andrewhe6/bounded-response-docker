"""Entry point: ``python -m orders_app`` runs the service that ``ROLE`` names."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

from orders_app.settings import SettingsError, database_settings, read_role

# The port each service listens on inside its container. Nothing is published
# on the host in P1.4.
CONTAINER_PORT = 8000


def main(env: Mapping[str, str] = os.environ) -> int:
    try:
        role = read_role(env)
        settings = database_settings(env)
    except SettingsError as exc:
        print(f"orders_app: {exc}", file=sys.stderr)
        return 2

    if role == "api":
        import uvicorn

        from orders_app.api import create_app

        uvicorn.run(
            create_app(settings),
            host="0.0.0.0",  # Reached by Docker's health check and, later, by peers.
            port=CONTAINER_PORT,
            access_log=False,  # Health checks every few seconds would drown the log.
            server_header=False,
            proxy_headers=False,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
