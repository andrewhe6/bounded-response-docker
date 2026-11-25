"""Host ports: loopback only, and no two apps (or the agent) ever share one.

This was a CI step of the orders workflow until CI was dropped; it now runs
offline with the rest of tests/. The parser is deliberately narrow: a `ports:`
entry it can't read with certainty fails the test instead of being skipped.

Standard library only. Run it from the repository root with:
    py -3.14 -B -m unittest discover -s tests -v
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APPS = ("warehouse", "orders", "portal", "signin", "authlog", "range")
# 8000 is the agent's dashboard. The warehouse lab owns 8765 (read API), 8766
# (control API), 8767 (its operator console) and 8769 (its agent-contract
# adapter, 3.2.0); the document portal owns 8775 (the agent contract's reads),
# 8776 (its controls, with provisioned identities) and 8777 (its operator
# console); the attack range owns 8785 (the agent contract), 8786 (kept for a web front) and 8787 (its
# operator console). No other app may publish an owned port.
AGENT_PORTS = {8000}
OWNED = {"warehouse": {8765, 8766, 8767, 8769}, "portal": {8775, 8776, 8777}, "range": {8785, 8786, 8787}}

SERVICE = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*(#.*)?$")
INLINE = re.compile(r"^    ports:\s*\[(.*)\]\s*(#.*)?$")
BLOCK = re.compile(r"^    ports:\s*(#.*)?$")
ITEM = re.compile(r"""^      -\s*(["']?)([^"'\s#]+)\1\s*(#.*)?$""")
# A host port is a number, or a Compose variable with a numeric default: ${LAB_CONSOLE_PORT:-8767}.
MAPPING = re.compile(r"^(\d+\.\d+\.\d+\.\d+):(?:(\d+)|\$\{[A-Z_]+:-(\d+)\}):(\d+)(/tcp|/udp)?$")


def published(text: str) -> tuple[list[tuple[str, str, int]], list[str]]:
    """(service, host IP, host port) for every published port, and any line it can't read."""
    lines = text.replace("\r\n", "\n").split("\n")
    found, unreadable = [], []
    service, in_services, index = None, False, 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if re.match(r"^[^\s#]", line):
            in_services, service = line.startswith("services:"), None
            continue
        match = SERVICE.match(line)
        if in_services and match:
            service = match.group(1)
            continue
        if "ports:" not in line.split("#")[0]:
            continue
        entries = []
        inline, block = INLINE.match(line), BLOCK.match(line)
        if not (in_services and service and (inline or block)):
            unreadable.append(line.strip())
            continue
        if inline:
            entries = [item.strip().strip("'\"") for item in inline.group(1).split(",") if item.strip()]
        else:
            while index < len(lines) and lines[index].startswith("      -"):
                item = ITEM.match(lines[index])
                if not item:
                    unreadable.append(lines[index].strip())
                else:
                    entries.append(item.group(2))
                index += 1
        for entry in entries:
            mapping = MAPPING.match(entry)
            if not mapping:
                unreadable.append(f"{service}: {entry}")
            else:
                found.append((service, mapping.group(1), int(mapping.group(2) or mapping.group(3))))
    return found, unreadable


class HostPorts(unittest.TestCase):
    def ports(self) -> dict[str, list[tuple[str, str, int]]]:
        """Every app's published ports, from its compose.yaml and every Compose override beside it."""
        result = {}
        for app in APPS:
            result[app] = []
            files = sorted((REPO / app).glob("compose*.yaml"))
            self.assertIn(REPO / app / "compose.yaml", files, f"{app} has no compose.yaml")
            for path in files:
                ports, unreadable = published(path.read_text(encoding="utf-8"))
                self.assertEqual(unreadable, [], f"{app}/{path.name}: ports this check can't read")
                result[app] += ports
        return result

    def test_every_published_port_is_loopback_only(self) -> None:
        for app, ports in self.ports().items():
            for service, address, port in ports:
                self.assertEqual(address, "127.0.0.1", f"{app} {service} publishes {port} on {address}")

    def test_ports_never_overlap_and_stay_with_their_owner(self) -> None:
        owners: dict[int, str] = {}
        for app, ports in self.ports().items():
            for service, _address, port in ports:
                self.assertNotIn(port, owners, f"{app} {service} reuses {port} ({owners.get(port)})")
                owners[port] = f"{app}/{service}"
                self.assertNotIn(port, AGENT_PORTS, f"{app} {service} publishes the agent's port {port}")
                for owner, owned in OWNED.items():
                    if owner != app:
                        self.assertNotIn(port, owned, f"{app} {service} publishes {owner}'s port {port}")
                if app in OWNED:
                    self.assertIn(port, OWNED[app], f"{app} {service} publishes unexpected {port}")

    def test_the_parser_rejects_what_it_cannot_read(self) -> None:
        good = ('services:\n  web:\n    ports: ["127.0.0.1:8765:8000", "127.0.0.1:${LAB_CONSOLE_PORT:-8767}:8002"]\n'
                '  api:\n    ports:\n      - "127.0.0.1:8768:8002"\n')
        self.assertEqual(published(good), ([("web", "127.0.0.1", 8765), ("web", "127.0.0.1", 8767),
                                            ("api", "127.0.0.1", 8768)], []))
        for bad in ('services:\n  web:\n    ports: ["8765:8000"]\n',
                    'services:\n  web:\n    ports: ["127.0.0.1:${PORT}:8000"]\n',
                    'services:\n  web:\n    ports:\n      - target: 8000\n',
                    'x-common:\n  ports: ["127.0.0.1:1:2"]\n'):
            with self.subTest(text=bad):
                self.assertNotEqual(published(bad)[1], [])


if __name__ == "__main__":
    unittest.main()
