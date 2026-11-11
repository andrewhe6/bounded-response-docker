"""Offline guard: CI never uses a GitHub-hosted (metered) runner.

The repository is private, where GitHub-hosted runners draw billed minutes.
Every job must therefore target the team's self-hosted runner. A runner label
list that includes ``self-hosted`` can never be served by a GitHub-hosted
runner, so that is the property checked here. The parser is deliberately
narrow: anything it can't read with certainty is rejected.

Standard library only, like the rest of the lab. Run it from the repository
root with:  py -3.14 -B -m unittest discover -s tests -v
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
REQUIRED_LABELS = {"self-hosted", "bounded-response"}

JOB = re.compile(r"^  ([A-Za-z_][A-Za-z0-9_-]*):\s*(#.*)?$")
TOP_LEVEL = re.compile(r"^[^\s#]")
RUNS_ON = re.compile(r"^    runs-on:\s*(.*?)\s*(#.*)?$")
JOB_USES = re.compile(r"^    uses:")
LIST_ITEM = re.compile(r"^      -\s*(\S.*?)\s*(#.*)?$")


def _labels(value: str, following: list[str]) -> list[str]:
    if value.startswith("[") and value.endswith("]"):
        return [item.strip().strip("'\"") for item in value[1:-1].split(",") if item.strip()]
    if value:
        return [value.strip("'\"")]
    labels = []
    for line in following:
        match = LIST_ITEM.match(line)
        if not match:
            break
        labels.append(match.group(1).strip("'\""))
    return labels


def billing_problems(text: str) -> list[str]:
    """Return a reason for every job that could run on a GitHub-hosted runner."""
    lines = text.replace("\r\n", "\n").split("\n")
    try:
        start = next(i for i, line in enumerate(lines) if re.match(r"^jobs:\s*(#.*)?$", line))
    except StopIteration:
        return ["no jobs section"]
    jobs: dict[str, list[str]] = {}
    current = None
    for line in lines[start + 1:]:
        if TOP_LEVEL.match(line):
            break
        match = JOB.match(line)
        if match:
            current = match.group(1)
            jobs[current] = []
        elif current is not None:
            jobs[current].append(line)
    if not jobs:
        return ["no jobs found"]
    problems = []
    for name, body in jobs.items():
        if any(JOB_USES.match(line) for line in body):
            problems.append(f"{name}: reusable workflows may run on GitHub-hosted runners")
            continue
        found = [(i, RUNS_ON.match(line)) for i, line in enumerate(body) if RUNS_ON.match(line)]
        if len(found) != 1:
            problems.append(f"{name}: needs exactly one literal runs-on")
            continue
        index, match = found[0]
        value = match.group(1)
        if "${{" in value or "{" in value.replace("${{", ""):
            problems.append(f"{name}: runs-on must not use expressions or mappings")
            continue
        labels = _labels(value, body[index + 1:])
        if any("${{" in label for label in labels):
            problems.append(f"{name}: runs-on must not use expressions")
        elif not REQUIRED_LABELS <= set(labels):
            problems.append(f"{name}: runs-on {labels} lacks {sorted(REQUIRED_LABELS)}")
    return problems


def workflow_files() -> list[Path]:
    return sorted(p for p in WORKFLOWS.glob("*") if p.suffix in {".yml", ".yaml"})


GOOD_FLOW = """\
jobs:
  verify:
    runs-on: [self-hosted, bounded-response]
    steps: []
"""
GOOD_BLOCK = """\
jobs:
  verify:
    runs-on:
      - self-hosted
      - bounded-response
    steps: []
"""
CASES = [
    (GOOD_FLOW, True),
    (GOOD_BLOCK, True),
    (GOOD_FLOW.replace("[self-hosted, bounded-response]", "ubuntu-latest"), False),
    (GOOD_FLOW.replace("[self-hosted, bounded-response]", "[windows-latest]"), False),
    (GOOD_FLOW.replace("[self-hosted, bounded-response]", "self-hosted"), False),
    (GOOD_FLOW.replace("[self-hosted, bounded-response]", "${{ matrix.os }}"), False),
    (GOOD_FLOW.replace("[self-hosted, bounded-response]", "{group: hosted}"), False),
    (GOOD_FLOW + "  second:\n    runs-on: ubuntu-latest\n", False),
    (GOOD_FLOW + "  reuse:\n    uses: org/repo/.github/workflows/x.yml@main\n", False),
    (GOOD_FLOW + "  missing:\n    steps: []\n", False),
    ("name: no jobs\non: push\n", False),
]


class BillingGuard(unittest.TestCase):
    def test_workflows_exist(self) -> None:
        self.assertTrue(workflow_files(), "expected at least one workflow")

    def test_every_job_runs_only_on_the_self_hosted_runner(self) -> None:
        for path in workflow_files():
            with self.subTest(workflow=path.name):
                self.assertEqual(billing_problems(path.read_text(encoding="utf-8")), [])

    def test_billing_guard_rejects_hosted_runners(self) -> None:
        for index, (text, ok) in enumerate(CASES):
            with self.subTest(case=index):
                self.assertIs(billing_problems(text) == [], ok)


if __name__ == "__main__":
    unittest.main()
