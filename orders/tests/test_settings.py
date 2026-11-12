from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from orders_app.settings import (
    MAX_SECRET_BYTES,
    SettingsError,
    database_settings,
    read_role,
    read_secret_file,
)

SAMPLE_PASSWORD = "synthetic-test-password-not-a-secret"


class SecretFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, data: bytes) -> str:
        path = Path(self.tmp.name) / "secret"
        path.write_bytes(data)
        return str(path)

    def test_value_without_line_break(self) -> None:
        self.assertEqual(read_secret_file(self.write(b"abc_-123")), "abc_-123")

    def test_trailing_line_break_is_dropped(self) -> None:
        self.assertEqual(read_secret_file(self.write(b"abc\r\n")), "abc")

    def test_missing_file_is_refused(self) -> None:
        with self.assertRaisesRegex(SettingsError, "cannot read"):
            read_secret_file(str(Path(self.tmp.name) / "absent"))

    def test_empty_file_is_refused(self) -> None:
        with self.assertRaisesRegex(SettingsError, "empty"):
            read_secret_file(self.write(b" \n"))

    def test_two_values_are_refused(self) -> None:
        with self.assertRaisesRegex(SettingsError, "one value"):
            read_secret_file(self.write(b"abc\ndef\n"))

    def test_oversized_file_is_refused(self) -> None:
        with self.assertRaisesRegex(SettingsError, "larger"):
            read_secret_file(self.write(b"a" * (MAX_SECRET_BYTES + 1)))

    def test_non_ascii_is_refused_without_echoing_the_value(self) -> None:
        with self.assertRaises(SettingsError) as caught:
            read_secret_file(self.write("pässword".encode()))
        self.assertNotIn("pässword", str(caught.exception))


class RoleTests(unittest.TestCase):
    def test_api_is_accepted(self) -> None:
        self.assertEqual(read_role({"ROLE": "api"}), "api")

    def test_missing_or_unknown_role_is_refused(self) -> None:
        for env in ({}, {"ROLE": ""}, {"ROLE": "worker"}, {"ROLE": "API"}):
            with self.subTest(env=env), self.assertRaisesRegex(SettingsError, "ROLE"):
                read_role(env)


class DatabaseSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        password_file = Path(self.tmp.name) / "orders_db_password"
        password_file.write_text(SAMPLE_PASSWORD + "\n", encoding="ascii")
        self.env = {
            "DATABASE_HOST": "db",
            "DATABASE_NAME": "orders",
            "DATABASE_USER": "orders",
            "DATABASE_PASSWORD_FILE": str(password_file),
        }

    def test_complete_settings(self) -> None:
        settings = database_settings(self.env)
        self.assertEqual(
            (settings.host, settings.port, settings.dbname, settings.user),
            ("db", 5432, "orders", "orders"),
        )
        self.assertEqual(settings.password, SAMPLE_PASSWORD)
        self.assertEqual(settings.connect_kwargs()["connect_timeout"], 3)

    def test_password_never_appears_in_repr(self) -> None:
        self.assertNotIn(SAMPLE_PASSWORD, repr(database_settings(self.env)))

    def test_each_required_variable_is_checked(self) -> None:
        for name in ("DATABASE_HOST", "DATABASE_NAME", "DATABASE_USER", "DATABASE_PASSWORD_FILE"):
            env = dict(self.env)
            del env[name]
            with self.subTest(name=name), self.assertRaisesRegex(SettingsError, name):
                database_settings(env)

    def test_port_must_be_a_port_number(self) -> None:
        for port in ("0", "65536", "-1", "five", ""):
            with self.subTest(port=port), self.assertRaisesRegex(SettingsError, "DATABASE_PORT"):
                database_settings({**self.env, "DATABASE_PORT": port})
        self.assertEqual(database_settings({**self.env, "DATABASE_PORT": "6543"}).port, 6543)


if __name__ == "__main__":
    unittest.main()
