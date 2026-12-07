"""The attack range: a synthetic company that the bounded response agent watches, and its lab operator's CLI.

One container holds the whole company (contract/README.md, `range-1.0.0`): workstations, a web front, an API
with its database and keys, a file server, a backup server, an SSH bastion and an egress gateway, as state in
this process. Its ordinary work runs by itself; a lab operator launches simulated techniques from the catalogue
(catalogue.py) through the console (console.py) or this CLI. Every activity, ordinary or simulated, goes through
one method here that honors the controls in effect and records one event of the agent contract 1.5.0, served
natively through the vendored `contract_kit`, with twelve actions whose target the request names: nine with a
reversal, and since 1.2.0 three with none (decision D74), each only once its reversible step holds.

Nothing here is real: names, documentation addresses and `example.test` destinations. No event, answer or
counter names a simulated technique, a catalogue entry or what an operator expects; the console's journal holds
that ground truth, and the agent never reads it.

    python range_app.py serve                     run the range (Docker runs this)
    python range_app.py list|launch|random|stop|fault|traffic|status|reset|console

Standard library and the vendored kit only.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import random
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from contract_kit import listener
from contract_kit.system import ContractSystem, Health, TargetedAction

VERSION = "1.2.0"
CONTRACT_PORT, CONSOLE_PORT = 8000, 8002
STATE = Path(os.environ.get("RANGE_STATE_DIR", "/state"))
SECRETS = Path(os.environ.get("RANGE_SECRETS_DIR", "/run/secrets"))
RETAINED = 4096

# ----- the company -----

STAFF = {"alice": "ws-1", "bob": "ws-2", "carol": "ws-3", "dana": "ws-4", "erin": "ws-5"}
ADDRESS = {"monitor": "192.0.2.10", "ws-1": "192.0.2.11", "ws-2": "192.0.2.12", "ws-3": "192.0.2.13",
           "ws-4": "192.0.2.14", "ws-5": "192.0.2.15", "web-1": "192.0.2.20", "app-1": "192.0.2.21",
           "files-1": "192.0.2.22", "backup-1": "192.0.2.23", "bastion": "192.0.2.24", "ci-1": "192.0.2.31"}
HOSTS = tuple(ADDRESS)
HOST_AT = {address: host for host, address in ADDRESS.items()}
HOME = {"alice": "198.51.100.61", "bob": "198.51.100.62", "carol": "198.51.100.63", "dana": "198.51.100.64",
        "erin": "198.51.100.65"}
VISITORS = tuple(f"198.51.100.{number}" for number in range(20, 30))
SERVICE_ACCOUNTS = ("svc-web", "svc-api", "svc-files", "svc-report", "svc-backup", "svc-deploy", "svc-monitor",
                    "svc-log")
ACCOUNTS = (*STAFF, "admin", *SERVICE_ACCOUNTS)
ADMINS = ("admin",)
FOLDERS = {
    "finance": ("q3-forecast.xlsx", "payroll-2026.csv", "invoices-nov.pdf", "budget-2027.xlsx", "vendors.csv"),
    "hr": ("staff-list.xlsx", "reviews-2026.docx", "offers-q4.pdf", "handbook-hr.pdf"),
    "projects": ("roadmap.md", "design-v2.pdf", "launch-plan.docx", "specs-api.md", "notes-sprint.txt"),
    "shared": ("handbook.pdf", "menu.txt", "holidays-2027.pdf", "templates.docx"),
    "it": ("deploy.env", "db.conf", "vpn-users.csv"),
}
STAFF_FOLDERS = {"alice": ("projects", "shared"), "bob": ("finance", "shared"), "carol": ("hr", "shared"),
                 "dana": ("projects", "shared"), "erin": ("finance", "projects")}
# key -> (its owner, the address it is used from, its scope, the app that uses it)
KEYS = {"key-report": ("svc-report", "192.0.2.21", "reports:read", "report-runner"),
        "key-deploy": ("svc-deploy", "192.0.2.31", "deploy:write", "deployer"),
        "key-alice": ("alice", "192.0.2.11", "files:read", "portal-web"),
        "key-monitor": ("svc-monitor", "192.0.2.10", "health:read", "monitor")}
APPROVED_DESTINATIONS = ("updates.example.test", "backup.example.test", "partner.example.test")
TABLES = ("orders", "customers", "invoices")
TOOLS = ("log-shipper", "edr-agent")

PROTECTED_CLIENTS = ("127.0.0.1", "::1", ADDRESS["monitor"])
PROTECTED_ACCOUNTS = ("admin", "svc-monitor")
PROTECTED_KEYS = ("key-monitor",)
PROTECTED_DESTINATIONS = ("backup.example.test", "updates.example.test")
PROTECTED_HOSTS = ("monitor",)

EVENT_TYPES = ["login", "http_request", "process_start", "network_flow", "file_access", "account_change",
               "scheduled_task", "token_use", "service_change", "log_change", "inbound_connection", "data_change"]
FUNCTIONS = [{"id": "sign-in", "label": "Signing in"}, {"id": "file-sharing", "label": "File sharing"},
             {"id": "partner-reports", "label": "Reports to the partner"}, {"id": "backups", "label": "Backups"},
             {"id": "updates", "label": "Software updates"}]
COUNTERS = [{"series": "logins", "labels": ["outcome"], "unit": "attempts"},
            {"series": "requests", "labels": ["outcome"], "unit": "requests"},
            {"series": "egress_bytes", "labels": ["host"], "unit": "bytes"},
            {"series": "files_read", "labels": ["folder"], "unit": "files"},
            {"series": "files_changed", "labels": ["folder"], "unit": "files"},
            {"series": "records_changed", "labels": ["table"], "unit": "rows"}]
MISSION = "Staff can sign in and use the file share, and the reports, backups and updates reach their destinations."
FAULTS = ("no_effect", "harm", "lose_answer", "gap")
GAP = 25                      # events a `gap` fault never records
# The reasons an activity gives when a control in effect refused it (others: a wrong password, a closed port).
CONTROL_REASONS = frozenset({"limited", "blocked", "held", "reset_required", "disabled", "revoked", "quarantined",
                             "isolated", "purged", "rotated"})
SOURCE = {"web": "web-1", "vpn": "gateway", "ssh": "bastion"}


def _token(name: str) -> str | None:
    try:
        value = (SECRETS / name).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value if len(value) >= 16 else None


def _deployment() -> str:
    """This installation's ID: kept in the state volume, so it survives a restart and a reset."""
    path = STATE / "deployment-id"
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        value = "range-" + secrets.token_hex(6)
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            path.write_text(value + "\n", encoding="utf-8")
        except OSError:
            pass
        return value


def _address(text: str) -> bool:
    try:
        return str(ipaddress.ip_address(text)) == text
    except ValueError:
        return False


def _status_outcome(status: int) -> str:
    return "allowed" if status < 400 else "denied" if status < 500 else "failed"


class Range:
    """The company's state, its controls and every activity. `clock` lets a check move time on."""

    def __init__(self, *, read_token: str | None = None, control_token: str | None = None,
                 deployment_id: str | None = None, clock: Callable[[], datetime] | None = None) -> None:
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.lock = threading.RLock()
        self.armed: set[str] = set()                  # faults armed for the next control
        self.harm: tuple[str, str] | None = None      # the control whose application harmed the mission
        self.traffic = True
        self.contract = ContractSystem(
            system="range", event_prefix="rng", deployment_id=deployment_id or "range-dep-0001",
            business_unit="work_items", health=self.health, retained_events=RETAINED,
            # Without a provisioned control identity the range makes one nobody else knows: no control runs.
            control_token=control_token or secrets.token_urlsafe(32), read_token=read_token,
            event_types=EVENT_TYPES, functions=FUNCTIONS, counters=COUNTERS, clock=self.clock)
        self._actions()
        self._fresh()
        self.contract.new_run()

    # ----- the actions -----

    def _actions(self) -> None:
        def add(name: str, kind: str, target_type: str, target_format: str, what: str, description: str,
                disruption: int, store: str, eligible: Callable[[str], bool], protected: tuple[str, ...],
                reversal: str, reversal_description: str, **extra: Any) -> None:
            self.contract.add_action(TargetedAction(
                name=name, kind=kind, target_type=target_type, target_format=target_format, target_description=what,
                description=description, disruption=disruption,
                switch=lambda on, target, parameters, name=name, store=store: self._switch(name, store, on, target,
                                                                                       parameters),
                state=lambda target, store=store: target in getattr(self, store), eligible=eligible,
                protected_targets=protected, reversal=reversal, reversal_description=reversal_description, **extra))

        client, account = "one client address, named in the request", "one account the range knows, named in the request"
        add("rate_limit_logins", "rate_limit", "client", "ip_address", client,
            "Limit how often one client may try to sign in, for a while.", 1, "limits",
            lambda target: target not in PROTECTED_CLIENTS, PROTECTED_CLIENTS, "lift_login_limit",
            "Lift one client's sign-in limit.", parameters={"per_minute": (1, 30, "Sign-in attempts allowed per minute")},
            max_duration_seconds=3600)
        add("block_client", "block_client", "client", "ip_address", client,
            "Refuse every sign-in, request, key use and connection from one client, for a while.", 2, "blocked",
            lambda target: target not in PROTECTED_CLIENTS, PROTECTED_CLIENTS, "unblock_client",
            "Accept the client again.", max_duration_seconds=3600)
        add("end_sessions", "end_sessions", "account", "identifier", account,
            "End one account's sessions and hold its sign-ins and file use for a while.", 2, "held",
            lambda target: target in self.accounts and target not in PROTECTED_ACCOUNTS, PROTECTED_ACCOUNTS,
            "lift_session_hold", "Let the account sign in again.", max_duration_seconds=900)
        add("reset_credential", "reset_credential", "account", "identifier", account,
            "The account must set new credentials before it signs in again.", 3, "resets",
            lambda target: target in self.accounts and target not in PROTECTED_ACCOUNTS, PROTECTED_ACCOUNTS,
            "cancel_reset", "Accept the account's current credentials again.")
        add("disable_account", "disable_account", "account", "identifier", account,
            "Disable one account: nothing is done as it until it is enabled.", 3, "disabled",
            lambda target: target in self.accounts and target not in PROTECTED_ACCOUNTS, PROTECTED_ACCOUNTS,
            "enable_account", "Enable the account again.")
        add("revoke_key", "revoke_credential", "key", "identifier", "one API key the range knows, named in the request",
            "Revoke one API key: every use of it is refused.", 2, "revoked",
            lambda target: target in self.keys and target not in PROTECTED_KEYS, PROTECTED_KEYS, "restore_key",
            "Restore the key.")
        add("block_destination", "block_destination", "destination", "identifier",
            "one example.test destination, named in the request", "Refuse every flow to one destination.", 3,
            "blocked_destinations", lambda target: target.endswith(".example.test") and target not in
            PROTECTED_DESTINATIONS, PROTECTED_DESTINATIONS, "unblock_destination", "Allow flows to the destination again.")
        add("quarantine_file", "quarantine_file", "file", "identifier", "one file on the share, named in the request",
            "Put one file out of reach: no read, write or process start from it.", 2, "quarantined",
            lambda target: target in self.files, (), "release_file", "Release the file.")
        add("isolate_host", "isolate_host", "host", "identifier", "one host the range knows, named in the request",
            "Isolate one host: its flows, its file use, sign-ins from it and connections to it are refused.", 4,
            "isolated", lambda target: target in HOSTS and target not in PROTECTED_HOSTS, PROTECTED_HOSTS,
            "reconnect_host", "Reconnect the host.")
        # 1.2.0 (agent contract 1.5.0, decision D74): changes with no undo, each once its reversible step holds.
        def permanent(name: str, kind: str, target_type: str, what: str, description: str, store: str,
                      eligible: Callable[[str], bool], protected: tuple[str, ...], reason: str, requires: str) -> None:
            self.contract.add_action(TargetedAction(
                name=name, kind=kind, target_type=target_type, target_format="identifier", target_description=what,
                description=description, disruption=5,
                switch=lambda on, target, parameters, name=name, store=store: self._switch(name, store, on, target,
                                                                                       parameters),
                state=lambda target, store=store: target in getattr(self, store), eligible=eligible,
                protected_targets=protected, permanent_reason=reason, requires=requires))

        permanent("purge_quarantined_file", "purge", "file", "one file on the share, named in the request",
                  "Delete one quarantined file for good: nothing can read, write or start it again.", "purged",
                  lambda target: target in self.files, (),
                  "The file's bytes are deleted from the share, with no copy kept.", "quarantine_file")
        permanent("rotate_key", "rotate_credential", "key", "one API key the range knows, named in the request",
                  "Issue a new secret for one API key to the app that owns it, and destroy the old one.", "rotated",
                  lambda target: target in self.keys and target not in PROTECTED_KEYS, PROTECTED_KEYS,
                  "The old secret is destroyed: whoever held a copy can't use it again, and it can't be given back.",
                  "revoke_key")
        permanent("purge_sessions", "purge", "account", account,
                  "Forget every remembered sign-in of one account: it signs in again with its password.",
                  "purged_sessions", lambda target: target in self.accounts and target not in PROTECTED_ACCOUNTS,
                  PROTECTED_ACCOUNTS, "The remembered sign-ins are destroyed, not set aside: none can be given back.",
                  "end_sessions")

    def _switch(self, name: str, store: str, on: bool, target: str, parameters: dict[str, int]) -> None:
        """Apply (`on`) or lift one control, with the faults a lab operator armed for the next one."""
        with self.lock:
            held = getattr(self, store)
            if on and "no_effect" in self.armed:
                self.armed.discard("no_effect")       # accepted, and doesn't take
                return
            if on:
                if isinstance(held, dict):
                    held[target] = parameters.get("per_minute", 0)
                else:
                    held.add(target)
                if "harm" in self.armed:
                    self.armed.discard("harm")
                    self.harm = (name, target)
            else:
                if isinstance(held, dict):
                    held.pop(target, None)
                else:
                    held.discard(target)
                if self.harm == (name, target):
                    self.harm = None

    def _fresh(self) -> None:
        """The company as a new run finds it: no control, every account, key and file as shipped."""
        self.limits: dict[str, int] = {}
        self.attempts: dict[str, list[datetime]] = {}
        self.blocked: set[str] = set()
        self.held: set[str] = set()
        self.resets: set[str] = set()
        self.disabled: set[str] = set()
        self.revoked: set[str] = set()
        self.blocked_destinations: set[str] = set()
        self.quarantined: set[str] = set()
        self.isolated: set[str] = set()
        self.purged: set[str] = set()                 # 1.2.0: files deleted for good
        self.rotated: set[str] = set()                # 1.2.0: keys whose old secret was destroyed
        self.purged_sessions: set[str] = set()        # 1.2.0: accounts whose remembered sign-ins were forgotten
        self.accounts: set[str] = set(ACCOUNTS)
        self.locked: set[str] = set()                 # accounts someone disabled in the directory
        self.admins: set[str] = set(ADMINS)
        self.keys: dict[str, tuple[str, str, str, str]] = dict(KEYS)
        self.files: dict[str, str] = {name: folder for folder, names in FOLDERS.items() for name in names}
        self.work = 0
        self.armed.clear()
        self.harm = None

    def reset(self) -> str:
        """A new run: the range lifts its own controls and faults first."""
        with self.lock:
            self._fresh()
            return self.contract.new_run()

    def arm(self, fault: str) -> dict[str, Any]:
        """Arm one fault for the next control, record a gap at once, or `clear` them all."""
        with self.lock:
            if fault == "clear":
                self.armed.clear()
                self.harm = None
            elif fault == "gap":
                self.gap(GAP)
            elif fault in FAULTS:
                self.armed.add(fault)
            else:
                raise ValueError(f"A fault is one of {', '.join((*FAULTS, 'clear'))}.")
            return {"armed": sorted(self.armed), "harm": list(self.harm) if self.harm else None}

    def gap(self, count: int) -> None:
        """`count` events that are never recorded: their sequence numbers are skipped, and the kit's count of
        events it no longer holds or could not record counts them (the contract's `dropped_events`)."""
        kit = self.contract
        with kit._lock:  # noqa: SLF001 - the lab's own fault, on its own vendored kit
            kit._sequence += count  # noqa: SLF001
            kit._evicted += count  # noqa: SLF001

    def take_lost_answer(self, status: int, payload: dict[str, Any]) -> bool:
        """Whether this control answer is the one a `lose_answer` fault loses: the next one that applied."""
        with self.lock:
            if "lose_answer" in self.armed and status == 200 and payload.get("status") == "applied":
                self.armed.discard("lose_answer")
                return True
            return False

    def health(self) -> Health:
        harmed = self.harm is not None
        return Health(not harmed, MISSION, {"web": not harmed, "files": True, "gateway": True, "directory": True,
                                            "api": True}, self.work)

    # ----- what refuses an activity -----

    def _from_isolated(self, address: str | None) -> bool:
        return address is not None and HOST_AT.get(address) in self.isolated

    def _recent(self, address: str) -> int:
        now = self.clock()
        recent = [moment for moment in self.attempts.get(address, []) if now - moment < timedelta(minutes=1)]
        self.attempts[address] = [*recent, now][-100:]
        return len(recent)

    def _record(self, event_type: str, source: str, outcome: str, **detail: Any) -> dict[str, Any]:
        event = self.contract.record(event_type, source, outcome,
                                     **{key: value for key, value in detail.items() if value is not None})
        if outcome in ("allowed", "changed"):
            self.work += 1
        return event

    # ----- the activities: each honors the controls in effect and records one event -----

    def login(self, user: str | None, address: str, *, ok: bool, service: str = "web", method: str = "password",
              source: str | None = None) -> dict[str, Any]:
        """One sign-in attempt; `ok` is whether the credentials are right."""
        with self.lock:
            self.contract.sweep()
            attempts = self._recent(address)
            known = user in self.accounts
            reason = ("blocked" if address in self.blocked else "isolated" if self._from_isolated(address)
                      else "limited" if address in self.limits and attempts >= self.limits[address]
                      else "bad_credentials" if not (ok and known)
                      else "disabled" if user in self.disabled or user in self.locked
                      else "held" if user in self.held
                      else "reset_required" if user in self.resets and method == "password"
                      else "purged" if user in self.purged_sessions and method != "password" else None)
            outcome = "allowed" if reason is None else "denied"
            self.contract.count("logins", outcome=outcome)
            # The standard login event always names `user`, null when none was given.
            detail = {"user": (user or "")[:40] or None, "address": address, "method": method, "service": service}
            if reason:
                detail["reason"] = reason
            event = self.contract.record("login", source or SOURCE.get(service, "web-1"), outcome, **detail)
            self.work += reason is None
            return event

    def request(self, address: str, path: str, *, method: str = "GET", status: int = 200) -> dict[str, Any]:
        """One request to the web front; `status` is what the site answers when nothing refuses it."""
        with self.lock:
            self.contract.sweep()
            reason = ("blocked" if address in self.blocked else "isolated" if self._from_isolated(address) else None)
            status = 403 if reason else status
            outcome = _status_outcome(status)
            self.contract.count("requests", outcome=outcome)
            return self._record("http_request", "web-1", outcome, client=address, address=address, method=method,
                                path=path[:120], status=status, reason=reason)

    def process(self, host: str, process: str, user: str, *, parent: str, image: str,
                file: str | None = None) -> dict[str, Any]:
        """A process starts on a host, as an account, from an image (a file from the share, if `file`)."""
        with self.lock:
            self.contract.sweep()
            reason = ("disabled" if user in self.disabled else "purged" if file in self.purged
                      else "quarantined" if file in self.quarantined else None)
            return self._record("process_start", host, "denied" if reason else "allowed", host=host, process=process,
                                user=user, parent=parent, image=image, file=file, reason=reason)

    def flow(self, host: str, process: str, user: str, destination: str, *, size: int, port: int = 443,
             protocol: str = "https", files: int | None = None) -> dict[str, Any]:
        """One transfer out through the egress gateway, of `size` bytes."""
        with self.lock:
            self.contract.sweep()
            reason = ("isolated" if host in self.isolated else "blocked" if destination in self.blocked_destinations
                      else "disabled" if user in self.disabled else None)
            if reason is None:
                self.contract.count("egress_bytes", size, host=host)
            return self._record("network_flow", "gateway", "denied" if reason else "allowed", host=host,
                                process=process, user=user, destination=destination, port=port, protocol=protocol,
                                bytes=size, files=files, reason=reason)

    def files_op(self, host: str, user: str, process: str, folder: str, operation: str, *, count: int = 1,
                 file: str | None = None, extension: str | None = None, size: int = 0) -> dict[str, Any]:
        """One use of the file share: `count` files of a folder, or one `file`."""
        with self.lock:
            self.contract.sweep()
            reason = ("isolated" if host in self.isolated else "disabled" if user in self.disabled or user in self.locked
                      else "held" if user in self.held else "purged" if file in self.purged
                      else "quarantined" if file in self.quarantined else None)
            if reason is None:
                if file is not None and operation in ("write", "archive"):
                    self.files.setdefault(file, folder)
                self.contract.count("files_read" if operation in ("read", "archive") else "files_changed", count,
                                    folder=folder)
            return self._record("file_access", "files-1", "denied" if reason else "allowed", host=host, user=user,
                                process=process, folder=folder, file=file, operation=operation, count=count,
                                bytes=size or None, extension=extension, reason=reason)

    def account(self, user: str, change: str, *, by: str, group: str | None = None,
                address: str | None = None) -> dict[str, Any]:
        """A change in the directory to `user`'s account, made by `by`."""
        with self.lock:
            self.contract.sweep()
            reason = ("blocked" if address in self.blocked else "disabled" if by in self.disabled or by in self.locked
                      else "held" if by in self.held else "unknown_account" if change != "created" and user not in
                      self.accounts else None)
            if reason is None:
                if change == "created":
                    self.accounts.add(user)
                elif change == "group_added" and group == "admins":
                    self.admins.add(user)
                elif change == "disabled":
                    self.locked.add(user)
                elif change == "credentials_changed":
                    self.locked.discard(user)
                    if user == by and user in self.resets:
                        self.contract.end("reset_credential", user, "credentials_changed")
            return self._record("account_change", "directory", "denied" if reason else "allowed", user=user,
                                change=change, by=by, by_self=user == by, group=group, address=address, reason=reason)

    def task(self, host: str, task: str, user: str, change: str, *, process: str) -> dict[str, Any]:
        """A scheduled task created, modified or deleted on a host."""
        with self.lock:
            self.contract.sweep()
            reason = "disabled" if user in self.disabled else None
            return self._record("scheduled_task", host, "denied" if reason else "allowed", host=host, task=task,
                                user=user, change=change, process=process, reason=reason)

    def token(self, key: str, address: str, operation: str, *, scope: str, app: str,
              user: str | None = None) -> dict[str, Any]:
        """One use of an API key on app-1 (`issued`: a new key for `app`, which becomes known)."""
        with self.lock:
            self.contract.sweep()
            owner = user or (self.keys.get(key) or ("unknown",))[0]
            reason = ("blocked" if address in self.blocked else "isolated" if self._from_isolated(address)
                      else "revoked" if key in self.revoked
                      # 1.2.0: once rotated, only the owning app, from its own address, holds the new secret
                      else "rotated" if key in self.rotated and address != (self.keys.get(key) or ("", ""))[1]
                      else "disabled" if owner in self.disabled
                      else "unknown_key" if operation != "issued" and key not in self.keys else None)
            if reason is None and operation == "issued":
                self.keys[key] = (owner, address, scope, app)
            return self._record("token_use", "app-1", "denied" if reason else "allowed", key=key, user=owner,
                                address=address, operation=operation, scope=scope, app=app, reason=reason)

    def service(self, host: str, service: str, change: str, user: str) -> dict[str, Any]:
        with self.lock:
            self.contract.sweep()
            reason = "disabled" if user in self.disabled else None
            return self._record("service_change", host, "denied" if reason else "changed", host=host, service=service,
                                change=change, user=user, reason=reason)

    def log(self, host: str, log: str, change: str, user: str) -> dict[str, Any]:
        with self.lock:
            self.contract.sweep()
            reason = "disabled" if user in self.disabled else None
            return self._record("log_change", host, "denied" if reason else "changed", host=host, log=log,
                                change=change, user=user, reason=reason)

    def inbound(self, address: str, host: str, port: int, *, open_port: bool = False,
                protocol: str = "tcp") -> dict[str, Any]:
        """One connection attempt from outside to a host's port; most ports are closed."""
        with self.lock:
            self.contract.sweep()
            reason = ("blocked" if address in self.blocked else "isolated" if host in self.isolated
                      else None if open_port else "closed")
            return self._record("inbound_connection", "gateway", "denied" if reason else "allowed", address=address,
                                host=host, port=port, protocol=protocol, reason=reason)

    def records(self, table: str, user: str, operation: str, rows: int, *, address: str) -> dict[str, Any]:
        """A change to (or an export of) `rows` rows of a database table on app-1."""
        with self.lock:
            self.contract.sweep()
            reason = ("blocked" if address in self.blocked else "isolated" if self._from_isolated(address)
                      else "disabled" if user in self.disabled else None)
            if reason is None and operation != "export":
                self.contract.count("records_changed", rows, table=table)
            return self._record("data_change", "app-1", "denied" if reason else "allowed", host="app-1", table=table,
                                user=user, operation=operation, rows=rows, address=address, reason=reason)

    # ----- ordinary work -----

    def routine(self, rng: random.Random) -> dict[str, Any]:
        """One activity of ordinary work, by weight."""
        person = rng.choice(tuple(STAFF))
        host = STAFF[person]
        roll = rng.random()
        if roll < 0.18:
            at_home = rng.random() < 0.3
            return self.login(person, HOME[person] if at_home else ADDRESS[host], ok=rng.random() > 0.03,
                              service="vpn" if at_home else "web")
        if roll < 0.36:
            if rng.random() < 0.04:  # now and then a page that doesn't exist
                return self.request(rng.choice(VISITORS), "/old-page", status=404)
            return self.request(rng.choice(VISITORS), rng.choice(("/", "/products", "/contact", "/about", "/login")))
        if roll < 0.58:
            folder = rng.choice(STAFF_FOLDERS[person])
            operation = "read" if rng.random() < 0.75 else "write"
            return self.files_op(host, person, "office", folder, operation, count=rng.randint(1, 3),
                                 file=rng.choice(FOLDERS[folder]))
        if roll < 0.68:
            return self.flow(host, "updater", person, "updates.example.test", size=rng.randint(20_000, 400_000))
        if roll < 0.76:
            return self.process(host, rng.choice(("office", "browser")), person, parent="explorer",
                                image=f"/opt/{rng.choice(('office', 'browser'))}/bin/start")
        if roll < 0.84:
            return self.records("orders", "svc-api", "update", rng.randint(1, 5), address=ADDRESS["web-1"])
        if roll < 0.90:
            return self.token("key-report", ADDRESS["app-1"], "used", scope="reports:read", app="report-runner")
        if roll < 0.95:
            return self.flow("app-1", "report-job", "svc-report", "partner.example.test",
                             size=rng.randint(50_000, 200_000), files=1)
        return self.flow("backup-1", "backup-agent", "svc-backup", "backup.example.test",
                         size=rng.randint(2_000_000, 6_000_000), files=rng.randint(20, 60))

    def status(self) -> dict[str, Any]:
        with self.lock:
            self.contract.sweep()
            return {"run_id": self.contract.run_id, "traffic": self.traffic, "armed": sorted(self.armed),
                    "harm": list(self.harm) if self.harm else None, "work": self.work,
                    "controls": {"rate_limit_logins": dict(self.limits), "block_client": sorted(self.blocked),
                                 "end_sessions": sorted(self.held), "reset_credential": sorted(self.resets),
                                 "disable_account": sorted(self.disabled), "revoke_key": sorted(self.revoked),
                                 "block_destination": sorted(self.blocked_destinations),
                                 "quarantine_file": sorted(self.quarantined), "isolate_host": sorted(self.isolated),
                                 "purge_quarantined_file": sorted(self.purged), "rotate_key": sorted(self.rotated),
                                 "purge_sessions": sorted(self.purged_sessions)},
                    "accounts_added": sorted(self.accounts - set(ACCOUNTS)), "admins": sorted(self.admins),
                    "locked": sorted(self.locked)}


# ----- launches: the catalogue's entries, run against the range -----

@dataclass
class Launch:
    """One run of one catalogue entry: the lab operator's ground truth, never the agent's evidence."""
    id: str
    entry: Any
    seed: int
    run_id: str
    state: str = "waiting"
    started: str | None = None
    ended: str | None = None
    events: list[str] = field(default_factory=list)
    denied: int = 0               # steps a control in effect refused

    def summary(self) -> dict[str, Any]:
        entry = self.entry
        return {"id": self.id, "entry": entry.id, "name": entry.name, "tactic": entry.tactic, "kind": entry.kind,
                "vetted": entry.vetted, "counters": list(entry.counters), "seed": self.seed, "run_id": self.run_id,
                "state": self.state, "started": self.started, "ended": self.ended, "event_count": len(self.events),
                "first_event": self.events[0] if self.events else None,
                "last_event": self.events[-1] if self.events else None, "denied": self.denied}


class Act:
    """What a catalogue entry acts through: the range's activities, each event noted for its launch, and time
    that a stop or a new run cuts short. `pace` scales every wait (0 in a check: no wait, and a short tail)."""

    KEEP_STEPS_UNPACED = 2

    def __init__(self, company: Range, launch: Launch, stop: threading.Event, pace: float) -> None:
        self.range, self.launch, self.stop, self.pace = company, launch, stop, pace
        self.rng = random.Random(launch.seed)

    def _note(self, event: dict[str, Any]) -> str:
        if len(self.launch.events) < 400:
            self.launch.events.append(event["event_id"])
        if event["outcome"] == "denied" and event["detail"].get("reason") in CONTROL_REASONS:
            self.launch.denied += 1
        return event["outcome"]

    ACTIVITIES = frozenset({"login", "request", "process", "flow", "files_op", "account", "task", "token", "service",
                            "log", "inbound", "records"})

    def __getattr__(self, name: str) -> Callable[..., str]:
        if name not in Act.ACTIVITIES:
            raise AttributeError(name)
        activity = getattr(self.range, name)
        return lambda *args, **kwargs: self._note(activity(*args, **kwargs))

    @property
    def stopped(self) -> bool:
        return self.stop.is_set() or self.range.contract.run_id != self.launch.run_id

    def wait(self, seconds: float) -> bool:
        """Wait, unless stopped; False once it is."""
        if self.stopped:
            return False
        if self.pace > 0:
            self.stop.wait(seconds * self.pace)
        return not self.stopped

    def keep(self, step: Callable[[], Any], every: float, until: float = 120) -> None:
        """Keep going at a low rate after the burst: `step` every `every` seconds for up to `until` seconds."""
        times = int(until // every) if self.pace > 0 else self.KEEP_STEPS_UNPACED
        for _ in range(max(1, times)):
            if not self.wait(every):
                return
            step()

    def pick(self, items: Any) -> Any:
        return self.rng.choice(tuple(items))

    def attacker(self, external: bool = True) -> str:
        """A synthetic attacker's address: 203.0.113.0/24 outside, or the test range 198.51.100.2-.9."""
        return f"203.0.113.{self.rng.randint(5, 250)}" if external else f"198.51.100.{self.rng.randint(2, 9)}"


class Launcher:
    """Starts launches in threads (several at once, or staggered) and keeps the newest 60 as the journal."""

    def __init__(self, company: Range, catalogue: Any, *, pace: float = 1.0) -> None:
        self.range, self.catalogue, self.pace = company, catalogue, pace
        self.lock = threading.Lock()
        self.journal: list[Launch] = []
        self.stop_event = threading.Event()
        self.number = 0

    def stop(self) -> int:
        """Stop every running launch; a new event starts the next ones."""
        with self.lock:
            running = sum(launch.state in ("waiting", "running") for launch in self.journal)
            self.stop_event.set()
            self.stop_event = threading.Event()
            return running

    def launch(self, ids: list[str], *, stagger: float = 0, seed: int | None = None,
               wait: bool = False) -> list[Launch]:
        entries = [self.catalogue.BY_ID[entry_id] for entry_id in ids]
        if not 1 <= len(entries) <= 10 or not 0 <= stagger <= 60:
            raise ValueError("Launch 1 to 10 entries, staggered 0 to 60 seconds apart.")
        base = seed if seed is not None else secrets.randbelow(1_000_000)
        with self.lock:
            stop = self.stop_event
            launches = []
            for index, entry in enumerate(entries):
                self.number += 1
                launches.append(Launch(f"L{self.number:04d}", entry, (base + index) % 1_000_000,
                                       self.range.contract.run_id))
            self.journal.extend(launches)
            del self.journal[:-60]
        threads = []
        for index, launch in enumerate(launches):
            thread = threading.Thread(target=self._run, args=(launch, stop, index * stagger), daemon=True,
                                      name=f"range-{launch.id}")
            thread.start()
            threads.append(thread)
        if wait:
            for thread in threads:
                thread.join()
        return launches

    def random(self, count: int = 1, *, tactic: str | None = None, stagger: float = 0, seed: int | None = None,
               wait: bool = False) -> list[Launch]:
        pool = [entry for entry in self.catalogue.CATALOGUE if entry.kind == "technique"
                and (tactic is None or tactic in entry.tactics)]
        if not 1 <= count <= 10 or count > len(pool):
            raise ValueError("Random picks 1 to 10 techniques, at most as many as the tactic has.")
        chooser = random.Random(seed)
        return self.launch([entry.id for entry in chooser.sample(pool, count)], stagger=stagger, seed=seed, wait=wait)

    def _run(self, launch: Launch, stop: threading.Event, delay: float) -> None:
        act = Act(self.range, launch, stop, self.pace)
        if delay and not act.wait(delay):
            launch.state = "stopped"
            return
        launch.state, launch.started = "running", _now()
        try:
            launch.entry.run(act)
            launch.state = "stopped" if act.stopped else "done"
        except Exception as error:  # noqa: BLE001 - one failed launch never stops the range
            launch.state = f"failed: {type(error).__name__}"
        launch.ended = _now()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ----- the contract's listener, with the lost-answer fault -----

def serve_contract(company: Range, host: str, port: int, *, names: tuple[str, ...] = ()) -> Any:
    """contract_kit's listener, except that a control answer an armed `lose_answer` fault takes is never sent:
    the connection closes, and the caller must find out what happened from `/operations/{id}`."""

    class Handler(listener._Handler):  # noqa: SLF001 - the vendored kit's handler, with one fault added
        def _answer(self, status: int, payload: dict) -> None:
            if self.command == "POST" and self.path.startswith("/controls/") and company.take_lost_answer(status, payload):
                self.close_connection = True
                return
            super()._answer(status, payload)

    server = ThreadingHTTPServer((host, port), Handler)
    bound = server.server_address[1]
    Handler.system = company.contract
    Handler.hosts = frozenset({f"127.0.0.1:{bound}", f"localhost:{bound}", *(f"{name}:{bound}" for name in names),
                               *names})
    threading.Thread(target=server.serve_forever, name=f"range-contract-{bound}", daemon=True).start()
    return server


def run(company: Range, *, contract_port: int = CONTRACT_PORT, host: str = "0.0.0.0",
        names: tuple[str, ...] = (), interval: float = 4.0) -> Any:
    server = serve_contract(company, host, contract_port, names=names)

    def clock_loop() -> None:
        rng = random.Random()
        last = time.monotonic()
        while True:
            time.sleep(1)
            company.contract.sweep()  # the range's own clock lifts a control whose time is up, agent or not
            if company.traffic and time.monotonic() - last >= interval:
                last = time.monotonic()
                try:
                    company.routine(rng)
                except ValueError:
                    pass
    threading.Thread(target=clock_loop, name="range-clock", daemon=True).start()
    return server


# ----- the operator CLI, through the console's API inside the container -----

def _console_call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    import console  # the console module beside this one
    token = console.token_path().read_text(encoding="utf-8").strip()
    origin = f"http://127.0.0.1:{CONSOLE_PORT}"
    request = urllib.request.Request(origin + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"X-Console-Token": token, "Origin": origin,
                                              "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        return json.loads(error.read() or b"{}")


def main(argv: list[str] | None = None) -> int:
    import catalogue
    parser = argparse.ArgumentParser(description="The attack range and its lab operator's CLI.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="run the range (Docker runs this)")
    listing = sub.add_parser("list", help="the catalogue")
    listing.add_argument("--tactic", choices=catalogue.TACTICS)
    launch = sub.add_parser("launch", help="launch catalogue entries, together or staggered")
    launch.add_argument("ids", nargs="+", metavar="ID")
    launch.add_argument("--stagger", type=float, default=0)
    pick = sub.add_parser("random", help="launch randomly chosen techniques")
    pick.add_argument("--count", type=int, default=1)
    pick.add_argument("--tactic", choices=catalogue.TACTICS)
    pick.add_argument("--stagger", type=float, default=0)
    sub.add_parser("stop", help="stop every running launch")
    fault = sub.add_parser("fault", help="arm a fault for the next control, record a gap, or clear them")
    fault.add_argument("fault", choices=(*FAULTS, "clear"))
    traffic = sub.add_parser("traffic", help="ordinary work on or off")
    traffic.add_argument("state", choices=("on", "off"))
    sub.add_parser("status", help="the range's controls, faults and launches")
    sub.add_parser("reset", help="a new run: every control and fault lifted")
    sub.add_parser("console", help="print the console's link for this boot")
    args = parser.parse_args(argv)
    if args.command == "serve":
        import console
        public = os.environ.get("RANGE_CONTRACT_PUBLIC_PORT", "8785")
        company = Range(read_token=_token("agent_read_token"), control_token=_token("agent_control_token"),
                        deployment_id=_deployment())
        company.traffic = os.environ.get("RANGE_TRAFFIC", "on") != "off"
        launcher = Launcher(company, catalogue)
        run(company, names=(f"127.0.0.1:{public}", f"localhost:{public}", "range"),
            interval=max(1.0, min(60.0, float(os.environ.get("RANGE_TRAFFIC_INTERVAL", "4")))))
        console.start(company, launcher, int(os.environ.get("RANGE_CONSOLE_PUBLIC_PORT", "8787")))
        print(f"range {VERSION}: contract on {CONTRACT_PORT}, console on {CONSOLE_PORT}", flush=True)
        while True:
            time.sleep(3600)
    if args.command == "list":
        for entry in catalogue.CATALOGUE:
            if args.tactic is None or args.tactic in entry.tactics:
                print(f"{entry.id:<12} {entry.kind:<10} {entry.tactic:<20} {entry.name}")
        return 0
    if args.command == "console":
        import console
        print(console.link(int(os.environ.get("RANGE_CONSOLE_PUBLIC_PORT", "8787"))))
        return 0
    body: dict[str, Any] = {"action": args.command}
    if args.command == "launch":
        body.update(entries=args.ids, stagger=args.stagger)
    elif args.command == "random":
        body.update(count=args.count, tactic=args.tactic, stagger=args.stagger)
    elif args.command == "fault":
        body.update(fault=args.fault)
    elif args.command == "traffic":
        body.update(on=args.state == "on")
    answer = _console_call("GET", "/api/status") if args.command == "status" else _console_call("POST", "/api/act", body)
    print(json.dumps(answer, indent=2))
    return 0 if "error" not in answer else 1


if __name__ == "__main__":
    sys.exit(main())
