"""Worktree/session receipt ledger for injection, reads, and direct metrics."""

import hashlib
from contextlib import contextmanager

from ..safety import atomic_json, file_lock, read_json


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@contextmanager
def ledger(project, session):
    directory = project.session_dir(session, create=True)
    target = directory / "context.json"
    with file_lock(directory / "context.lock", timeout=0.12):
        state = read_json(target, default={}, limit=4 * 1024 * 1024)
        state.setdefault("entries", {})
        state.setdefault("used", [])
        state.setdefault("injected", [])
        state.setdefault("fixes", {})
        state.setdefault("heal_count", 0)
        state.setdefault("mismatches", 0)
        before = repr(state)
        yield state
        if repr(state) != before:
            atomic_json(target, state)


def remember(state, item_id, text, layer, *, injected):
    entries = state["entries"]
    entries.pop(item_id, None)
    entries[item_id] = {"sha256": digest(text), "layer": layer, "text": text}
    available = 300_000
    for item in reversed(entries.values()):
        value = item.get("text", "")
        available -= len(value)
        if available < 0:
            item.pop("text", None)
    if injected and layer:
        state["injected"] = list(dict.fromkeys([*state["injected"], item_id]))


def mark_used(state, paths):
    path_set = set(paths)
    hits = [item for item in state["injected"] if item.split("::", 1)[0] in path_set]
    state["used"] = list(dict.fromkeys([*state["used"], *hits]))


def measurements(project, session):
    try:
        data = read_json(project.session_dir(session) / "context.json", default={}, limit=4 * 1024 * 1024)
    except FileNotFoundError:
        data = {}
    ids = set(data.get("injected", ()))
    rules = []
    if ids:
        rules.append("compiler")
    if data.get("heal_count"):
        rules.append("healer")
    return {"injected_symbols": len(ids), "used_symbols": len(ids.intersection(data.get("used", ()))),
            "healer_fixes": data.get("heal_count", 0), "healer_edit_mismatches": data.get("mismatches", 0),
            "active_rules": rules}
