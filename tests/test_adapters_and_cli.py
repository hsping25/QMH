import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

from qmh.adapters import antigravity

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestAdaptersAndCLI(unittest.TestCase):
    def test_antigravity_install_preserves_existing_hooks(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = pathlib.Path(tmp) / "home"
            fake_proj = pathlib.Path(tmp) / "proj"
            (fake_proj / ".agents").mkdir(parents=True)
            hooks_file = fake_proj / ".agents" / "hooks.json"
            hooks_file.write_text(
                json.dumps({"other_plugin": {"SessionStart": [{"command": "echo keep"}]}}),
                encoding="utf-8",
            )

            class _FakeProject:
                root = fake_proj

            old_home = os.environ.get("HOME")
            os.environ["HOME"] = str(fake_home)
            try:
                installed_path = antigravity.install(_FakeProject(), global_install=False)
                data = json.loads(installed_path.read_text(encoding="utf-8"))
                self.assertIn("other_plugin", data)
                owned = antigravity.owned_definitions(data)
                self.assertTrue(owned)
                self.assertTrue(antigravity.installed(installed_path))
            finally:
                if old_home is not None:
                    os.environ["HOME"] = old_home

    def test_cli_status_doctor_and_fail_open_hook(self):
        with tempfile.TemporaryDirectory() as fake_home:
            env = {
                **os.environ,
                "HOME": fake_home,
                "XDG_CONFIG_HOME": str(pathlib.Path(fake_home) / ".config"),
                "PYTHONPATH": str(REPO_ROOT / "src"),
            }
            for args in (["status"], ["doctor"]):
                res = subprocess.run(
                    [sys.executable, "-m", "qmh", *args],
                    cwd=str(REPO_ROOT),
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)

            bad = subprocess.run(
                [sys.executable, "-m", "qmh", "hook", "user-prompt-submit"],
                input="{not-valid-json",
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(bad.returncode, 0)
            self.assertEqual(bad.stdout, "")


if __name__ == "__main__":
    unittest.main()
