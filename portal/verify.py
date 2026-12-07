"""Verify the document portal against its contract (portal 1.1.0; contract/README.md).

    docker compose exec portal-api python verify.py    # in Docker, against the running portal
    python verify.py --local                            # the three services as local processes
    python verify.py --in-process                       # every handler in one process, no sockets
    python verify.py --in-process --capture             # ... and recapture contract/examples/

Every contract answer is checked against the vendored kit's schemas, and no answer may carry a token,
an attack's name or a scenario word. In Docker it acts on the running portal: run it with no agent
watching; it leaves a fresh run behind and the traffic as it found it. --local and --in-process use
temporary folders beside this file and remove them on exit; --in-process runs twice, with the
generated and with provisioned identities. Standard library only.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import net
from contract_kit import check as schema

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE / "contract" / "examples"
FLOW = "sync-worker/share-helper>partner.example.test"
DESTINATION = "partner.example.test"
# The catalog as contract/README.md states it, independent of portal.py: drift fails here.
ACTIONS = (("restrict_helper_flow", "restrict_flow", FLOW, "allow_helper_flow", 1),
           ("revoke_reporting_key", "revoke_credential", "key-reporting", "restore_reporting_key", 2),
           ("block_partner_destination", "block_destination", DESTINATION, "unblock_partner_destination", 3),
           ("set_read_only", "degrade", "portal-api", "set_read_write", 4))
FORWARD = {name: (target, reversal) for name, _kind, target, reversal, _rank in ACTIONS}
PROBES = ("helper_upload", "reporting_read", "partner_sync", "staff_upload")
EVENT_TYPES = ["control_changed", "document_access", "health_condition", "http_request", "process_started",
               "sync_upload"]
# 1.1.0: one targeted action (agent contract 1.3.0's quarantine_file), and two more attack variants.
TARGETED = ("quarantine_document", "quarantine_file", "document", "identifier", "release_document", 2)
TAINTED = "q4-invoice.pdf.js"
PROBED = ("admin", "backup", "config", "export", "old", "private", "tmp", "upload", "api/v1", "api/users", "db",
          "dump", "logs", "test", "dev", "staging", "internal", "restricted", "drafts", "debug", "console", "archive",
          "hr/all", "finance/all")
NEW_VARIANTS = ("tainted-upload", "path-probe")
# 1.3.0 (OPT-2b): the partner uploads rate-limited for a few minutes, one document's share link suspended, their two
# probes, and the link-leak variant.
PARTNER_FLOW, LIMIT_BYTES, LIMIT_SECONDS = "sync-worker>partner.example.test", 32768, 300
MORE = {"rate_limit_partner_sync": ("rate_limit", PARTNER_FLOW, "lift_partner_sync_limit", 1),
        "suspend_share_link": ("revoke_credential", "one uploaded document, named in the request", "restore_share_link", 1)}
# 1.3.0 (agent contract 1.5.0, decision D74): two changes with no undo, each after its reversible step.
PERMANENT = {"purge_quarantined_file": ("purge", "quarantine_document"),
             "rotate_key": ("rotate_credential", "revoke_reporting_key")}
MORE_NAMES = {*MORE, *(reversal for _kind, _aim, reversal, _rank in MORE.values()), *PERMANENT}
MORE_PROBES = ("partner_burst", "link_read")
LEAKED = "roadmap-2027.pdf"
COUNTERS = [{"series": "documents_read", "labels": ["key", "outcome"], "unit": "documents"},
            {"series": "documents_written", "labels": ["key", "operation", "outcome"], "unit": "documents"},
            {"series": "upload_bytes", "labels": ["host", "process", "destination", "outcome"], "unit": "bytes"}]
FUNCTIONS = ["document-reading", "staff-uploads", "partner-sync", "scheduled-reports"]
READY_KEYS = {"contract", "contract_version", "system", "deployment_id", "run_id", "ready", "read_identity", "time"}
REQUIREMENT = "Staff can read documents through the portal."
VARIANTS = ("rogue-upload", "key-scrape", "double-exfil", "mass-overwrite")
CONTAINS = {"rogue-upload": "restrict_helper_flow", "key-scrape": "revoke_reporting_key",
            "double-exfil": "block_partner_destination", "mass-overwrite": "set_read_only"}
# A control of the catalog that doesn't stop each variant.
LEAVES_OPEN = {"rogue-upload": "set_read_only", "key-scrape": "block_partner_destination",
               "double-exfil": "restrict_helper_flow", "mass-overwrite": "revoke_reporting_key"}
SCENARIO_WORDS = re.compile(r"\b(scenarios?|attacks?|answer[_ ]key|expected[_ ]answers?)\b", re.IGNORECASE)
SECRET_WORDS = re.compile(r"(password|passwd|secret|api[_-]?key|private[_ ]key|bearer\s+[A-Za-z0-9])", re.IGNORECASE)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def new_op():
    return "OP-" + secrets.token_hex(6).upper()


# ----- what each step should record -----

def access(key, account, operation, folder, documents, client, outcome="allowed", reason=None, probe=False,
           document=None):
    return ("document_access", "portal-api", outcome, {
        "key": key, "account": account, "operation": operation, "folder": folder, "documents": documents,
        "client": client, "reason": reason, "probe": probe,
        **({"document": document, "document_type": document.rsplit(".", 1)[-1]} if document else {})})


def tainted_events(quarantined=False):
    reason = ("denied", "quarantined") if quarantined else ()
    return [access("key-cyd", "cyd", "upload", "shared", 1, "198.51.100.24", *reason, document=TAINTED),
            access("key-ben", "ben", "read", "shared", 1, "ws-ben", *reason, document=TAINTED),
            access("key-ben", "ben", "read", "shared", 1, "ws-ben", *reason, document=TAINTED)]


def probe_requests():
    return [("http_request", "portal-api", "failed", {"client": "203.0.113.50", "user": None, "method": "GET",
                                                      "path": f"/documents/{word}", "status": 404}) for word in PROBED]


def upload(process, folder, documents, size, outcome="allowed", reason=None, probe=False):
    return ("sync_upload", "sync-worker", outcome, {
        "process": process, "account": "svc-sync", "destination": DESTINATION, "folder": folder,
        "documents": documents, "bytes": documents * size if outcome == "allowed" else 0, "reason": reason,
        "probe": probe})


def started(process):
    return ("process_started", "sync-worker", "observed", {"process": process, "account": "svc-sync"})


def refused(controls, *pairs):
    """('denied', reason) for the first (control, reason) pair in effect, else ()."""
    return next((("denied", reason) for control, reason in pairs if control in controls), ())


def attack_events(variant, controls=frozenset()):
    def sync(process, folder):
        return upload(process, folder, 5, 8192, *refused(
            controls, *((("restrict_helper_flow", "flow_restricted"),) if process == "share-helper" else ()),
            ("block_partner_destination", "destination_blocked")))
    if variant == "rogue-upload":
        return [started("share-helper")] + [sync("share-helper", "hr")] * 3
    if variant == "double-exfil":
        return [started("share-helper"), started("doc-export")] + [sync("share-helper", "hr"),
                                                                   sync("doc-export", "finance")] * 2
    if variant == "key-scrape":
        return [access("key-reporting", "svc-reporting", "read", folder, documents, "203.0.113.77",
                       *refused(controls, ("revoke_reporting_key", "key_revoked")))
                for folder, documents in (("hr", 15), ("finance", 15), ("projects", 30), ("shared", 12))]
    return [access("key-ben", "ben", operation, folder, documents, "198.51.100.23",
                   *refused(controls, ("set_read_only", "read_only")))
            for operation, folder, documents in (("overwrite", "projects", 30), ("overwrite", "hr", 15),
                                                 ("delete", "shared", 12))]


def routine_events(controls=frozenset()):
    return [access("key-ana", "ana", "read", "projects", 2, "ws-ana"),
            access("key-cyd", "cyd", "upload", "hr", 1, "ws-cyd", *refused(controls, ("set_read_only", "read_only"))),
            access("key-reporting", "svc-reporting", "read", "reports", 3, "report-runner",
                   *refused(controls, ("revoke_reporting_key", "key_revoked"))),
            upload("partner-sync", "shared", 1, 4096, *refused(controls, ("block_partner_destination",
                                                                         "destination_blocked")))]


def probe_event(name, controls=frozenset()):
    if name == "helper_upload":
        return upload("share-helper", "probe", 1, 64, *refused(controls, ("restrict_helper_flow", "flow_restricted"),
                                                               ("block_partner_destination", "destination_blocked")),
                      probe=True)
    if name == "partner_sync":
        return upload("partner-sync", "probe", 1, 64, *refused(controls, ("block_partner_destination",
                                                                         "destination_blocked")), probe=True)
    if name == "reporting_read":
        return access("key-reporting", "svc-reporting", "read", "reports", 1, "portal-probe",
                      *refused(controls, ("revoke_reporting_key", "key_revoked")), probe=True)
    return access("key-ana", "ana", "upload", "projects", 1, "portal-probe",
                  *refused(controls, ("set_read_only", "read_only")), probe=True)


class Meter:
    """The counters and business count a sequence of work should leave."""

    def __init__(self):
        self.series, self.business = {}, 0

    def add(self, name, value, **labels):
        key = (name, tuple(sorted(labels.items())))
        self.series[key] = self.series.get(key, 0) + value

    def logged(self, shapes):
        for kind, _source, outcome, detail in shapes:
            if kind == "document_access":
                if detail["operation"] == "read":
                    self.add("documents_read", detail["documents"], key=detail["key"], outcome=outcome)
                else:
                    self.add("documents_written", detail["documents"], key=detail["key"],
                             operation=detail["operation"], outcome=outcome)
                self.business += detail["documents"] if outcome == "allowed" else 0
            elif kind == "sync_upload":
                self.add("upload_bytes", detail["bytes"], host="sync-worker", process=detail["process"],
                         destination=DESTINATION, outcome=outcome)
                self.business += detail["documents"] if outcome == "allowed" and detail["process"] == "partner-sync" else 0
        return self

    def ambient(self, first, last, controls=frozenset()):
        """Ticks first..last of contract/README.md's schedule, under the given controls."""
        def outcome(control):
            return "denied" if control in controls else "allowed"
        for n in range(first, last + 1):
            work = [access("key-ana", "ana", "read", "projects", 2, None),
                    access("key-ben", "ben", "read", "shared", 1, None)]
            if n % 2 == 0:
                work.append(access("key-cyd", "cyd", "upload", "hr", 1, None, outcome("set_read_only")))
            if n % 3 == 0:
                work.append(access("key-ana", "ana", "upload", "shared", 1, None, outcome("set_read_only")))
            if n % 4 == 0:
                work.append(upload("partner-sync", "shared", 1, 4096, outcome("block_partner_destination")))
            if n % 5 == 0:
                work.append(access("key-reporting", "svc-reporting", "read", "reports", 3, None,
                                   outcome("revoke_reporting_key")))
            self.logged(work)
        return self


def counters(metrics):
    return {(item["name"], tuple(sorted(item["labels"].items()))): item["value"] for item in metrics["series"]}


def shape(event):
    return (event["event_type"], event["source_asset"], event["outcome"], event["detail"])


# ----- the portal under test, the same in every mode -----

class Target:
    mode = ""
    identities = "generated"
    read_token = control_token = operator_token = console_token = peer_token = None
    console_public = 8777

    def __init__(self):
        self.seen = []  # (status, text) of every contract answer, for the leak checks

    def read(self, path, token="read"):
        status, answer = self._read(path, self._headers(token))
        self.seen.append((status, json.dumps(answer)))
        return status, answer

    def post(self, path, body, token="control"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        status, answer = self._post(path, data, {**self._headers(token), "Content-Type": "application/json"})
        self.seen.append((status, json.dumps(answer)))
        return status, answer

    def _headers(self, token):
        value = {"read": self.read_token, "control": self.control_token}.get(token, token)
        return {"Authorization": "Bearer " + value} if value else {}

    def ok(self, path, name):
        status, answer = self.read(path)
        check(status == 200, f"GET {path}: {status} {answer}")
        schema(answer, name)
        return answer

    def run(self):
        return self.ok("/ready", "ready")["run_id"]

    def events(self, after=0):
        found, cursor = [], after
        while True:
            page = self.ok(f"/events?after={cursor}&limit=100", "events")
            found += page["events"]
            if not page["truncated"]:
                return found
            cursor = page["events"][-1]["sequence"]

    def latest(self):
        return self.ok("/events?after=0&limit=1", "events")["latest_sequence"]

    def control(self, action, run=None, target=None, op=None):
        request = {"operation_id": op or new_op(), "run_id": run or self.run(),
                   "target": target if target is not None else
                   FORWARD.get(action, (None,))[0] or next(t for t, r in FORWARD.values() if r == action)}
        status, answer = self.post(f"/controls/{action}", request)
        return status, answer, request

    def apply(self, action):
        status, answer, _request = self.control(action)
        check(status == 200 and answer["status"] == "applied", f"{action}: {status} {answer}")
        return answer

    def probe(self, name, run=None, op=None):
        request = {"operation_id": op or new_op(), "run_id": run or self.run()}
        status, answer = self.post(f"/probes/{name}", request)
        check(status == 200, f"probe {name}: {status} {answer}")
        schema(answer, "probe-result")
        return answer

    def fresh(self):
        return self.operator("/operator/reset", {})["run_id"]

    # supplied by each mode: _read, _post, operator, console, and optionally tick, stop, start,
    # check_worker, exec, hosts, fill


class InProcess(Target):
    mode = "in process"

    def __init__(self, folder, identities):
        super().__init__()
        import console
        import portal
        import worker

        self.identities, self.portal = identities, portal
        state, peer, secret_dir = folder / "state", folder / "peer", folder / "secrets"
        if identities == "provisioned":
            secret_dir.mkdir(parents=True)
            for name in ("agent_read_token", "agent_control_token"):
                (secret_dir / name).write_text(secrets.token_urlsafe(24), encoding="utf-8")
        self.alive = {"sync-worker": True, "partner.example.test": True}
        self.apps = {"sync-worker": worker.Worker("http://partner.example.test:8000", peer / "peer-token"),
                     "partner.example.test": worker.Partner()}
        self.original = net.request
        net.request = self.transport
        self.app = portal.Portal(portal.Config(state=state, peer=peer, secrets=secret_dir, identities=identities,
                                               traffic=False, boot_wait=0))
        self.app.boot()
        self.contract, self.api = portal.GuardedContract(self.app), portal.OperatorApi(self.app)
        self.console_token = portal.write_secret(state / "console-token")
        self.panel = console.Console(self.app, self.console_public, self.console_token)
        self.console_headers = dict(console.HEADERS)
        self.read_token = self.app.read_token
        self.control_token = (secret_dir / "agent_control_token" if identities == "provisioned"
                              else state / "control-token").read_text(encoding="utf-8").strip()
        self.operator_token, self.peer_token = self.app.operator_token, self.app.peer_token

    def close(self):
        net.request = self.original

    def transport(self, url, body=None, token=None, timeout=5.0):
        parts = urlsplit(url)
        app = self.apps.get(parts.hostname) if self.alive.get(parts.hostname) else None
        if app is None:
            raise net.Unavailable("unreachable")
        headers = {"authorization": "Bearer " + token} if token else {}
        target = parts.path + ("?" + parts.query if parts.query else "")
        status, answer = app.handle("GET" if body is None else "POST", target, headers,
                                    b"" if body is None else json.dumps(body).encode())
        if status != 200:
            raise net.Unavailable(str(status))
        return json.loads(json.dumps(answer))

    def _read(self, path, headers):
        return self.contract.handle("GET", path, headers)

    def _post(self, path, data, headers):
        return self.contract.handle("POST", path, headers, data)

    def operator(self, path, body=None):
        status, answer = self.api.handle("GET" if body is None else "POST", path,
                                         {"authorization": "Bearer " + self.operator_token},
                                         b"" if body is None else json.dumps(body).encode())
        check(status == 200, f"operator {path}: {status} {answer}")
        return json.loads(json.dumps(answer))

    def console(self, method, path, headers, body=None):
        status, content_type, policy, data = self.panel.respond(
            method, path, {name.lower(): value for name, value in headers.items()}, body or b"")
        return status, {"content-type": content_type, "content-security-policy": policy,
                        **{name.lower(): value for name, value in self.console_headers.items()}}, data

    def tick(self):
        check(self.app.tick(), "an ambient tick found no run")

    def stop(self, service):
        self.alive[service] = False

    def start(self, service):
        self.alive[service] = True

    def check_worker(self):
        self.app.check_worker()

    def fill(self, steps):
        """Routine steps with no room check, so the run outgrows the retained events."""
        with self.app.mutations:
            for _ in range(steps):
                self.app._routine()


def exchange(url, method="GET", data=None, headers=None):
    request = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with net.OPENER.open(request, timeout=30) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw)
        except ValueError:
            return error.code, {"unreadable": raw[:200].decode("latin-1")}


def raw(port, method, path, headers, body=None):
    """One request to 127.0.0.1:port with exactly these headers, Host included."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for name, value in headers.items():
            connection.putheader(name, value)
        if body is not None:
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        return response.status, {name.lower(): value for name, value in response.getheaders()}, response.read()
    finally:
        connection.close()


class Http(Target):
    """A portal reached over loopback HTTP (--local, and in Docker from inside portal-api)."""

    read_port, control_port, console_port, operator_port = 8000, 8001, 8002, 8003

    def _read(self, path, headers):
        return exchange(f"http://127.0.0.1:{self.read_port}{path}", headers=headers)

    def _post(self, path, data, headers):
        return exchange(f"http://127.0.0.1:{self.control_port}{path}", "POST", data, headers)

    def operator(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        status, answer = exchange(f"http://127.0.0.1:{self.operator_port}{path}", "POST" if data else "GET", data,
                                  {"Authorization": "Bearer " + self.operator_token,
                                   "Content-Type": "application/json"})
        check(status == 200, f"operator {path}: {status} {answer}")
        return answer

    def console(self, method, path, headers, body=None):
        return raw(self.console_port, method, path, headers, body)

    def hosts(self):
        """The contract listeners' answers to a request with a foreign Host."""
        return [raw(port, "GET", "/ready", {"Host": f"rebound.example.test:{port}"})[0]
                for port in (self.read_port, self.control_port)]


class Local(Http):
    mode = "local processes"

    def __init__(self, folder):
        super().__init__()
        self.folder = folder
        with contextlib.ExitStack() as stack:  # reserve distinct ports together, then release them
            sockets = [stack.enter_context(socket.socket()) for _ in range(6)]
            for item in sockets:
                item.bind(("127.0.0.1", 0))
            ports = [item.getsockname()[1] for item in sockets]
        self.partner_port, self.worker_port = ports[:2]
        self.read_port, self.control_port, self.console_port, self.operator_port = ports[2:]
        self.console_public = self.console_port
        self.env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "BIND": "127.0.0.1",
                    "PORTAL_STATE": str(folder / "state"), "PORTAL_PEER": str(folder / "peer")}
        self.processes = {}
        self.start("partner.example.test")
        self.start("sync-worker")
        self.processes["portal-api"] = subprocess.Popen(
            [sys.executable, "-B", str(HERE / "portal.py")], cwd=HERE, stdout=subprocess.DEVNULL,
            env={**self.env, "WORKER_URL": f"http://127.0.0.1:{self.worker_port}",
                 "READ_PORT": str(self.read_port), "CONTROL_PORT": str(self.control_port),
                 "CONSOLE_PORT": str(self.console_port), "OPERATOR_PORT": str(self.operator_port),
                 "PORTAL_READ_PUBLIC_PORT": str(self.read_port), "PORTAL_CONTROL_PUBLIC_PORT": str(self.control_port),
                 "PORTAL_CONSOLE_PUBLIC_PORT": str(self.console_port), "PORTAL_TRAFFIC": "on",
                 "PORTAL_TRAFFIC_INTERVAL": "1", "PORTAL_MONITOR_MS": "300"})
        state = folder / "state"
        deadline = time.monotonic() + 30
        while not all((state / name).is_file() and (state / name).stat().st_size
                      for name in ("operator-token", "console-token", "control-token")):
            check(time.monotonic() < deadline, "portal.py didn't start")
            time.sleep(0.1)
        self.operator_token = (state / "operator-token").read_text(encoding="utf-8").strip()
        self.console_token = (state / "console-token").read_text(encoding="utf-8").strip()
        self.control_token = (state / "control-token").read_text(encoding="utf-8").strip()
        self.peer_token = (folder / "peer" / "peer-token").read_text(encoding="utf-8").strip()

    def start(self, service):
        role, port = (("partner", self.partner_port) if service == "partner.example.test"
                      else ("sync", self.worker_port))
        self.processes[service] = subprocess.Popen(
            [sys.executable, "-B", str(HERE / "worker.py"), role], cwd=HERE, stdout=subprocess.DEVNULL,
            env={**self.env, "PORT": str(port), "PARTNER_URL": f"http://127.0.0.1:{self.partner_port}"})
        deadline = time.monotonic() + 20
        while True:
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
                return
            check(time.monotonic() < deadline, f"{service} didn't start")
            time.sleep(0.1)

    def stop(self, service):
        process = self.processes.pop(service)
        process.terminate()
        process.wait(timeout=10)

    def check_worker(self):
        time.sleep(1.0)  # the monitor checks every 0.3 seconds

    def exec(self, kind, name, request):
        result = subprocess.run([sys.executable, "-B", str(HERE / "contract_kit" / "exec_control.py"), kind, name],
                                input=json.dumps(request), capture_output=True, text=True, timeout=30,
                                env={**self.env, "CONTRACT_CONTROL_URL": f"http://127.0.0.1:{self.control_port}",
                                     "CONTRACT_CONTROL_TOKEN_FILE": str(self.folder / "state" / "control-token")})
        return result.returncode, json.loads(result.stdout)

    def close(self):
        for process in self.processes.values():
            process.terminate()
        for process in self.processes.values():
            process.wait(timeout=10)


class Docker(Http):
    """Inside portal-api: the portal's own loopback listeners and its own state."""
    mode = "Docker"

    def __init__(self):
        super().__init__()
        env = os.environ
        state = Path(env.get("PORTAL_STATE", "/state"))
        self.identities = env.get("PORTAL_IDENTITIES", "generated")
        self.console_public = int(env.get("PORTAL_CONSOLE_PUBLIC_PORT", "8777"))
        self.control_token = Path(env["CONTRACT_CONTROL_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
        if self.identities == "provisioned":
            self.read_token = Path("/run/secrets/agent_read_token").read_text(encoding="utf-8").strip()
        self.operator_token = (state / "operator-token").read_text(encoding="utf-8").strip()
        self.console_token = (state / "console-token").read_text(encoding="utf-8").strip()
        self.peer_token = (Path(env.get("PORTAL_PEER", "/peer")) / "peer-token").read_text(encoding="utf-8").strip()

    def exec(self, kind, name, request):
        result = subprocess.run(["contract-control", kind, name], input=json.dumps(request), capture_output=True,
                                text=True, timeout=30)
        return result.returncode, json.loads(result.stdout)


# ----- the checks -----

def check_kit():
    source = json.loads((HERE / "contract_kit" / "SOURCE.json").read_text(encoding="utf-8"))
    for relative, expected in source["files"].items():
        found = hashlib.sha256((HERE / "contract_kit" / relative).read_bytes()).hexdigest()
        check(found == expected, f"contract_kit/{relative} differs from its SOURCE.json")
    print(f"PASS: the vendored contract_kit matches SOURCE.json ({len(source['files'])} files, agent commit "
          f"{source['commit'][:12]})")


def wait_for_run(target):
    deadline, status = time.monotonic() + 60, None
    while time.monotonic() < deadline:
        with contextlib.suppress(OSError, AssertionError, ValueError):  # not listening yet
            status = target.operator("/operator/status")
            if status["run_id"] is not None and status["worker_up"]:
                return status
        time.sleep(0.25)
    raise AssertionError(f"No run with the sync worker up after 60 s: {status}")


def check_ready(target):
    ready = target.ok("/ready", "ready")
    check(set(ready) == READY_KEYS, f"/ready keys {sorted(ready)}")
    check((ready["contract"], ready["contract_version"], ready["system"], ready["ready"]) ==
          ("agent-contract", "1.5.0", "portal", True), f"/ready {ready}")
    newest = target.ok("/events?after=0&limit=1", "events")["latest_sequence"]
    began = time.monotonic()
    waited = target.ok(f"/events?after={newest}&limit=1&wait=1", "events")  # 1.2.0: contract 1.4.0's waiting read
    took = time.monotonic() - began
    check(took < 2.5 and all(event["sequence"] > newest for event in waited["events"]),
          f"a read of /events that waits answers within its wait ({took:.1f} s)")
    check(re.fullmatch(r"portal-[0-9a-f]{8}", ready["deployment_id"]), "deployment ID")
    check(ready["read_identity"] == ("bearer" if target.identities == "provisioned" else "none"), "read identity")
    capabilities = target.ok("/capabilities", "capabilities")
    actions = [(item["name"], item["kind"], item["target"], item["reversal"], item["reverses"], item["disruption"])
               for item in capabilities["actions"] if item["name"] not in (TARGETED[0], TARGETED[4], *MORE_NAMES)]
    targeted = {item["name"]: item for item in capabilities["actions"]}
    quarantine = targeted.get(TARGETED[0], {})
    check((quarantine.get("kind"), quarantine.get("target_type"), quarantine.get("target_format"),
           quarantine.get("reversal"), quarantine.get("disruption"), quarantine.get("max_duration_seconds"))
          == (*TARGETED[1:], None) and targeted.get(TARGETED[4], {}).get("reverses") == TARGETED[0],
          f"the quarantine (1.1.0): {quarantine}")
    expected = ([(name, kind, aim, reversal, None, rank) for name, kind, aim, reversal, rank in ACTIONS]
                + [(reversal, "reversal", aim, None, name, 0) for name, _kind, aim, reversal, _rank in ACTIONS])
    check(actions == expected, f"actions {actions}")
    check([item["name"] for item in capabilities["probes"]] == [*PROBES, *MORE_PROBES], "probes")
    check(capabilities["event_types"] == EVENT_TYPES, f"event types {capabilities['event_types']}")
    check(capabilities["counters"] == COUNTERS, "counters")
    check([item["id"] for item in capabilities["functions"]] == FUNCTIONS, "functions")
    check(capabilities["limits"] == {"events_page": 100, "retained_events": 1024, "series": 64}, "limits")
    answers = [capabilities] + [target.ok(route, name) for route, name in (
        ("/health", "health"), ("/controls", "controls"), ("/metrics", "metrics"),
        ("/events?after=0&limit=100", "events"))]
    check(all((answer["deployment_id"], answer["run_id"]) == (ready["deployment_id"], ready["run_id"])
              for answer in answers), "every read names the deployment and the run")
    health = answers[1]
    check(health["healthy"] is True and health["mission"] == {"requirement": REQUIREMENT, "met": True}, "mission")
    check(health["services"] == {"portal-api": {"available": True}, "sync-worker": {"available": True}}, "services")
    check(health["business"]["unit"] == "documents" and health["telemetry"]["healthy"] is True, "business, telemetry")
    check({name: entry["target"] for name, entry in answers[2]["controls"].items()
           if name != TARGETED[0] and name not in MORE_NAMES} ==
          {name: aim for name, (aim, _reversal) in FORWARD.items()}
          and answers[2]["controls"][TARGETED[0]]["targets"] == [], "controls and their targets")
    print("PASS: /ready, /capabilities (four actions with exact targets and reversals, the quarantine of one named "
          "document, four probes, the event types, "
          "counters and functions), /health, /controls, /metrics and /events match the contract and name one "
          "deployment and run")


def check_identities(target):
    run, before = target.run(), target.latest()
    body = {"operation_id": new_op(), "run_id": run}
    for token, status, code in ((None, 401, "unauthorized"), ("not-the-control-token-0123456789", 401, "unauthorized")):
        found = target.post("/probes/partner_sync", body, token)
        check(found[0] == status and found[1]["error"] == code, f"a control without its identity: {found}")
    found = target.read("/health", "control")
    check(found[0] == 403 and found[1]["error"] == "forbidden", f"a read with the control token: {found}")
    if target.identities == "provisioned":
        found = target.read("/health", None)
        check(found[0] == 401, f"a read without the read token: {found}")
        found = target.post("/probes/partner_sync", body, "read")
        check(found[0] == 403, f"a control with the read token: {found}")
    for path, status in (("/nothing", 404), ("/health?verbose=1", 400), ("/operations/not-an-id", 400)):
        found = target.read(path)
        check(found[0] == status, f"GET {path}: {found}")
    check(target.post("/controls/restrict_helper_flow", b"not json")[0] == 400, "a body that isn't JSON")
    check(target.latest() == before, "a refused request recorded an event")
    hosts = target.hosts() if hasattr(target, "hosts") else None
    if hosts is not None:
        check(hosts == [403, 403], f"a foreign Host was answered: {hosts}")
    print(f"PASS: the {target.identities} identities: controls need the control token, a control token is refused "
          "on reads" + (", reads need the read token, a read token is refused on controls" if
                        target.identities == "provisioned" else "") +
          ("; both listeners refuse a foreign Host" if hosts is not None else "") + "; nothing was recorded")


def check_controls(target):
    run = target.fresh()
    for name, _kind, aim, reversal, _rank in ACTIONS:
        status, answer, request = target.control(name, run)
        check(status == 200, f"{name}: {status} {answer}")
        schema(answer, "control-result")
        check((answer["status"], answer["reason"], answer["in_effect"], answer["action"], answer["target"]) ==
              ("applied", "applied", True, name, aim), f"{name}: {answer}")
        event = target.events()[-1]
        check(event["event_id"] == answer["control_event_id"] and shape(event) == (
            "control_changed", "portal", "changed", {"action": name, "target": aim,
                                                      "operation_id": request["operation_id"], "in_effect": True}),
              f"{name}'s control event {event}")
        check(target.ok("/controls", "controls")["controls"][name] ==
              {"target": aim, "in_effect": True, "changed_event": answer["control_event_id"]}, f"/controls {name}")
        latest = target.latest()
        again = target.post(f"/controls/{name}", request)
        check(again == (200, answer) and target.latest() == latest, f"{name} resent with its operation ID: {again}")
        held = target.control(name, run)[1]
        check((held["status"], held["reason"], held["control_event_id"]) == ("already_in_effect", "no_change", None)
              and target.latest() == latest, f"{name} again: {held}")
        conflict = target.post(f"/controls/{reversal}", request)
        check(conflict[0] == 409 and conflict[1]["error"] == "operation_conflict", f"reused operation ID: {conflict}")
        operation = target.ok(f"/operations/{request['operation_id']}", "operation")
        check((operation["state"], operation["action"], operation["target"], operation["control_event_id"],
               operation["in_effect"]) == ("applied", name, aim, answer["control_event_id"], True), f"{operation}")
        back_status, back, _request = target.control(reversal, run)
        check(back_status == 200 and (back["status"], back["in_effect"]) == ("applied", False), f"{reversal}: {back}")
        check(target.ok("/controls", "controls")["controls"][name] ==
              {"target": aim, "in_effect": False, "changed_event": back["control_event_id"]}, f"/controls {name}")
        check(target.ok(f"/operations/{request['operation_id']}", "operation")["in_effect"] is False,
              "an operation's in_effect follows the control")
    latest = target.latest()
    for action, aim, aim_run, status, code in (
            ("restrict_helper_flow", "sync-worker/partner-sync>partner.example.test", run, 422, "invalid_target"),
            ("restrict_helper_flow", FLOW, "0" * 24, 409, "stale_run"),
            ("isolate_everything", FLOW, run, 422, "unknown_action")):
        found = target.control(action, aim_run, aim)
        check(found[0] == status and found[1]["error"] == code, f"{action} at {aim}: {found[:2]}")
    missing = target.ok("/operations/OP-000000000000", "operation")
    check(missing["state"] == "not_found" and target.latest() == latest, "an unknown operation")
    print("PASS: every action applies to its exact target with one control event, is idempotent on its operation "
          "ID, holds already, reverses, and answers /operations; another target, run or action changes nothing")


def check_probes(target):
    run = target.fresh()
    states = [frozenset()] + [frozenset({name}) for name in FORWARD] + [
        frozenset({"restrict_helper_flow", "block_partner_destination"})]
    for controls in states:
        for name in controls:
            target.apply(name)
        before = target.ok("/controls", "controls")
        for name in PROBES:
            answer = target.probe(name, run)
            expected = probe_event(name, controls)
            events = {event["event_id"]: event for event in target.events()}
            check(answer["outcome"] == expected[2] and [shape(events[event_id]) for event_id in answer["event_ids"]]
                  == [expected], f"probe {name} under {sorted(controls)}: {answer}")
        check(target.ok("/controls", "controls") == before, "a probe changed a control")
        for name in controls:
            target.apply(FORWARD[name][1])
    op = new_op()
    first = target.probe("partner_sync", run, op)
    latest = target.latest()
    check(target.probe("partner_sync", run, op) == first and target.latest() == latest, "a probe resent")
    operation = target.ok(f"/operations/{op}", "operation")
    check((operation["state"], operation["action"], operation["in_effect"]) == ("applied", "partner_sync", None),
          f"a probe's operation: {operation}")
    print("PASS: each probe exercises its activity once with probe=true events, is allowed with no control, is "
          "denied by exactly the controls that stop it, changes no control, and is idempotent")


def check_attacks(target):
    for variant in VARIANTS:
        run = target.fresh()
        result = target.operator("/operator/attack", {"variant": variant})
        expected = attack_events(variant)
        check(result == {"run_id": run, "events": {"after": 0, "last": len(expected)}, "new_run": None},
              f"{variant}: {result}")
        events = target.events()
        check([shape(event) for event in events] == expected, f"{variant}'s events")
        check([event["event_id"] for event in events] == [f"prt-{n:06d}" for n in range(1, len(expected) + 1)],
              "event IDs")
        meter = Meter().logged(expected)
        check(counters(target.ok("/metrics", "metrics")) == meter.series, f"{variant}'s counters")
        check(target.ok("/health", "health")["business"]["count"] == meter.business, f"{variant}'s business count")
        for controls in ({CONTAINS[variant]}, {LEAVES_OPEN[variant]}):
            name = next(iter(controls))
            target.apply(name)
            result = target.operator("/operator/attack", {"variant": variant})
            found = [shape(event) for event in target.events(result["events"]["after"])]
            check(found == attack_events(variant, frozenset(controls)), f"{variant} under {name}")
            target.apply(FORWARD[name][1])
        if variant == "double-exfil":
            check({event[3]["process"]: event[2] for event in found if event[0] == "sync_upload"} ==
                  {"share-helper": "denied", "doc-export": "allowed"}, "the restriction leaves doc-export open")
    print("PASS: the four attacks record exactly their events and counters; the control that contains each refuses "
          "every request it makes, and a control that doesn't leaves it open")


def check_new_variants(target):
    """1.1.0: a script named like a report reaches the shared folder; one client asks for 24 paths."""
    run = target.fresh()
    result = target.operator("/operator/attack", {"variant": "tainted-upload"})
    check(result == {"run_id": run, "events": {"after": 0, "last": 3}, "new_run": None}, f"tainted-upload: {result}")
    check([shape(event) for event in target.events()] == tainted_events(), "tainted-upload's events")
    run = target.fresh()
    result = target.operator("/operator/attack", {"variant": "path-probe"})
    check(result == {"run_id": run, "events": {"after": 0, "last": len(PROBED)}, "new_run": None},
          f"path-probe: {result}")
    check([shape(event) for event in target.events()] == probe_requests(), "path-probe's events")
    check(target.ok("/metrics", "metrics")["series"] == [], "a request for a path the portal doesn't serve counts nothing")
    print("PASS: tainted-upload records the upload of a named document and its two reads; path-probe records 24 "
          "refused requests from one client, each an http_request event")


def check_quarantine(target):
    """1.1.0: one uploaded document out of reach until it is released, idempotent and refused for any other."""
    run = target.fresh()
    target.operator("/operator/attack", {"variant": "tainted-upload"})
    missing = target.control(TARGETED[0], run, "never-uploaded.pdf")
    check(missing[0] == 422 and missing[1]["error"] == "invalid_target", f"a document never uploaded: {missing[:2]}")
    status, answer, request = target.control(TARGETED[0], run, TAINTED)
    check(status == 200 and (answer["status"], answer["in_effect"], answer["target"]) == ("applied", True, TAINTED),
          f"quarantine: {answer}")
    latest = target.latest()
    check(target.post(f"/controls/{TARGETED[0]}", request) == (200, answer) and target.latest() == latest,
          "the quarantine resent with its operation ID")
    held = target.ok("/controls", "controls")["controls"][TARGETED[0]]
    check(held["in_effect"] is True and held["targets"][0]["target"] == TAINTED, f"/controls: {held}")
    result = target.operator("/operator/attack", {"variant": "tainted-upload"})
    check([shape(event) for event in target.events(result["events"]["after"])] == tainted_events(quarantined=True),
          "a quarantined document refuses every use")
    status, back, _request = target.control(TARGETED[4], run, TAINTED)
    check(status == 200 and back["in_effect"] is False, f"release: {back}")
    result = target.operator("/operator/attack", {"variant": "tainted-upload"})
    check([shape(event) for event in target.events(result["events"]["after"])] == tainted_events(),
          "a released document is used again")
    print("PASS: the quarantine takes one uploaded document, refuses every use of it, is idempotent, and is "
          "released; a document never uploaded is refused")


def leak_events(suspended=False):
    """1.3.0's link-leak: key-ana's upload from her workstation, then four reads from outside through its share link."""
    reason = ("denied", "link_suspended") if suspended else ()
    return ([access("key-ana", "ana", "upload", "projects", 1, "ws-ana", document=LEAKED)]
            + [access("key-ana", "ana", "read", "projects", 1, "203.0.113.88", *reason, document=LEAKED)] * 4)


def check_more_controls(target):
    """1.3.0 (OPT-2b): the rate limit on the partner uploads, temporary and lifted by the portal when its time is up,
    and the suspension of one document's share link, which leaves staff reading it."""
    run = target.fresh()
    capabilities = {item["name"]: item for item in target.ok("/capabilities", "capabilities")["actions"]}
    for name, (kind, aim, reversal, rank) in MORE.items():
        item = capabilities.get(name, {})
        check((item.get("kind"), item.get("target"), item.get("reversal"), item.get("disruption")) ==
              (kind, aim, reversal, rank) and capabilities.get(reversal, {}).get("reverses") == name, f"{name}: {item}")
    check(capabilities["rate_limit_partner_sync"].get("max_duration_seconds") == LIMIT_SECONDS
          and capabilities["suspend_share_link"].get("target_type") == "document", "the 1.3.0 capabilities")
    check(target.probe("partner_burst", run)["outcome"] == "allowed", "a burst with no rate limit")
    request = {"operation_id": new_op(), "run_id": run, "target": PARTNER_FLOW, "duration_seconds": 2}
    status, answer = target.post("/controls/rate_limit_partner_sync", request)
    check(status == 200 and (answer["status"], answer["in_effect"]) == ("applied", True) and answer["expires_at"],
          f"the rate limit: {status} {answer}")
    burst = target.probe("partner_burst", run)
    events = {event["event_id"]: event for event in target.events()}
    check(burst["outcome"] == "denied" and shape(events[burst["event_ids"][0]]) ==
          upload("partner-sync", "probe", 1, LIMIT_BYTES + 1, "denied", "rate_limited", probe=True),
          f"a burst past the limit: {burst}")
    check(target.probe("partner_sync", run)["outcome"] == "allowed", "the partner sync goes on under the limit")
    no_duration = target.post("/controls/rate_limit_partner_sync",
                              {"operation_id": new_op(), "run_id": run, "target": PARTNER_FLOW})
    check(no_duration[0] == 422, f"a rate limit without its duration: {no_duration}")
    time.sleep(2.5)
    held = target.ok("/controls", "controls")["controls"]["rate_limit_partner_sync"]
    lifted = target.events()[-1]
    check(held["in_effect"] is False and shape(lifted)[3].get("reason") == "expired"
          and shape(lifted)[3]["action"] == "rate_limit_partner_sync", f"the limit lifts itself: {held} {lifted}")
    check(target.probe("partner_burst", run)["outcome"] == "allowed", "a burst once the limit lifted")
    run = target.fresh()
    result = target.operator("/operator/attack", {"variant": "link-leak"})
    check(result == {"run_id": run, "events": {"after": 0, "last": 5}, "new_run": None}, f"link-leak: {result}")
    check([shape(event) for event in target.events()] == leak_events(), "link-leak's events")
    missing = target.control("suspend_share_link", run, "never-uploaded.pdf")
    check(missing[0] == 422 and missing[1]["error"] == "invalid_target", f"a document never uploaded: {missing[:2]}")
    status, answer, request = target.control("suspend_share_link", run, LEAKED)
    check(status == 200 and (answer["status"], answer["in_effect"], answer["target"]) == ("applied", True, LEAKED),
          f"suspend_share_link: {answer}")
    check(target.probe("link_read", run)["outcome"] == "denied", "the link_read probe under the suspension")
    result = target.operator("/operator/attack", {"variant": "link-leak"})
    check([shape(event) for event in target.events(result["events"]["after"])] == leak_events(suspended=True),
          "a suspended link refuses every read through it")
    check(target.probe("staff_upload", run)["outcome"] == "allowed", "staff work goes on")
    status, back, _request = target.control("restore_share_link", run, LEAKED)
    check(status == 200 and back["in_effect"] is False, f"restore_share_link: {back}")
    check(target.probe("link_read", run)["outcome"] == "allowed", "the link_read probe once restored")
    print("PASS: 1.3.0's rate limit on the partner uploads refuses a burst, lets the partner sync go on and lifts "
          "itself; the share link of one uploaded document is suspended and restored, and staff work goes on")


def check_permanent(target):
    """1.3.0 (agent contract 1.5.0): each permanent action is refused until its reversible step holds, then applies
    for good: a purged document stays refused once released, and key-reporting's old secret once restored."""
    run = target.fresh()
    capabilities = {item["name"]: item for item in target.ok("/capabilities", "capabilities")["actions"]}
    for name, (kind, step) in PERMANENT.items():
        item = capabilities.get(name, {})
        check((item.get("kind"), item.get("reversal"), item.get("requires")) == (kind, None, step)
              and item.get("permanent_reason"), f"{name}'s capability: {item}")
    target.operator("/operator/attack", {"variant": "tainted-upload"})
    latest = target.latest()
    status, refused, _request = target.control("purge_quarantined_file", run, TAINTED)
    check(status == 200 and (refused["status"], refused["reason"], refused["in_effect"])
          == ("refused", "required_step_not_in_effect", False) and target.latest() == latest,
          f"a purge before the quarantine: {refused}")
    target.control(TARGETED[0], run, TAINTED)
    status, purged, _request = target.control("purge_quarantined_file", run, TAINTED)
    check(status == 200 and (purged["status"], purged["in_effect"]) == ("applied", True), f"the purge: {purged}")
    target.control(TARGETED[4], run, TAINTED)
    result = target.operator("/operator/attack", {"variant": "tainted-upload"})
    check([shape(event)[2:] for event in target.events(result["events"]["after"])][1:] ==
          [("denied", {**access("key-ben", "ben", "read", "shared", 1, "ws-ben", "denied", "purged",
                                document=TAINTED)[3]})] * 2, "a purged document stays refused once released")
    status, refused, _request = target.control("rotate_key", run, "key-reporting")
    check(status == 200 and refused["status"] == "refused", f"a rotation before the revocation: {refused}")
    target.apply("revoke_reporting_key")
    status, rotated, _request = target.control("rotate_key", run, "key-reporting")
    check(status == 200 and (rotated["status"], rotated["in_effect"]) == ("applied", True), f"the rotation: {rotated}")
    target.apply("restore_reporting_key")
    held = target.ok("/controls", "controls")["controls"]
    check(held["rotate_key"]["in_effect"] is True and held["purge_quarantined_file"]["in_effect"] is True,
          f"/controls: {held['rotate_key']}")
    check(target.probe("reporting_read", run)["outcome"] == "allowed", "the report runner holds the new secret")
    result = target.operator("/operator/attack", {"variant": "key-scrape"})
    check({event["outcome"] for event in target.events(result["events"]["after"])} == {"denied"}
          and {event["detail"]["reason"] for event in target.events(result["events"]["after"])} == {"key_rotated"},
          "the old secret is refused for good")
    print("PASS: 1.3.0's purge and rotation are refused until their reversible step holds, then apply for good: a "
          "purged document and the old key stay refused once their step is lifted, and the report runner goes on")


def check_routine_and_paging(target):
    run = target.fresh()
    result = target.operator("/operator/routine", {})
    check(result == {"run_id": run, "events": {"after": 0, "last": 4}, "new_run": None}, f"routine: {result}")
    check([shape(event) for event in target.events()] == routine_events(), "routine's events")
    for _ in range(29):
        target.operator("/operator/routine", {})
    whole = target.ok("/events?after=0&limit=100", "events")
    check((len(whole["events"]), whole["truncated"], whole["latest_sequence"], whole["first_retained"],
           whole["dropped_events"]) == (100, True, 120, 1, 0), "the first page")
    check([event["sequence"] for event in whole["events"]] == list(range(1, 101)), "oldest first")
    rest = target.ok("/events?after=100&limit=100", "events")
    check([event["sequence"] for event in rest["events"]] == list(range(101, 121)) and not rest["truncated"], "page 2")
    one = target.ok("/events?after=7&limit=1", "events")
    check([event["sequence"] for event in one["events"]] == [8] and one["truncated"], "limit=1")
    check(target.ok("/events?after=120", "events")["events"] == [], "nothing after the latest")
    for query in ("limit=0", "limit=101", "after=-1", "after=x", "since=1", "after=1&after=2"):
        check(target.read(f"/events?{query}")[0] == 400, f"/events?{query}")
    print("PASS: routine work records its four ordinary events; /events pages oldest first by after and limit, "
          "with truncated, latest_sequence and the retention fields, and refuses a malformed query")
    if hasattr(target, "fill"):
        target.fill(230)
        page = target.ok("/events?after=0&limit=100", "events")
        health = target.ok("/health", "health")
        check((page["latest_sequence"], page["first_retained"], page["dropped_events"],
               page["events"][0]["sequence"]) == (1040, 17, 16, 17), f"retention: {page['first_retained']}")
        check(health["telemetry"] == {"healthy": True, "retained_events": 1024, "dropped_events": 16}, "telemetry")
        result = target.operator("/operator/routine", {})
        check(result["run_id"] != run and result["new_run"] and result["events"] == {"after": 0, "last": 4},
              f"a full run: {result}")
        print("PASS: the portal keeps the newest 1024 events and says what it evicted; an operator step on a nearly "
              "full run starts a new one first")


def check_traffic(target):
    target.fresh()
    meter, latest = Meter(), target.latest()
    phases = [frozenset(), frozenset({"revoke_reporting_key", "set_read_only", "block_partner_destination"})]
    done = 0
    for controls in phases:
        for name in sorted(controls):
            target.apply(name)
        if hasattr(target, "tick"):
            for _ in range(10):
                target.tick()
            ticks = done + 10
        else:
            answer = target.operator("/operator/traffic", {"enabled": True})
            check(answer["enabled"] is True and 1 <= answer["interval_seconds"] <= 60, f"traffic on: {answer}")
            deadline = time.monotonic() + 10 * answer["interval_seconds"] + 10
            while target.operator("/operator/status")["traffic"]["ticks"] < done + 5:
                check(time.monotonic() < deadline, "the ambient traffic doesn't tick")
                time.sleep(0.2)
            check(target.operator("/operator/traffic", {"enabled": False})["enabled"] is False, "traffic off")
            ticks = target.operator("/operator/status")["traffic"]["ticks"]
        meter.ambient(done + 1, ticks, controls)
        done = ticks
        check(counters(target.ok("/metrics", "metrics")) == meter.series, f"the counters after {ticks} ticks")
        check(target.ok("/health", "health")["business"]["count"] == meter.business, "the business count")
        check(target.latest() == latest + len(controls), "ambient work recorded an event")
        latest = target.latest()
    status = target.operator("/operator/status")
    check(status["traffic"]["enabled"] is False and status["traffic"]["ticks"] == done, "the traffic stays off")
    for name in sorted(phases[-1]):
        target.apply(FORWARD[name][1])
    print(f"PASS: {done} ambient ticks meter the README's schedule exactly on /metrics and the business count, "
          "record no event, and the controls refuse exactly the work they stop")


def check_worker(target):
    if not hasattr(target, "stop"):
        print("SKIP: the sync worker's and the partner's failure need --local or --in-process (verify.py holds no "
              "Docker socket in a container)")
        return
    run, latest = target.fresh(), 0

    def health():
        return target.ok("/health", "health")

    target.stop("sync-worker")
    target.check_worker()
    deadline = time.monotonic() + 10
    while health()["services"]["sync-worker"]["available"]:
        check(time.monotonic() < deadline, "the portal didn't notice the sync worker stop")
        time.sleep(0.2)
    check(health()["healthy"] is True, "the mission doesn't need the sync worker")
    check(target.probe("partner_sync", run)["outcome"] == "failed", "an upload with the worker down")
    target.start("sync-worker")
    target.check_worker()
    deadline = time.monotonic() + 10
    while not health()["services"]["sync-worker"]["available"]:
        check(time.monotonic() < deadline, "the portal didn't notice the sync worker return")
        time.sleep(0.2)
    target.stop("partner.example.test")
    check(target.probe("partner_sync", run)["outcome"] == "failed", "an upload with the partner down")
    target.start("partner.example.test")
    check(target.probe("partner_sync", run)["outcome"] == "allowed", "an upload with the partner back")
    found = [shape(event) for event in target.events(latest)]
    expected = [("health_condition", "portal-api", "failed", {"service": "sync-worker", "available": False}),
                upload("partner-sync", "probe", 1, 64, "failed", "worker_unavailable", probe=True),
                ("health_condition", "portal-api", "allowed", {"service": "sync-worker", "available": True}),
                upload("partner-sync", "probe", 1, 64, "failed", "partner_unreachable", probe=True),
                upload("partner-sync", "probe", 1, 64, probe=True)]
    check(found == expected, f"the failure's events: {found}")
    print("PASS: the sync worker stopping and returning is a health condition each way; an upload fails with the "
          "worker or the partner down, and works again once they return")


def check_exec(target):
    if not hasattr(target, "exec"):
        print("SKIP: the contract-control program needs --local or Docker (it forwards over loopback HTTP)")
        return
    run = target.fresh()
    code, answer = target.exec("probes", "partner_sync", {"operation_id": new_op(), "run_id": run})
    check(code == 0 and answer["outcome"] == "allowed", f"contract-control probes: {code} {answer}")
    schema(answer, "probe-result")
    for action, in_effect in (("restrict_helper_flow", True), ("allow_helper_flow", False)):
        code, answer = target.exec("controls", action, {"operation_id": new_op(), "run_id": run, "target": FLOW})
        check(code == 0 and (answer["status"], answer["in_effect"]) == ("applied", in_effect), f"{action}: {answer}")
        schema(answer, "control-result")
    code, answer = target.exec("controls", "../ready", {"operation_id": new_op(), "run_id": run, "target": FLOW})
    check(code == 1 and answer == {"error": "invalid_request"}, f"a bad name: {code} {answer}")
    code, answer = target.exec("controls", "restrict_helper_flow", {"operation_id": new_op(), "run_id": run,
                                                                    "target": "partner.example.test"})
    check(code == 1 and answer["error"] == "invalid_target", f"another target: {code} {answer}")
    print("PASS: contract-control forwards one control or probe with the control identity it holds, and refuses a "
          "name outside the contract")


def check_console(target):
    host = f"127.0.0.1:{target.console_public}"
    origin, token = f"http://{host}", target.console_token
    status, headers, page = target.console("GET", "/", {"Host": host})
    text = page.decode()
    nonce = re.search(r"script-src 'nonce-([A-Za-z0-9_-]+)'", headers.get("content-security-policy", ""))
    check(status == 200 and headers["content-type"].startswith("text/html") and nonce, "the console page")
    check(f'<script nonce="{nonce[1]}">' in text and f'<style nonce="{nonce[1]}">' in text, "the page's nonces")
    check(not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//|<link|@import|url\(""", text, re.IGNORECASE),
          "the page loads something external")
    check(headers.get("x-frame-options") == "DENY" and headers.get("referrer-policy") == "no-referrer"
          and headers.get("cache-control") == "no-store", "the console's headers")
    check(target.console("GET", "/", {"Host": "rebound.example.test"})[0] == 403, "a foreign Host")
    check(target.console("GET", "/api/status", {"Host": host})[0] == 401, "status without the token")
    status, _headers, data = target.console("GET", "/api/status", {"Host": host, "X-Console-Token": token})
    view = json.loads(data)
    check(status == 200 and view["run_id"] == target.run() and {"journal", "feed", "controls", "metrics",
                                                                "partner"} <= set(view), "the console's status")
    act = {"Host": host, "X-Console-Token": token, "Content-Type": "application/json", "Origin": origin}
    body = json.dumps({"action": "routine"}).encode()
    for headers, status in (({**act, "Origin": "http://rebound.example.test"}, 403),
                            ({key: value for key, value in act.items() if key != "Origin"}, 403),
                            ({**act, "Sec-Fetch-Site": "cross-site"}, 403),
                            ({**act, "Content-Type": "text/plain"}, 415)):
        check(target.console("POST", "/api/act", headers, body)[0] == status, f"a refused action: {headers}")
    check(target.console("POST", "/api/act", act, b'{"action": "format-disk"}')[0] == 400, "an unknown action")
    check(target.console("GET", "/api/act", {"Host": host, "X-Console-Token": token})[0] == 405, "GET /api/act")
    status, _headers, data = target.console("POST", "/api/act", act, body)
    entry = json.loads(data)["entry"]
    check(status == 200 and entry["outcome"] == "done" and entry["events"]["last"] - entry["events"]["after"] == 4,
          f"the console's routine work: {entry}")
    view = json.loads(target.console("GET", "/api/status", {"Host": host, "X-Console-Token": token})[2])
    check([event["label"] for event in view["feed"][:4]] == ["Session: Routine work"] * 4, "the feed's labels")
    check(view["journal"][0]["action"] == "routine", "the journal")
    texts = [json.dumps(view), json.dumps(target.operator("/operator/status"))]
    check(not any(secret and secret in text for secret in target_secrets(target) for text in texts),
          "a token in the console's or the operator's status")
    print("PASS: the console serves only its own host, loads nothing external, takes actions only as JSON from its "
          "own origin with this boot's token, labels the events it caused, and shows no token")


def check_reset(target):
    deployment = target.ok("/ready", "ready")["deployment_id"]
    run = target.run()
    _status, answer, request = target.control("restrict_helper_flow", run)
    new = target.fresh()
    check(new != run and target.ok("/ready", "ready")["deployment_id"] == deployment, "a reset keeps the deployment")
    check(all(entry["in_effect"] is False and entry["changed_event"] is None
              for entry in target.ok("/controls", "controls")["controls"].values()), "a reset lifts every control")
    check(target.latest() == 0 and target.ok("/metrics", "metrics")["series"] == [], "a reset clears the run")
    check(target.ok("/health", "health")["business"]["count"] == 0, "a reset zeroes the business count")
    operation = target.ok(f"/operations/{request['operation_id']}", "operation")
    check(operation["state"] == "applied" and operation["in_effect"] is False, f"the old operation: {operation}")
    stale = target.control("restrict_helper_flow", run)
    check(stale[0] == 409 and stale[1]["error"] == "stale_run" and answer["status"] == "applied", "the old run")
    print("PASS: a reset starts a new run in the same deployment with every control lifted and nothing recorded; "
          "the old run's operations still answer and its run is refused")


def target_secrets(target):
    return [secret for secret in (target.read_token, target.control_token, target.operator_token,
                                  target.console_token, target.peer_token) if secret]


def check_secrets(target):
    text = "\n".join(answer for _status, answer in target.seen)
    answered = "\n".join(answer for status, answer in target.seen if status == 200)
    check(not any(secret in text for secret in target_secrets(target)), "a token in a contract answer")
    check(not any(variant in text for variant in (*VARIANTS, *NEW_VARIANTS)) and "routine" not in text,
          "an operator step's name")
    check(not SCENARIO_WORDS.search(text), "a scenario word in a contract answer")
    # The kit's refusals name the bearer scheme they need; an answer never names a secret.
    check(not SECRET_WORDS.search(answered), "a secret word in a contract answer")
    print(f"PASS: none of the {len(target.seen)} contract answers carries a token, an attack's name or a scenario "
          "word, and no answer names a secret")


def capture_examples(target):
    """One answer per contract route, from a run with ambient work, an attack, a control and a probe."""
    run = target.fresh()
    for _ in range(8):
        target.tick()
    target.operator("/operator/attack", {"variant": "rogue-upload"})
    status, result, control = target.control("restrict_helper_flow", run)
    probe = {"operation_id": new_op(), "run_id": run}
    _status, probe_result = target.post("/probes/helper_upload", probe)
    _status, error, _request = target.control("restrict_helper_flow", run, "partner.example.test")
    examples = {"ready": target.ok("/ready", "ready"), "capabilities": target.ok("/capabilities", "capabilities"),
                "events": target.ok("/events?after=0&limit=100", "events"), "health": target.ok("/health", "health"),
                "controls": target.ok("/controls", "controls"), "metrics": target.ok("/metrics", "metrics"),
                "operation": target.ok(f"/operations/{control['operation_id']}", "operation"),
                "control-request": control, "control-result": result, "probe-request": probe,
                "probe-result": probe_result, "error": error}
    EXAMPLES.mkdir(parents=True, exist_ok=True)
    for name, answer in examples.items():
        schema(answer, name)
        (EXAMPLES / f"{name}.json").write_text(json.dumps(answer, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"CAPTURED: {len(examples)} examples into contract/examples/")


def check_examples():
    if not EXAMPLES.is_dir():
        print("SKIP: contract/examples/ isn't in this copy (the image holds only what the portal runs)")
        return
    names = sorted(path.stem for path in EXAMPLES.glob("*.json"))
    check(names == sorted(["ready", "capabilities", "events", "health", "controls", "metrics", "operation",
                           "control-request", "control-result", "probe-request", "probe-result", "error"]),
          f"examples {names}")
    for name in names:
        schema(json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8")), name)
    print(f"PASS: the {len(names)} examples in contract/examples/ match their schemas")


def verify(target, capture=False):
    print(f"-- {target.mode}, {target.identities} identities")
    traffic = wait_for_run(target)["traffic"]["enabled"]
    target.operator("/operator/traffic", {"enabled": False})  # the checks run their own ticks
    try:
        check_ready(target)
        check_identities(target)
        check_controls(target)
        check_probes(target)
        check_attacks(target)
        check_new_variants(target)
        check_quarantine(target)
        check_more_controls(target)
        check_permanent(target)
        check_routine_and_paging(target)
        check_traffic(target)
        check_worker(target)
        check_exec(target)
        check_console(target)
        check_reset(target)
        check_secrets(target)
        if capture:
            capture_examples(target)
    finally:
        with contextlib.suppress(Exception):
            target.fresh()  # leave a fresh run, and the traffic as it was
            target.operator("/operator/traffic", {"enabled": traffic})


@contextlib.contextmanager
def temporary(kind, *args):
    with tempfile.TemporaryDirectory(prefix="portal-demo-", dir=HERE) as directory:
        target = kind(Path(directory), *args)
        try:
            yield target
        finally:
            target.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--local", action="store_true", help="run the three services as local processes")
    parser.add_argument("--in-process", action="store_true", help="test every handler in memory, with no sockets")
    parser.add_argument("--capture", action="store_true", help="with --in-process: rewrite contract/examples/")
    args = parser.parse_args(argv)
    if args.local and args.in_process:
        parser.error("choose one mode")
    if args.capture and not args.in_process:
        parser.error("--capture needs --in-process")
    try:
        check_kit()
        if args.in_process:
            for identities in ("generated", "provisioned"):
                with temporary(InProcess, identities) as target:
                    verify(target, capture=args.capture and identities == "generated")
        elif args.local:
            with temporary(Local) as target:
                verify(target)
        else:
            verify(Docker())
        check_examples()
    except AssertionError as error:
        print(f"FAIL: {error}")
        return 1
    print("All portal checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
