import pathlib
import tempfile
import threading
import unittest

from qmh.batch.test_rewriter import test_argv
from qmh.memory import beads_store


class TestRewriterAndBeads(unittest.TestCase):
    def test_standalone_pytest_is_recognized(self):
        argv = test_argv("pytest tests/test_auth.py")
        self.assertIsNotNone(argv)
        self.assertEqual(argv[0], "pytest")

    def test_verbose_flags_and_shell_chains_are_bypassed(self):
        self.assertIsNone(test_argv("pytest -vv -s tests/test_auth.py"))
        self.assertIsNone(test_argv("pytest tests/test_auth.py && echo done"))
        self.assertIsNone(test_argv("pytest tests/test_auth.py | head -n 20"))
        self.assertIsNone(test_argv("pytest tests/test_auth.py > out.log"))

    def test_concurrent_beads_append_preserves_all_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = pathlib.Path(tmp) / "state"
            state_dir.mkdir()

            class _FakeProject:
                def __init__(self, d):
                    self._d = d
                    self.root = d
                    self.trusted = True

                def state(self, create=False):
                    if create:
                        self._d.mkdir(parents=True, exist_ok=True)
                    return self._d

            project = _FakeProject(state_dir)
            errors = []

            def worker(idx):
                try:
                    beads_store.append(project, {"title": f"Task {idx}", "status": "open"})
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            journal = beads_store.read_journal(state_dir)
            lines = [line for line in journal.splitlines() if line.strip()]
            self.assertEqual(len(lines), 8)
            self.assertEqual(len(beads_store.latest(project)), 8)


if __name__ == "__main__":
    unittest.main()
