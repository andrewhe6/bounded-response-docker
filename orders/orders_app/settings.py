"""Process settings, read once at startup from the environment and secret files.

A missing or invalid setting stops the process with a clear message. No
message ever contains a secret's value.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

# The services this image can run. P3.1 adds the worker, gateway and partner.
ROLES = ("api",)

# Secret files hold one short token; anything larger is a mistake.
MAX_SECRET_BYTES = 4096


class SettingsError(ValueError):
    """A setting is missing or invalid, so the process refuses to start."""


@dataclass(frozen=True)
class DatabaseSettings:
    host: str
    port: int
    dbname: str
    user: str
    password: str = field(repr=False)

    def connect_kwargs(self) -> dict[str, object]:
        return {
            "host": self.host,
            "port": self.port,
            "dbname": self.dbname,
            "user": self.user,
            "password": self.password,
            "connect_timeout": 3,
            "application_name": "orders-api",
        }


def read_role(env: Mapping[str, str]) -> str:
    role = env.get("ROLE", "")
    if role not in ROLES:
        raise SettingsError(f"ROLE must be one of: {', '.join(ROLES)}")
    return role


def read_secret_file(path: str) -> str:
    """Return a secret file's single value, without its trailing line break."""
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise SettingsError(f"cannot read secret file {path} ({exc.strerror})") from None
    if len(raw) > MAX_SECRET_BYTES:
        raise SettingsError(f"secret file {path} is larger than {MAX_SECRET_BYTES} bytes")
    try:
        value = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        raise SettingsError(f"secret file {path} is not ASCII") from None
    if not value:
        raise SettingsError(f"secret file {path} is empty")
    if any(ch.isspace() for ch in value):
        raise SettingsError(f"secret file {path} must hold one value on one line")
    return value


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise SettingsError(f"{name} is not set")
    return value


def database_settings(env: Mapping[str, str]) -> DatabaseSettings:
    port_text = env.get("DATABASE_PORT", "5432").strip()
    if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
        raise SettingsError("DATABASE_PORT must be a port number")
    return DatabaseSettings(
        host=_required(env, "DATABASE_HOST"),
        port=int(port_text),
        dbname=_required(env, "DATABASE_NAME"),
        user=_required(env, "DATABASE_USER"),
        password=read_secret_file(_required(env, "DATABASE_PASSWORD_FILE")),
    )
