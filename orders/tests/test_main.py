from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orders_app.__main__ import CONTAINER_PORT, main


class MainTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        password_file = Path(tmp.name) / "orders_db_password"
        password_file.write_text("synthetic", encoding="ascii")
        self.env = {
            "ROLE": "api",
            "DATABASE_HOST": "db",
            "DATABASE_NAME": "orders",
            "DATABASE_USER": "orders",
            "DATABASE_PASSWORD_FILE": str(password_file),
        }

    def run_main(self, env: dict[str, str]) -> tuple[int, str]:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = main(env)
        return code, stderr.getvalue()

    def test_api_role_starts_uvicorn_on_the_container_port(self) -> None:
        with mock.patch("uvicorn.run") as run:
            code, _ = self.run_main(self.env)
        self.assertEqual(code, 0)
        run.assert_called_once()
        kwargs = run.call_args.kwargs
        self.assertEqual((kwargs["host"], kwargs["port"]), ("0.0.0.0", CONTAINER_PORT))
        self.assertIs(kwargs["proxy_headers"], False)

    def test_unknown_role_exits_2_without_starting(self) -> None:
        with mock.patch("uvicorn.run") as run:
            code, err = self.run_main({**self.env, "ROLE": "worker"})
        self.assertEqual(code, 2)
        self.assertIn("ROLE must be one of: api", err)
        run.assert_not_called()

    def test_missing_settings_exit_2_without_starting(self) -> None:
        env = dict(self.env)
        del env["DATABASE_PASSWORD_FILE"]
        with mock.patch("uvicorn.run") as run:
            code, err = self.run_main(env)
        self.assertEqual(code, 2)
        self.assertIn("DATABASE_PASSWORD_FILE is not set", err)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
