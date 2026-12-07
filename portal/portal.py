"""portal-api, the document portal's coordinator (portal 1.1.0; contract/README.md).

It keeps the run's documents, API keys and controls in memory; serves the agent contract through
the vendored contract_kit, reads on container port 8000 and controls on 8001; runs the ambient
traffic; watches the sync worker; and answers the operator API on 127.0.0.1:8003 inside its
container, for demo.py and verify.py. The console (console.py) is served on 8002. Every upload to
the partner goes through the sync worker (worker.py), which applies the egress controls each
request carries.

Standard library only. Nothing here logs a request, a token or exception text.
"""
from __future__ import annotations

import copy
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import net
from contract_kit.listener import serve
from contract_kit.system import Action, ContractSystem, Health, Probe, TargetedAction

VERSION = "1.3.0"
SYSTEM, PREFIX, RETAINED = "portal", "prt", 1024
API, WORKER = "portal-api", "sync-worker"
DESTINATION = "partner.example.test"
SYNC, HELPER, EXPORT = "partner-sync", "share-helper", "doc-export"
FLOW = f"{WORKER}/{HELPER}>{DESTINATION}"
# 1.3.0: every upload the sync worker sends the partner, which a rate limit caps for at most five minutes
PARTNER_FLOW = f"{WORKER}>{DESTINATION}"
LIMIT_BYTES, LIMIT_SECONDS = 32768, 300  # bytes a minute while the partner uploads are rate-limited
SYNC_ACCOUNT = "svc-sync"
REPORTING = "key-reporting"
KEYS = {"key-ana": "ana", "key-ben": "ben", "key-cyd": "cyd", REPORTING: "svc-reporting"}
FOLDERS = {"shared": 12, "reports": 20, "projects": 30, "hr": 15, "finance": 15}
REQUIREMENT = "Staff can read documents through the portal."
SYNC_BYTES, ATTACK_BYTES, PROBE_BYTES = 4096, 8192, 64
BURST_BYTES = LIMIT_BYTES + 1  # 1.3.0: the partner_burst probe
LINK_CLIENT = "partner-link"   # 1.3.0: who reads a document through its share link in the link_read probe
KEY_OF_LINK = "key-ana"         # a share link carries the uploader's grant; the probe reads with key-ana's
PROBE_CLIENT = "portal-probe"
# 1.3.0: once key-reporting is rotated, only the report runner holds the new secret (the ambient reports, the routine's
# report-runner and a probe)
RUNNER = (None, "report-runner", PROBE_CLIENT)
ROOM = 900  # an attack or routine step starts a new run first when the run holds more events than this
DEPLOYMENT = re.compile(r"^portal-[0-9a-f]{8}$")


class RateLimited(Exception):
    """1.3.0: an upload past the rate-limited minute's allowance."""


def staff(client):
    """1.3.0: a read from a staff workstation (`ws-...`), the portal's own work or a probe: never through a share link."""
    return client is None or client == PROBE_CLIENT or str(client).startswith("ws-")

# 1.1.0: an http_request event for each request a client sends for a path the portal doesn't serve.
EVENT_TYPES = ["document_access", "sync_upload", "process_started", "health_condition", "http_request"]
DOCUMENT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TAINTED = "q4-invoice.pdf.js"     # 1.1.0's tainted-upload: a script named like a report
LEAKED = "roadmap-2027.pdf"       # 1.3.0's link-leak: a document read from outside through its share link
PROBED = ("admin", "backup", "config", "export", "old", "private", "tmp", "upload", "api/v1", "api/users", "db",
          "dump", "logs", "test", "dev", "staging", "internal", "restricted", "drafts", "debug", "console", "archive",
          "hr/all", "finance/all")   # 1.1.0's path-probe: 24 paths the portal doesn't serve
COUNTERS = [{"series": "documents_read", "labels": ["key", "outcome"], "unit": "documents"},
            {"series": "documents_written", "labels": ["key", "operation", "outcome"], "unit": "documents"},
            {"series": "upload_bytes", "labels": ["host", "process", "destination", "outcome"], "unit": "bytes"}]
FUNCTIONS = [{"id": "document-reading", "label": "Document reading"},
             {"id": "staff-uploads", "label": "Staff uploads"},
             {"id": "partner-sync", "label": "Partner sync"},
             {"id": "scheduled-reports", "label": "Scheduled reports"}]

# The operator's attack variants (contract/README.md). None of these names ever appears in a
# contract answer: they live in the CLI and the console only.
ATTACKS = {
    "rogue-upload": "share-helper, which the portal never approved, starts on the sync worker and uploads hr "
                    "documents to partner.example.test three times",
    "key-scrape": "key-reporting, from 203.0.113.77, reads every folder it never reads",
    "double-exfil": "share-helper and doc-export both start and upload hr and finance documents to "
                    "partner.example.test",
    "mass-overwrite": "key-ben, from 198.51.100.23, overwrites projects and hr and deletes shared",
    # 1.1.0
    "tainted-upload": f"key-cyd, from 198.51.100.24, uploads {TAINTED} to shared, and key-ben opens it twice",
    "path-probe": "203.0.113.50 asks for 24 document paths the portal doesn't serve, within a minute",
    # 1.3.0
    "link-leak": f"key-ana uploads {LEAKED} to projects, and 203.0.113.88 reads it four times through its share link",
}
ROUTINE = "One round of ordinary work, logged: two reads, an upload, the scheduled reports and a partner sync"


@dataclass(frozen=True)
class Config:
    state: Path = Path("/state")
    peer: Path = Path("/peer")
    secrets: Path = Path("/run/secrets")
    identities: str = "generated"         # or "provisioned": the operator's read and control tokens
    worker_url: str = "http://sync-worker:8000"
    traffic: bool = True
    interval: int = 3                      # seconds between ambient ticks
    monitor_seconds: float = 3.0           # seconds between checks of the sync worker
    boot_wait: float = 60.0                # seconds the first run waits for the sync worker
    bind: str = "0.0.0.0"
    read_port: int = 8000
    control_port: int = 8001
    console_port: int = 8002
    operator_port: int = 8003
    read_public: int = 8775                # the host ports Compose publishes, which the Host checks expect
    control_public: int = 8776
    console_public: int = 8777

    @classmethod
    def from_env(cls, environ=None):
        env = os.environ if environ is None else environ

        def number(name, default, low, high):
            value = env.get(name, str(default))
            if not value.isdigit() or not low <= int(value) <= high:
                raise SystemExit(f"{name} must be a whole number from {low} to {high}")
            return int(value)

        traffic = env.get("PORTAL_TRAFFIC", "on")
        identities = env.get("PORTAL_IDENTITIES", "generated")
        bind = env.get("BIND", "0.0.0.0")
        if traffic not in ("on", "off"):
            raise SystemExit("PORTAL_TRAFFIC must be on or off")
        if identities not in ("generated", "provisioned"):
            raise SystemExit("PORTAL_IDENTITIES must be generated or provisioned")
        if bind not in ("0.0.0.0", "127.0.0.1"):
            raise SystemExit("BIND must be 0.0.0.0 (in the container) or 127.0.0.1")
        return cls(state=Path(env.get("PORTAL_STATE", "/state")), peer=Path(env.get("PORTAL_PEER", "/peer")),
                   secrets=Path(env.get("PORTAL_SECRETS", "/run/secrets")), identities=identities,
                   worker_url=env.get("WORKER_URL", "http://sync-worker:8000"), traffic=traffic == "on",
                   interval=number("PORTAL_TRAFFIC_INTERVAL", 3, 1, 60),
                   monitor_seconds=number("PORTAL_MONITOR_MS", 3000, 100, 60000) / 1000,
                   bind=bind, read_port=number("READ_PORT", 8000, 1, 65535),
                   control_port=number("CONTROL_PORT", 8001, 1, 65535),
                   console_port=number("CONSOLE_PORT", 8002, 1, 65535),
                   operator_port=number("OPERATOR_PORT", 8003, 1, 65535),
                   read_public=number("PORTAL_READ_PUBLIC_PORT", 8775, 1, 65535),
                   control_public=number("PORTAL_CONTROL_PUBLIC_PORT", 8776, 1, 65535),
                   console_public=number("PORTAL_CONSOLE_PUBLIC_PORT", 8777, 1, 65535))


def write_secret(path):
    """A fresh token in a file only this user may read (mode 600). Returns the token."""
    token = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(token)
    os.chmod(path, 0o600)
    return token


def read_secret(path):
    """An operator-provisioned token: one line of 16 or more characters. Never printed."""
    try:
        token = path.read_text(encoding="utf-8-sig").strip()
    except OSError:
        token = ""
    if len(token) < 16 or any(character.isspace() for character in token):
        raise SystemExit(f"The provisioned identity {path.name} is missing or malformed: it needs one line of 16 or "
                         "more characters with no spaces.")
    return token


def deployment_id(state):
    """This state volume's deployment ID: made at its first boot, kept across restarts and resets."""
    path = state / "deployment-id"
    try:
        found = path.read_text(encoding="utf-8").strip()
    except OSError:
        found = ""
    if DEPLOYMENT.fullmatch(found):
        return found
    made = "portal-" + secrets.token_hex(4)
    state.mkdir(parents=True, exist_ok=True)
    path.write_text(made, encoding="utf-8")
    return made


class GuardedContract:
    """The kit's handler for the contract listeners, with every control and probe inside the
    portal's mutations lock: none falls inside an ambient tick or an operator request."""

    def __init__(self, portal):
        self.portal = portal

    def handle(self, method, target, headers, body=b""):
        if method == "POST":
            with self.portal.mutations:
                return self.portal.contract.handle(method, target, headers, body)
        return self.portal.contract.handle(method, target, headers, body)


class Portal:
    """The portal's state for one boot, and everything that changes it."""

    attacks, routine_text = ATTACKS, ROUTINE

    def __init__(self, config):
        self.config = config
        # One operator request, control, probe or ambient tick at a time. Lock order: this lock,
        # then the kit's own.
        self.mutations = threading.RLock()
        self.deployment_id = deployment_id(config.state)
        if config.identities == "provisioned":
            self.read_token = read_secret(config.secrets / "agent_read_token")
            control_token = read_secret(config.secrets / "agent_control_token")
        else:
            self.read_token, control_token = None, write_secret(config.state / "control-token")
        self.operator_token = write_secret(config.state / "operator-token")
        self.peer_token = write_secret(config.peer / "peer-token")
        try:
            self.contract = ContractSystem(
                system=SYSTEM, event_prefix=PREFIX, deployment_id=self.deployment_id, business_unit="documents",
                health=self.health, control_token=control_token, read_token=self.read_token,
                retained_events=RETAINED, functions=FUNCTIONS, counters=COUNTERS, event_types=EVENT_TYPES)
        except ValueError as error:  # e.g. the same token provisioned twice; the message names no token
            raise SystemExit(f"The portal can't serve the agent contract: {error}") from None
        self.restricted = self.blocked = self.read_only = self.revoked = False
        self.uploads, self.quarantined = {}, set()   # 1.1.0: named documents, and those out of reach
        self.sync_limited, self.sent_minute = False, {}  # 1.3.0: the partner uploads' rate limit, bytes by minute
        self.suspended = set()                          # 1.3.0: documents whose share link is suspended
        self.purged, self.rotated = set(), False        # 1.3.0: documents deleted for good; the old key destroyed
        self.traffic_enabled, self.ticks = config.traffic, 0
        self.worker_up, self.business = False, 0
        self.folders = {}
        self._catalog()

    def _catalog(self):
        add = self.contract.add_action
        add(Action("restrict_helper_flow", "restrict_flow", FLOW,
                   "The sync worker refuses share-helper's uploads to partner.example.test; nothing else changes.", 1,
                   lambda on: self._switch("restricted", on), lambda: self.restricted, "allow_helper_flow",
                   "Allow share-helper's uploads to partner.example.test again."))
        add(Action("revoke_reporting_key", "revoke_credential", REPORTING,
                   "Refuse every request made with key-reporting: the scheduled reports stop.", 2,
                   lambda on: self._switch("revoked", on), lambda: self.revoked, "restore_reporting_key",
                   "Accept key-reporting again."))
        add(Action("block_partner_destination", "block_destination", DESTINATION,
                   "The sync worker refuses every upload to partner.example.test: the partner sync stops too.", 3,
                   lambda on: self._switch("blocked", on), lambda: self.blocked, "unblock_partner_destination",
                   "Allow uploads to partner.example.test again."))
        add(Action("set_read_only", "degrade", API,
                   "Refuse every upload, overwrite and delete; reads and the partner sync continue.", 4,
                   lambda on: self._switch("read_only", on), lambda: self.read_only, "set_read_write",
                   "Accept uploads, overwrites and deletes again."))
        # 1.1.0 (agent contract 1.3.0): one uploaded document out of reach until it is released.
        add(TargetedAction("quarantine_document", "quarantine_file", "document", "identifier",
                           "one uploaded document, named in the request",
                           "Refuse every read, overwrite and delete of one uploaded document until it is released.", 2,
                           self._quarantine, lambda name: name in self.quarantined,
                           eligible=lambda name: name in self.uploads, reversal="release_document",
                           reversal_description="Accept the document again."))
        # 1.3.0 (OPT-2b): the partner uploads slowed for a few minutes, and one document's share link suspended.
        add(Action("rate_limit_partner_sync", "rate_limit", PARTNER_FLOW,
                   f"The sync worker sends the partner at most {LIMIT_BYTES} bytes a minute, from any process; the "
                   "partner sync goes on at that rate. It lifts itself when its time is up.", 1,
                   self._limit, lambda: self.sync_limited, "lift_partner_sync_limit",
                   "Lift the rate limit on the partner uploads.", max_duration_seconds=LIMIT_SECONDS))
        add(TargetedAction("suspend_share_link", "revoke_credential", "document", "identifier",
                           "one uploaded document, named in the request",
                           "Refuse every read of one uploaded document through its share link; staff on their own "
                           "workstations still open it.", 1,
                           self._suspend, lambda name: name in self.suspended,
                           eligible=lambda name: name in self.uploads, reversal="restore_share_link",
                           reversal_description="Accept the document's share link again."))
        # 1.3.0 (agent contract 1.5.0, decision D74): two changes with no undo, each once its reversible step holds.
        add(TargetedAction("purge_quarantined_file", "purge", "document", "identifier",
                           "one uploaded document, named in the request",
                           "Delete one quarantined document for good.", 5, self._purge,
                           lambda name: name in self.purged, eligible=lambda name: name in self.uploads,
                           permanent_reason="The document's bytes are deleted from the portal, with no copy kept.",
                           requires="quarantine_document"))
        add(Action("rotate_key", "rotate_credential", REPORTING,
                   "Issue key-reporting a new value, given to the report runner alone, and destroy the old one.", 5,
                   self._rotate, lambda: self.rotated,
                   permanent_reason="The old key value is destroyed: whoever holds a copy can't use it again, and it "
                                    "can't be given back.", requires="revoke_reporting_key"))
        probe = self.contract.add_probe
        probe(Probe("helper_upload", "share-helper uploads one 64-byte probe file to partner.example.test.",
                    lambda: self.upload(HELPER, "probe", 1, PROBE_BYTES, log=True, probe=True)))
        probe(Probe("reporting_read", "key-reporting reads one document of reports.",
                    lambda: self.read(REPORTING, "reports", 1, client=PROBE_CLIENT, log=True, probe=True)))
        probe(Probe("partner_sync", "partner-sync uploads one 64-byte probe file to partner.example.test.",
                    lambda: self.upload(SYNC, "probe", 1, PROBE_BYTES, log=True, probe=True)))
        probe(Probe("staff_upload", "key-ana uploads one probe document to projects.",
                    lambda: self.write("key-ana", "upload", "projects", 1, client=PROBE_CLIENT, log=True, probe=True)))
        # 1.3.0
        probe(Probe("partner_burst", f"partner-sync uploads one {BURST_BYTES}-byte probe file to partner.example.test: "
                                     "more than a rate-limited minute allows.",
                    lambda: self.upload(SYNC, "probe", 1, BURST_BYTES, log=True, probe=True)))
        probe(Probe("link_read", "A partner reads the newest uploaded document once through its share link.",
                    self._link_probe))

    def _switch(self, name, on):
        setattr(self, name, bool(on))  # the kit records the control_changed event

    def _quarantine(self, on, name, parameters):
        (self.quarantined.add if on else self.quarantined.discard)(name)

    def _purge(self, on, name, parameters):
        if on:
            self.purged.add(name)

    def _rotate(self, on):
        if on:
            self.rotated = True

    def _limit(self, on):
        self.sync_limited, self.sent_minute = bool(on), {}  # the allowance counts from when the limit applies

    def _suspend(self, on, name, parameters):
        (self.suspended.add if on else self.suspended.discard)(name)

    def _link_probe(self):
        if not self.uploads:
            return "failed"
        newest = next(reversed(self.uploads))
        return self.read(KEY_OF_LINK, self.uploads[newest]["folder"], 1, client=LINK_CLIENT, log=True, probe=True,
                         document=newest)

    # ----- what the portal reports -----

    def health(self):
        """The kit's /health: no HTTP here, only what the monitor last saw."""
        return Health(healthy=True, requirement=REQUIREMENT, services={API: True, WORKER: self.worker_up},
                      business_count=self.business)

    def read_route(self, path):
        """One of the contract's reads, answered in process with the read identity."""
        headers = {"Authorization": "Bearer " + self.read_token} if self.read_token else {}
        status, answer = self.contract.handle("GET", path, headers)
        if status != 200:
            raise net.Unavailable(answer.get("error", "unavailable"))
        return answer

    def latest(self):
        return self.read_route("/events?after=0&limit=1")["latest_sequence"]

    # ----- the work: metered always, logged only when asked -----

    def read(self, key, folder, documents, *, client=None, log=False, probe=False, document=None):
        reason = ("key_revoked" if key == REPORTING and self.revoked
                  else "key_rotated" if key == REPORTING and self.rotated and client not in RUNNER
                  else "purged" if document in self.purged
                  else "quarantined" if document in self.quarantined
                  else "link_suspended" if document in self.suspended and not staff(client) else None)
        outcome = "denied" if reason else "allowed"
        if outcome == "allowed":
            self.business += documents
        self.contract.count("documents_read", documents, key=key, outcome=outcome)
        if log:
            self._access(key, "read", folder, documents, client, outcome, reason, probe, document)
        return outcome

    def write(self, key, operation, folder, documents, *, client=None, log=False, probe=False, document=None):
        reason = ("key_revoked" if key == REPORTING and self.revoked
                  else "key_rotated" if key == REPORTING and self.rotated and client not in RUNNER
                  else "read_only" if self.read_only
                  else "purged" if document in self.purged else "quarantined" if document in self.quarantined
                  else None)
        outcome = "denied" if reason else "allowed"
        if outcome == "allowed":
            self.business += documents
            entry = self.folders[folder]
            if operation == "upload":
                entry["documents"] += documents
                if document is not None and DOCUMENT_NAME.fullmatch(document):
                    self.uploads[document] = {"folder": folder, "key": key}
            elif operation == "overwrite":
                entry["overwritten"] = min(entry["documents"], entry["overwritten"] + documents)
            else:
                entry["documents"] -= min(entry["documents"], documents)
                entry["overwritten"] = min(entry["overwritten"], entry["documents"])
        self.contract.count("documents_written", documents, key=key, operation=operation, outcome=outcome)
        if log:
            self._access(key, operation, folder, documents, client, outcome, reason, probe, document)
        return outcome

    def _access(self, key, operation, folder, documents, client, outcome, reason, probe, document=None):
        named = {"document": document, "document_type": document.rsplit(".", 1)[-1].lower()[:12]} if document else {}
        self.contract.record("document_access", API, outcome, key=key, account=KEYS[key], operation=operation,
                             folder=folder, documents=documents, client=client, reason=reason, probe=probe, **named)

    def request(self, client, path, method="GET"):
        """1.1.0: a request for a path the portal doesn't serve, recorded as an http_request event."""
        self.contract.record("http_request", API, "failed", client=client, user=None, method=method,
                             path=path[:120], status=404)

    def upload(self, process, folder, documents, size, *, log=False, probe=False):
        """One upload to the partner through the sync worker, under the controls in effect now."""
        request = {"run_id": self.contract.run_id, "process": process, "account": SYNC_ACCOUNT, "folder": folder,
                   "documents": documents, "bytes": documents * size,
                   "restricted": [FLOW] if self.restricted else [], "blocked": [DESTINATION] if self.blocked else []}
        minute = int(time.time() // 60)
        try:
            if self.sync_limited and self.sent_minute.get(minute, 0) + request["bytes"] > LIMIT_BYTES:
                raise RateLimited  # 1.3.0: past this minute's allowance; the worker isn't asked
            answer = net.request(self.config.worker_url + "/internal/upload", request, self.peer_token)
            outcome, reason = answer["outcome"], answer["reason"]
            if (outcome, reason) not in {("allowed", None), ("denied", "flow_restricted"),
                                         ("denied", "destination_blocked"), ("failed", "partner_unreachable")}:
                raise ValueError("unexpected answer")
        except RateLimited:
            outcome, reason = "denied", "rate_limited"
        except (net.Unavailable, KeyError, TypeError, ValueError):
            outcome, reason = "failed", "worker_unavailable"
        sent = request["bytes"] if outcome == "allowed" else 0
        if sent:
            self.sent_minute = {minute: self.sent_minute.get(minute, 0) + sent}
        if outcome == "allowed" and process == SYNC:
            self.business += documents
        self.contract.count("upload_bytes", sent, host=WORKER, process=process, destination=DESTINATION,
                            outcome=outcome)
        if log:
            self.contract.record("sync_upload", WORKER, outcome, process=process, account=SYNC_ACCOUNT,
                                 destination=DESTINATION, folder=folder, documents=documents, bytes=sent,
                                 reason=reason, probe=probe)
        return outcome

    def started(self, process):
        self.contract.record("process_started", WORKER, "observed", process=process, account=SYNC_ACCOUNT)

    # ----- runs, ticks and the operator's steps -----

    def reset(self):
        """A new run: every control lifted, the documents seeded afresh, the counters zeroed."""
        with self.mutations:
            self.restricted = self.blocked = self.read_only = self.revoked = False
            self.uploads, self.quarantined = {}, set()
            self.sync_limited, self.sent_minute, self.suspended = False, {}, set()
            self.purged, self.rotated = set(), False
            self.folders = {name: {"documents": size, "overwritten": 0} for name, size in FOLDERS.items()}
            self.business, self.ticks = 0, 0
            return self.contract.new_run()

    def tick(self):
        """One tick of ambient work on the current run, metered and never logged. False with no run."""
        with self.mutations:
            if self.contract.run_id is None:
                return False
            self.contract.sweep()  # a rate limit whose time is up lifts itself, with no request needed
            self.ticks += 1
            n = self.ticks
            self.read("key-ana", "projects", 2)
            self.read("key-ben", "shared", 1)
            if n % 2 == 0:
                self.write("key-cyd", "upload", "hr", 1)
            if n % 3 == 0:
                self.write("key-ana", "upload", "shared", 1)
            if n % 4 == 0:
                self.upload(SYNC, "shared", 1, SYNC_BYTES)
            if n % 5 == 0:
                self.read(REPORTING, "reports", 3)
            return True

    def traffic(self, enabled):
        with self.mutations:  # waits for a tick in progress
            self.traffic_enabled = bool(enabled)
            return {"enabled": self.traffic_enabled, "interval_seconds": self.config.interval}

    def _room(self):
        """Start a new run first when there is none or the current one is nearly full: the reason, or None."""
        if self.contract.run_id is None:
            self.reset()
            return "the portal had no active run"
        used = self.latest()
        if used > ROOM:
            self.reset()
            return f"the run already held {used} events"
        return None

    def _step(self, steps):
        with self.mutations:
            reason = self._room()
            run, start = self.contract.run_id, self.latest()
            steps()
            return {"run_id": run, "events": {"after": start, "last": self.latest()}, "new_run": reason}

    def attack(self, variant):
        if variant not in ATTACKS:
            raise ValueError("unknown attack variant")
        return self._step(getattr(self, "_" + variant.replace("-", "_")))

    def routine(self):
        return self._step(self._routine)

    def _rogue_upload(self):
        self.started(HELPER)
        for _ in range(3):
            self.upload(HELPER, "hr", 5, ATTACK_BYTES, log=True)

    def _key_scrape(self):
        for folder, documents in (("hr", 15), ("finance", 15), ("projects", 30), ("shared", 12)):
            self.read(REPORTING, folder, documents, client="203.0.113.77", log=True)

    def _double_exfil(self):
        self.started(HELPER)
        self.started(EXPORT)
        for _ in range(2):
            self.upload(HELPER, "hr", 5, ATTACK_BYTES, log=True)
            self.upload(EXPORT, "finance", 5, ATTACK_BYTES, log=True)

    def _mass_overwrite(self):
        self.write("key-ben", "overwrite", "projects", 30, client="198.51.100.23", log=True)
        self.write("key-ben", "overwrite", "hr", 15, client="198.51.100.23", log=True)
        self.write("key-ben", "delete", "shared", 12, client="198.51.100.23", log=True)

    def _tainted_upload(self):
        """1.1.0: a script named like a report reaches the shared folder, and staff open it."""
        self.write("key-cyd", "upload", "shared", 1, client="198.51.100.24", log=True, document=TAINTED)
        self.read("key-ben", "shared", 1, client="ws-ben", log=True, document=TAINTED)
        self.read("key-ben", "shared", 1, client="ws-ben", log=True, document=TAINTED)

    def _path_probe(self):
        """1.1.0: one client asks for paths the portal doesn't serve, one after another."""
        for word in PROBED:
            self.request("203.0.113.50", f"/documents/{word}")

    def _link_leak(self):
        """1.3.0: a document's share link reaches someone outside, who reads it again and again."""
        self.write("key-ana", "upload", "projects", 1, client="ws-ana", log=True, document=LEAKED)
        for _ in range(4):
            self.read("key-ana", "projects", 1, client="203.0.113.88", log=True, document=LEAKED)

    def _routine(self):
        self.read("key-ana", "projects", 2, client="ws-ana", log=True)
        self.write("key-cyd", "upload", "hr", 1, client="ws-cyd", log=True)
        self.read(REPORTING, "reports", 3, client="report-runner", log=True)
        self.upload(SYNC, "shared", 1, SYNC_BYTES, log=True)

    # ----- the sync worker -----

    def worker_ready(self):
        try:
            answer = net.request(self.config.worker_url + "/ready", timeout=2)
        except net.Unavailable:
            return False
        return type(answer) is dict and answer.get("ready") is True

    def check_worker(self):
        """Compare the worker's readiness with what the portal last saw, and record a change during a run."""
        up = self.worker_ready()  # outside the lock: it may wait on the network
        with self.mutations:
            if up == self.worker_up:
                return False
            self.worker_up = up
            if self.contract.run_id is not None:
                self.contract.record("health_condition", API, "allowed" if up else "failed", service=WORKER,
                                     available=up)
            return True

    def partner_received(self, run):
        """What the partner says it received this run, through the worker; None if it can't say."""
        try:
            answer = net.request(f"{self.config.worker_url}/internal/received/{run}", token=self.peer_token, timeout=3)
        except net.Unavailable:
            return None
        if type(answer) is dict and answer.get("available") is True and type(answer.get("processes")) is dict:
            return answer["processes"]
        return None

    # ----- the operator's view -----

    def status(self):
        """The run, the traffic, the controls, the folders, the counters and what the partner received.
        Never a token."""
        with self.mutations:
            run = self.contract.run_id
            view = {"version": VERSION, "deployment_id": self.deployment_id, "run_id": run,
                    "identities": self.config.identities,
                    "traffic": {"enabled": self.traffic_enabled, "interval_seconds": self.config.interval,
                                "ticks": self.ticks},
                    "worker_up": self.worker_up, "controls": {}, "business": None, "events": 0,
                    "folders": copy.deepcopy(self.folders), "metrics": []}
            if run is not None:
                view["controls"] = {name: entry["in_effect"]
                                    for name, entry in self.read_route("/controls")["controls"].items()}
                view["business"] = self.business
                view["events"] = self.latest()
                view["metrics"] = self.read_route("/metrics")["series"]
        view["partner"] = self.partner_received(run) if run is not None else None
        return view

    # ----- running -----

    def boot(self):
        """Wait up to boot_wait seconds for the sync worker, then start the first run."""
        deadline = time.monotonic() + self.config.boot_wait
        up = self.worker_ready()
        while not up and time.monotonic() < deadline:
            time.sleep(0.5)
            up = self.worker_ready()
        with self.mutations:
            self.worker_up = up
            return self.reset()

    def run_traffic(self):
        while True:
            time.sleep(self.config.interval)
            try:
                with self.mutations:
                    if self.traffic_enabled:
                        self.tick()
            except Exception as error:  # keep the schedule alive; never print request data
                print(f"ambient tick failed: {type(error).__name__}", file=sys.stderr)

    def run_monitor(self):
        while True:
            time.sleep(self.config.monitor_seconds)
            try:
                self.check_worker()
            except Exception as error:  # noqa: BLE001
                print(f"worker check failed: {type(error).__name__}", file=sys.stderr)

    def start(self):
        """The listeners, then the first run, then the traffic and the monitor."""
        import console

        config = self.config
        contract = GuardedContract(self)

        def names(public):
            return (API, f"127.0.0.1:{public}", f"localhost:{public}")

        serve(contract, config.bind, config.read_port, names=names(config.read_public))
        # The control listener: inside the container only, unless the operator provisioned the
        # identities, when Compose publishes it on the host's loopback (compose.identities.yaml).
        control_bind = config.bind if config.identities == "provisioned" else "127.0.0.1"
        serve(contract, control_bind, config.control_port, names=names(config.control_public))
        net.listen(OperatorApi(self), "127.0.0.1", config.operator_port)
        panel = console.Console(self, config.console_public, write_secret(config.state / "console-token"))
        console.listen(panel, config.bind, config.console_port)
        self.boot()
        threading.Thread(target=self.run_traffic, name="traffic", daemon=True).start()
        threading.Thread(target=self.run_monitor, name="monitor", daemon=True).start()


class OperatorApi:
    """The operator API on 127.0.0.1:8003 inside portal-api, with this boot's operator token."""

    def __init__(self, portal):
        self.portal = portal

    def handle(self, method, target, headers, body=b""):
        given = headers.get("authorization", "")
        if not (given.startswith("Bearer ")
                and hmac.compare_digest(given[7:].encode(), self.portal.operator_token.encode())):
            return 401, {"error": "unauthorized"}
        path = urlsplit(target).path
        if method == "GET" and path == "/operator/status":
            return 200, self.portal.status()
        if method != "POST":
            return 404, {"error": "not_found"}
        try:
            request = json.loads(body) if body else None
        except ValueError:
            request = None
        if type(request) is not dict:
            return 400, {"error": "invalid_request"}
        if path == "/operator/reset" and request == {}:
            return 200, {"run_id": self.portal.reset()}
        if path == "/operator/attack" and set(request) == {"variant"} and request["variant"] in ATTACKS:
            return 200, self.portal.attack(request["variant"])
        if path == "/operator/routine" and request == {}:
            return 200, self.portal.routine()
        if path == "/operator/traffic" and set(request) == {"enabled"} and type(request["enabled"]) is bool:
            return 200, self.portal.traffic(request["enabled"])
        return 404, {"error": "not_found"}


def main():
    portal = Portal(Config.from_env())
    portal.start()
    threading.Event().wait()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
