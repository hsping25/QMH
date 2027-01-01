"""Bounded, cross-platform worktree polling for passive index maintenance."""

import ast
import time
from collections import OrderedDict
from pathlib import Path
from threading import Lock

from .compiler.ast_indexer import Index
from .config import discover, paused
from .safety import atomic_json, read_json
from .workspace import source

IDLE_SECONDS = 30 * 60
MAX_ACTIVE = 24


class ActiveProjects:
    def __init__(self):
        self.projects = OrderedDict()
        self.lock = Lock()

    def touch(self, project):
        with self.lock:
            self.projects[project.root] = (project, time.monotonic())
            self.projects.move_to_end(project.root)
            if len(self.projects) > MAX_ACTIVE:
                self.projects.popitem(last=False)

    def active(self):
        cutoff = time.monotonic() - IDLE_SECONDS
        with self.lock:
            while self.projects and next(iter(self.projects.values()))[1] <= cutoff:
                self.projects.popitem(last=False)
            return tuple(project for project, _ in self.projects.values())


def _syntax(project, name):
    try:
        ast.parse(source(project.root, name))
    except SyntaxError as exc:
        return {"line": exc.lineno, "column": exc.offset, "message": exc.msg}
    except (OSError, ValueError, RecursionError, MemoryError):
        pass
    return None


def _refresh(project, index):
    previous = index.files
    index.refresh(passive=True)
    output = project.state(create=True) / "diagnostics.json"
    saved = read_json(output, default={})
    if previous != index.files or not saved:
        index.persist()
        issues = {}
        for name, (stamp, _) in index.files.items():
            if Path(name).suffix not in (".py", ".pyi"):
                continue
            if not saved or name not in previous or previous[name][0] != stamp:
                issue = _syntax(project, name)
            else:
                issue = saved.get("syntax", {}).get(name)
            if issue is not None:
                issues[name] = issue
        value = {"indexed_files": len(index.files), "syntax": issues}
        if value != saved:
            atomic_json(output, value)


def watch(stop, log, projects):
    while not stop.is_set() and not paused():
        for project in projects.active():
            if stop.is_set() or paused():
                return
            try:
                if project in projects.active() and discover(project.root) == project:
                    _refresh(project, Index(project, bounded=True).load())
            except Exception as exc:
                log(project, "watch-refresh", exc)
        stop.wait(3.0)
