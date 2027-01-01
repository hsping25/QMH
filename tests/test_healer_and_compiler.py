import unittest

from qmh.compiler.log_splitter import split_log
from qmh.healer.firewall import sync_diff


class TestHealerAndCompiler(unittest.TestCase):
    def test_sync_diff_allows_realistic_small_fix(self):
        before = "def refresh_token(user_id):\n    x=1\n    return x\n"
        after = "import time\n\ndef refresh_token(user_id):\n    x = 1\n    return x\n"
        diff = sync_diff("src/auth/token_manager.py", before, after)
        self.assertTrue(diff)
        self.assertLessEqual(len(diff.encode("utf-8")), 600)
        self.assertLessEqual(len(diff.splitlines()), 15)

    def test_sync_diff_returns_empty_when_unchanged(self):
        code = "def f():\n    return 42\n"
        self.assertEqual(sync_diff("a.py", code, code), "")

    def test_sync_diff_rejects_oversized_diff(self):
        before = "\n".join(f"line_{i} = 'a' * 60" for i in range(30)) + "\n"
        after = "\n".join(f"line_{i} = 'b' * 60" for i in range(30)) + "\n"
        self.assertEqual(sync_diff("big.py", before, after), "")

    def test_log_splitter_preserves_versions_and_extensions(self):
        text = "Failed in src/auth.py at v1.3.0 (e.g. token expired). Next error in tests/test_auth.py."
        chunks = split_log(text, max_tokens=36)
        self.assertTrue(chunks)
        joined = " ".join(chunks)
        self.assertIn("v1.3.0", joined)
        self.assertIn("src/auth.py", joined)
        self.assertIn("e.g.", joined)


if __name__ == "__main__":
    unittest.main()
