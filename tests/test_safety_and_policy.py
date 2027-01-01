import os
import pathlib
import tempfile
import unittest

from qmh import config, safety


class TestSafetyAndPolicy(unittest.TestCase):
    def test_sqlite_wal_and_busy_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / "test.db"
            with safety.wal_database(db) as conn:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
                self.assertEqual(mode.lower(), "wal")
                self.assertEqual(timeout, 3000)

    def test_fail_open_returns_none_and_reports(self):
        reported = []

        def boom():
            raise RuntimeError("secret-token-should-not-crash")

        result = safety.fail_open(boom, timeout=2.0, report=reported.append)
        self.assertIsNone(result)
        self.assertEqual(len(reported), 1)
        self.assertIsInstance(reported[0], RuntimeError)

    def test_safe_log_strips_exception_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            safety.safe_log(d, "unit_test", ValueError("SENSITIVE_API_KEY_12345"))
            log_text = (d / "qmh.log").read_text(encoding="utf-8")
            self.assertIn("ValueError", log_text)
            self.assertNotIn("SENSITIVE_API_KEY_12345", log_text)

    def test_repo_context_wraps_untrusted_data(self):
        rendered = safety.repo_context("def foo(): pass", 1000)
        self.assertIn("def foo(): pass", rendered)
        self.assertIn("<qmh_repo_data", rendered)

    def test_tmp_directory_is_excluded_by_denylist(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = config.discover(tmp)
            self.assertFalse(project.trusted)


if __name__ == "__main__":
    unittest.main()
