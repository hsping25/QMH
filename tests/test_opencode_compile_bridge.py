import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestOpenCodeCompileBridge(unittest.TestCase):
    def test_opencode_plugin_wires_compile_action(self):
        plugin = (REPO_ROOT / "src/qmh/opencode.mjs").read_text(encoding="utf-8")
        self.assertIn("compile", plugin)
        self.assertIn('ctx.session.hook("context"', plugin)

    def test_bridge_compile_action_returns_valid_json_on_excluded_path(self):
        with tempfile.TemporaryDirectory() as fake_home:
            env = {
                **os.environ,
                "HOME": fake_home,
                "XDG_CONFIG_HOME": str(pathlib.Path(fake_home) / ".config"),
                "PYTHONPATH": str(REPO_ROOT / "src"),
            }
            payload = json.dumps({"action": "compile", "session": "s1", "prompt": "fix test_rewriter"})
            res = subprocess.run(
                [sys.executable, "-m", "qmh", "bridge"],
                input=payload,
                cwd=fake_home,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            if res.stdout.strip():
                data = json.loads(res.stdout)
                self.assertIn("context", data)


if __name__ == "__main__":
    unittest.main()
