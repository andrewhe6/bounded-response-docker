"""No CI: nothing in this repository can start a GitHub Actions run.

Every Actions run failed on the account's billing, so the repository dropped CI
on 2026-11-15 and is verified locally instead (see the README). A workflow file
would start a run on the next push, so none may exist.

Standard library only, like the rest of the lab. Run it from the repository
root with:  py -3.14 -B -m unittest discover -s tests -v
"""

from __future__ import annotations

import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GITHUB = REPO / ".github"


class NoWorkflows(unittest.TestCase):
    def test_no_workflow_or_action_files(self) -> None:
        # Workflows start runs; a local action is only ever used by one.
        found = sorted(path.relative_to(REPO).as_posix()
                       for folder in (GITHUB / "workflows", GITHUB / "actions") if folder.exists()
                       for path in folder.rglob("*") if path.is_file())
        self.assertEqual(found, [], "This repository has no CI. Remove: " + ", ".join(found))


if __name__ == "__main__":
    unittest.main()
