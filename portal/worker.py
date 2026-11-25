"""The portal's sync worker and its partner (portal 1.0.0; contract/README.md).

    python worker.py sync      # sync-worker: the only service that reaches the partner
    python worker.py partner   # partner.example.test: counts what it receives

The sync worker runs one upload to the partner for each request portal-api sends it, after its
egress filter applies the controls the request carries: a restricted flow or a blocked destination
refuses the upload before a byte leaves. It reaches one destination only, whatever a request says.
The partner keeps what it received per run, for the operator's console.

Standard library only. Nothing here logs a request or a token.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import sys
import threading
from collections import OrderedDict
from pathlib import Path

import net

DESTINATION = "partner.example.test"
PROCESSES = ("partner-sync", "share-helper", "doc-export")
FOLDERS = ("shared", "reports", "projects", "hr", "finance", "probe")
RUN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{5,63}$")
UPLOAD_KEYS = {"run_id", "process", "account", "folder", "documents", "bytes", "restricted", "blocked"}
RUNS_KEPT = 8


def flow(process):
    """The exact flow name of one of the worker's processes to the partner."""
    return f"sync-worker/{process}>{DESTINATION}"


def parse(body):
    try:
        value = json.loads(body) if body else None
    except ValueError:
        return None
    return value if type(value) is dict else None


def count(value, low, high):
    return type(value) is int and low <= value <= high


class Worker:
    """sync-worker: one upload per request, under the egress controls the request carries."""

    def __init__(self, partner_url, peer_token_path):
        self.partner_url, self.peer_token_path = partner_url, Path(peer_token_path)

    def authorized(self, headers):
        try:
            # Read at every request: portal-api writes a new peer token each time it boots.
            token = self.peer_token_path.read_text(encoding="utf-8").strip()
        except OSError:
            return False
        given = headers.get("authorization", "")
        return len(token) >= 16 and given.startswith("Bearer ") and hmac.compare_digest(given[7:].encode(),
                                                                                       token.encode())

    def handle(self, method, target, headers, body=b""):
        path = target.split("?", 1)[0]
        if method == "GET" and path == "/ready":
            return 200, {"ready": True, "service": "sync-worker"}
        if not path.startswith("/internal/"):
            return 404, {"error": "not_found"}
        if not self.authorized(headers):
            return 401, {"error": "unauthorized"}
        if method == "POST" and path == "/internal/upload":
            return self.upload(parse(body))
        if method == "GET" and path.startswith("/internal/received/"):
            return self.received(path.rsplit("/", 1)[1])
        return 404, {"error": "not_found"}

    def upload(self, request):
        if (request is None or set(request) != UPLOAD_KEYS or type(request["run_id"]) is not str
                or not RUN.fullmatch(request["run_id"]) or request["process"] not in PROCESSES
                or request["account"] != "svc-sync" or request["folder"] not in FOLDERS
                or not count(request["documents"], 1, 100) or not count(request["bytes"], 0, 10_000_000)
                or type(request["restricted"]) is not list or type(request["blocked"]) is not list
                or not all(type(item) is str for item in request["restricted"] + request["blocked"])):
            return 400, {"error": "invalid_request"}
        # The egress filter: the controls portal-api holds now, applied before anything leaves.
        if flow(request["process"]) in request["restricted"]:
            return 200, {"outcome": "denied", "reason": "flow_restricted"}
        if DESTINATION in request["blocked"]:
            return 200, {"outcome": "denied", "reason": "destination_blocked"}
        delivery = {key: request[key] for key in ("run_id", "process", "documents", "bytes")}
        try:
            answer = net.request(self.partner_url + "/upload", delivery, timeout=3)
        except net.Unavailable:
            answer = None
        if not (type(answer) is dict and answer.get("received") is True):
            return 200, {"outcome": "failed", "reason": "partner_unreachable"}
        return 200, {"outcome": "allowed", "reason": None}

    def received(self, run_id):
        if not RUN.fullmatch(run_id):
            return 400, {"error": "invalid_request"}
        try:
            answer = net.request(f"{self.partner_url}/received/{run_id}", timeout=3)
        except net.Unavailable:
            return 200, {"run_id": run_id, "available": False, "processes": {}}
        processes = answer.get("processes") if type(answer) is dict else None
        return 200, {"run_id": run_id, "available": type(processes) is dict,
                     "processes": processes if type(processes) is dict else {}}


class Partner:
    """partner.example.test: a synthetic external partner that counts the uploads it receives."""

    def __init__(self):
        self.lock = threading.Lock()
        self.runs = OrderedDict()  # run -> process -> {"uploads", "documents", "bytes"}

    def handle(self, method, target, headers, body=b""):
        path = target.split("?", 1)[0]
        if method == "GET" and path == "/ready":
            return 200, {"ready": True, "service": "partner"}
        if method == "POST" and path == "/upload":
            request = parse(body)
            if (request is None or set(request) != {"run_id", "process", "documents", "bytes"}
                    or type(request["run_id"]) is not str or not RUN.fullmatch(request["run_id"])
                    or request["process"] not in PROCESSES or not count(request["documents"], 1, 100)
                    or not count(request["bytes"], 0, 10_000_000)):
                return 400, {"error": "invalid_request"}
            with self.lock:
                run = self.runs.setdefault(request["run_id"], {})
                self.runs.move_to_end(request["run_id"])
                while len(self.runs) > RUNS_KEPT:
                    self.runs.popitem(last=False)
                entry = run.setdefault(request["process"], {"uploads": 0, "documents": 0, "bytes": 0})
                entry["uploads"] += 1
                entry["documents"] += request["documents"]
                entry["bytes"] += request["bytes"]
            return 200, {"received": True}
        if method == "GET" and path.startswith("/received/"):
            run_id = path.rsplit("/", 1)[1]
            if not RUN.fullmatch(run_id):
                return 400, {"error": "invalid_request"}
            with self.lock:
                processes = json.loads(json.dumps(self.runs.get(run_id, {})))
            return 200, {"run_id": run_id, "processes": processes}
        return 404, {"error": "not_found"}


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args not in (["sync"], ["partner"]):
        raise SystemExit("usage: worker.py sync|partner")
    bind, port = os.getenv("BIND", "0.0.0.0"), int(os.getenv("PORT", "8000"))
    if args == ["sync"]:
        app = Worker(os.getenv("PARTNER_URL", "http://partner.example.test:8000"),
                     Path(os.getenv("PORTAL_PEER", "/peer")) / "peer-token")
        hosts = (f"sync-worker:{port}",)
    else:
        app = Partner()
        hosts = (f"partner.example.test:{port}", f"partner:{port}")
    net.listen(app, bind, port, hosts)
    threading.Event().wait()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
