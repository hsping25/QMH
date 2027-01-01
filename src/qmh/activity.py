"""Last observed host activity, independent of worktree telemetry."""

import os
import time

from .config import config_dir
from .safety import atomic_json, checked_dir, file_lock, read_json, utc_now

LABELS = {
    "claude_code": "Claude Code", "antigravity": "Antigravity", "gemini": "Gemini CLI",
    "codex": "Codex", "opencode": "OpenCode", "cursor": "Cursor", "orca": "Orca",
    "cline": "Cline", "roo": "Roo Code", "zed": "Zed", "copilot": "Copilot CLI",
    "vscode_copilot": "VS Code Copilot",
}


def record(host):
    if host not in LABELS or os.environ.get("QMH_HEADLESS") != "1":
        return
    try:
        directory = checked_dir(config_dir() / "activity", create=True)
        path = directory / (host + ".json")
        with file_lock(path.with_suffix(".lock"), timeout=0):
            if not path.exists() or time.time() - path.stat().st_mtime >= 5:
                atomic_json(path, {"last": utc_now()})
    except (OSError, ValueError):
        pass


def last_seen(directory, host):
    try:
        return read_json(checked_dir(directory / "activity") / (host + ".json"), default={}).get("last")
    except (OSError, ValueError):
        return None
