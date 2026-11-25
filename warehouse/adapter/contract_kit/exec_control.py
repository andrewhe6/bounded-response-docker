"""The control program of the agent contract's fixed-exec transport (O9): it runs inside the system.

A system that keeps its control identity inside its own containers installs this as one program
(`contract-control`, say) in one service. The agent then runs exactly

    docker compose exec -T <service> contract-control <controls|probes> <name>

with the request's JSON on standard input. The program forwards it to the system's own control
listener inside the container, with the control token it reads there, and prints the one JSON
answer: the token never leaves the system. Configuration, from the service's environment:

- `CONTRACT_CONTROL_URL`: the control listener, `http://127.0.0.1:<port>` inside the container;
- `CONTRACT_CONTROL_TOKEN_FILE`: the mounted secret holding the control token.

Exit status 0 with the answer on success; 1 with an error object otherwise. Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

MAX_BODY, MAX_ANSWER = 4096, 256 * 1024


def fail(code: str) -> int:
    print(json.dumps({"error": code}))
    return 1


def main(argv: list[str] | None = None, stdin=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if (len(args) != 2 or args[0] not in {"controls", "probes"}
            or not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", args[1])):
        return fail("invalid_request")
    url = os.environ.get("CONTRACT_CONTROL_URL", "")
    if not re.fullmatch(r"http://(127\.0\.0\.1|localhost):[0-9]{1,5}", url):
        return fail("unavailable")
    try:
        token = Path(os.environ["CONTRACT_CONTROL_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
    except (KeyError, OSError):
        return fail("unavailable")
    body = (stdin or sys.stdin).read(MAX_BODY + 1).encode()
    if not 1 <= len(body) <= MAX_BODY:
        return fail("invalid_request")
    request = urllib.request.Request(f"{url}/{args[0]}/{args[1]}", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                              "Host": url.removeprefix("http://")})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=20) as response:
            raw, ok = response.read(MAX_ANSWER + 1), True
    except urllib.error.HTTPError as error:
        raw, ok = error.read(MAX_ANSWER + 1), False
    except OSError:
        return fail("unavailable")
    try:
        answer = json.loads(raw)
    except ValueError:
        return fail("unavailable")
    print(json.dumps(answer, separators=(",", ":")))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
