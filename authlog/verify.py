"""Checks for the synthetic SSH host's log, in three modes, with no agent present.

    python verify.py --in-process   the host's lines, written to a list
    python verify.py --local        the host's listener on this computer: health, and a burst on request
    python verify.py                inside the container (docker compose exec bastion python verify.py)

Each line is checked against the shapes the agent's `auth` log format reads (sshd's Failed and
Accepted lines with a user and an address). Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import socket
import sys
import time
import urllib.request

import bastion

FAILED = re.compile(r"^[A-Z][a-z]{2} [ 0-9]\d \d\d:\d\d:\d\d bastion sshd\[\d{1,7}\]: Failed password for "
                    r"(?:invalid user )?[a-z]{1,40} from 198\.51\.100\.\d{1,3} port \d{1,5} ssh2$")
ACCEPTED = re.compile(r"^[A-Z][a-z]{2} [ 0-9]\d \d\d:\d\d:\d\d bastion sshd\[\d{1,7}\]: Accepted (?:publickey|password) "
                      r"for [a-z]{1,40} from 198\.51\.100\.\d{1,3} port \d{1,5} ssh2$")
FAILURES: list[str] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    print(f"[{'OK' if passed else 'FAIL'}] {name}" + (f": {detail}" if detail and not passed else ""), flush=True)
    if not passed:
        FAILURES.append(name)


def lines_check(lines: list[str]) -> None:
    check("every failed sign-in is an sshd Failed line with a user and an address",
          bool(lines) and all(FAILED.fullmatch(line) for line in lines), lines[0] if lines else "none")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--in-process", action="store_true")
    mode.add_argument("--local", action="store_true")
    args = parser.parse_args()
    if args.in_process:
        written: list[str] = []
        host = bastion.Host(written.append)
        host.attack(count=6, every=0)
        lines_check(written)
        check("the burst comes from one client", {line.split(" from ")[1].split()[0] for line in written}
              == {bastion.ATTACKER})
        written.clear()
        import random
        for seed in range(20):
            host.routine(random.Random(seed))
        check("routine sign-ins are Accepted lines, with now and then a mistyped password",
              all(ACCEPTED.fullmatch(line) or FAILED.fullmatch(line) for line in written)
              and any(ACCEPTED.fullmatch(line) for line in written))
    else:
        port = bastion.PORT
        if args.local:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            written = []
            bastion.serve(bastion.Host(written.append), port=port, bind="127.0.0.1", traffic=False)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as response:
            check("the host answers its health check", json.loads(response.read()).get("ready") is True)
        request = urllib.request.Request(f"http://127.0.0.1:{port}/attack", data=json.dumps({"count": 3}).encode(),
                                         method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            check("a burst starts on request", response.status == 202)
        if args.local:
            time.sleep(2)
            lines_check(written)
    print(f"{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}", flush=True)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
