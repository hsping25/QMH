"""Prepare a durable same-worktree handoff between independently launched hosts."""

import shutil
import subprocess

from ..safety import atomic_json, file_lock, utc_now
from .handoff import refresh

EXECUTABLES = {"claude_code": "claude", "codex": "codex", "antigravity": "agy"}


def switch(project, target, *, source=None, session=None, launch=False):
    if not project.trusted:
        raise PermissionError("Switching hosts requires a trusted worktree")
    if target == source:
        raise ValueError("Source and destination must differ")
    handoff = refresh(project, session=session)
    if not handoff:
        raise ValueError("No handoff data: record a bead or observed work before switching")
    state = project.state()
    executable = shutil.which(EXECUTABLES[target])
    if launch and executable is None:
        raise ValueError(f"{EXECUTABLES[target]} is not on PATH")
    ticket = {"source": source, "target": target, "source_session": session, "worktree": project.key,
              "handoff": str(state / "HANDOFF.md"), "updated_at": utc_now(),
              "launcher": executable or EXECUTABLES[target]}
    with file_lock(state / "switch.lock"):
        atomic_json(state / "switch.json", ticket)
    if launch:
        result = subprocess.run([executable], cwd=project.root, check=False)
        ticket["host_exit_code"] = result.returncode
    return ticket
