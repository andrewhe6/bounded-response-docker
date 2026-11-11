"""Validate the G1/G2/G4 proposal on a temporary copy of this branch's lab files.

1. Copies service.py, demo.py and verify.py to a temporary directory. If verify.py
   lacks the separate --local fix (warehouse-v1.0.1), adds that one line to the copy only.
2. Runs verify.py --in-process and --local there: backward compatibility, plus the
   assertions the proposal adds.
3. Runs the services as loopback child processes and checks that each proposed
   observation closes its contract gap:
   - G1: a restarted peer appears in /ready.
   - G2: control and step responses carry the range of events they produced.
   - G4: rejections carry machine-readable codes, including across a peer chain.

No Docker, no image build, no host network change. The services generate a throwaway
credential in the temporary directory; it is used only by this script and never printed.

Usage (from warehouse/):  py -3.14 -B proposals\\lab-gaps-g1-g2-g4\\validate.py
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]  # the warehouse/ folder, which holds the lab files
OUTPUT = HERE / "validation_output.txt"
LAB_FILES = ("service.py", "demo.py", "verify.py")
NAMES = ("orders", "workstation", "gateway", "external")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
# The separate warehouse-v1.0.1 fix: verify.py --local must hand the local peer URLs to its own process.
LOCAL_FIX_ANCHOR = '                          DEMO_CONTROL_URL=f"http://127.0.0.1:{ports[4]}")\n'
LOCAL_FIX_LINE = ('        os.environ.update({name.upper() + "_URL": env[name.upper() + "_URL"]'
                  ' for name in names})\n')
LOG: list[str] = []


def say(line: str) -> None:
    print(line)
    LOG.append(line)


def write_output() -> None:
    OUTPUT.write_text("\n".join(LOG) + "\n", encoding="utf-8", newline="\n")


def check(condition: bool, message: str, observed=None) -> None:
    if not condition:
        say(f"FAIL: {message} (observed {observed!r})")
        write_output()
        raise SystemExit(1)
    say(f"PASS: {message}")


def lab_copy(root: Path) -> Path:
    lab = root / "lab"
    lab.mkdir()
    for name in LAB_FILES:
        shutil.copyfile(REPO / name, lab / name)
    verify = lab / "verify.py"
    text = verify.read_text(encoding="utf-8")
    if LOCAL_FIX_LINE in text:
        say("PASS: this branch's verify.py already has the --local fix")
    else:
        check(text.count(LOCAL_FIX_ANCHOR) == 1, "the --local fix's anchor line is present once")
        verify.write_text(text.replace(LOCAL_FIX_ANCHOR, LOCAL_FIX_ANCHOR + LOCAL_FIX_LINE),
                          encoding="utf-8", newline="\n")
        say("PASS: added the separate --local fix (warehouse-v1.0.1) to the temporary copy only")
    return lab


class Services:
    """The four services as loopback child processes, restartable one at a time."""

    def __init__(self, lab: Path, state: Path) -> None:
        with contextlib.ExitStack() as stack:
            sockets = [stack.enter_context(socket.socket()) for _ in range(5)]
            for item in sockets:
                item.bind(("127.0.0.1", 0))
            ports = [item.getsockname()[1] for item in sockets]
        self.lab, self.ports, self.control_port = lab, dict(zip(NAMES, ports)), ports[4]
        self.token_path = state / "control-token"
        self.env = {**os.environ, "TOKEN_PATH": str(self.token_path), "BIND": "127.0.0.1",
                    "CONTROL_PORT": str(self.control_port), "PYTHONDONTWRITEBYTECODE": "1",
                    **{name.upper() + "_URL": f"http://127.0.0.1:{port}" for name, port in self.ports.items()}}
        self.processes: dict[str, subprocess.Popen] = {}

    def start(self, name: str) -> None:
        self.processes[name] = subprocess.Popen(
            [sys.executable, "-B", str(self.lab / "service.py")],
            env={**self.env, "ROLE": name, "PORT": str(self.ports[name])},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.get(name, "/ready")[0] is not None:
                return
            time.sleep(0.1)
        raise SystemExit(f"{name} did not start")

    def stop(self, name: str) -> None:
        process = self.processes.pop(name)
        process.terminate()
        process.wait(timeout=10)

    def restart(self, name: str) -> None:
        self.stop(name)
        self.start(name)

    def close(self) -> None:
        for name in list(self.processes):
            self.stop(name)

    def get(self, name: str, path: str):
        return self._send(f"http://127.0.0.1:{self.ports[name]}{path}", None, None)

    def post(self, path: str, body: dict, credential: bool = True):
        header = "Bearer " + self.token_path.read_text(encoding="utf-8").strip() if credential else None
        return self._send(f"http://127.0.0.1:{self.control_port}{path}", body, header)

    @staticmethod
    def _send(url: str, body, header):
        headers = {"Content-Type": "application/json"}
        if header:
            headers["Authorization"] = header
        data = None if body is None else json.dumps(body).encode()
        try:
            with OPENER.open(urllib.request.Request(url, data=data, headers=headers), timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")
        except OSError:
            return None, {}


def targeted_checks(services: Services) -> None:
    for name in NAMES:  # orders first: it writes the throwaway credential at boot
        services.start(name)
    status, reset = services.post("/operator/reset", {"run_id": None})
    run = reset["run_id"]
    status, ready = services.get("orders", "/ready")
    check(status == 200 and ready["peers"] == dict.fromkeys(NAMES[1:], run),
          "G1 /ready reports every peer bound to the current run", ready)
    services.post("/operator/step", {"run_id": run, "activity": "helper"})

    cursor = services.get("orders", "/events?limit=1")[1]["latest_sequence"]
    status, control = services.post("/control", {"run_id": run, "action": "block_one_destination",
                                                 "target": "archive.example.test"})
    events = services.get("orders", f"/events?limit=100&after={cursor}&run_id={run}")[1]["events"]
    check(control["event_sequence"] == {"after": cursor, "last": cursor + 1}
          and [e["event_type"] for e in events] == ["control_changed"],
          "G2 /control returns the exact range of the events it produced", control.get("event_sequence"))
    cursor += 1
    status, step = services.post("/operator/step", {"run_id": run, "activity": "helper"})
    latest = services.get("orders", "/events?limit=1")[1]["latest_sequence"]
    check(step["requests"] == ["denied"] and step["event_sequence"] == {"after": cursor, "last": latest},
          "G2 /operator/step returns the exact range of the probe's events", step.get("event_sequence"))

    for body, credential, expected in (
            ({"run_id": "0" * 24, "action": "block_one_destination", "target": "archive.example.test"},
             True, (409, "run_stale")),
            ({"run_id": run, "action": "block_one_destination", "target": "other.example.test"},
             True, (400, "target_out_of_scope")),
            ({"run_id": run, "action": "block_all", "target": "archive.example.test"},
             True, (400, "unsupported_action")),
            ({"run_id": run, "action": "block_one_destination", "target": "archive.example.test"},
             False, (401, "unauthorized"))):
        status, error = services.post("/control", body, credential)
        check((status, error.get("code")) == expected, f"G4 /control rejection carries code {expected[1]}",
              (status, error))
    status, error = services.get("orders", "/events?run_id=" + "0" * 24)
    check((status, error.get("code")) == (409, "run_changed"), "G4 stale event read carries code run_changed",
          (status, error))

    services.restart("external")
    status, ready = services.get("orders", "/ready")
    check(status == 200 and ready["peers"]["external"] is None and ready["peers"]["gateway"] == run,
          "G1 a restarted receiver is visible in /ready", ready)

    services.restart("gateway")
    status, ready = services.get("orders", "/ready")
    check(ready["peers"]["gateway"] is None, "G1 a restarted gateway is visible in /ready", ready)
    status, error = services.post("/operator/step", {"run_id": run, "activity": "helper"})
    check((status, error.get("code"), error.get("peer"), error.get("cause"))
          == (409, "peer_rejected", "gateway", "run_stale"),
          "G4 a probe rejected deep in the chain names the gateway and its cause", error)

    services.stop("gateway")
    status, error = services.post("/control", {"run_id": run, "action": "block_one_destination",
                                               "target": "archive.example.test"})
    check((status, error.get("code"), error.get("peer")) == (503, "peer_unavailable", "gateway"),
          "G4 an unreachable gateway is named in the error", error)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="lab-gaps-proposal-") as directory:
        root = Path(directory)
        lab = lab_copy(root)
        for mode in ("--in-process", "--local"):
            done = subprocess.run([sys.executable, "-B", "verify.py", mode], cwd=lab, capture_output=True,
                                  text=True, timeout=300)
            for line in done.stdout.splitlines():
                say(f"  [{mode}] {line}")
            check(done.returncode == 0, f"proposal verify.py {mode} passes", done.stderr[-500:])
        state = root / "state"
        state.mkdir()
        services = Services(lab, state)
        try:
            targeted_checks(services)
        finally:
            services.close()
    say("All proposed lab changes validated.")
    write_output()


if __name__ == "__main__":
    main()
