"""Render reusable handoffs from explicit decisions and rejected approaches."""

from pathlib import Path

from ..safety import atomic_json, atomic_text, file_lock, read_json, read_text

MAX_HANDOFF = 32_000


def _line(value):
    line = " ".join(value.split())[:1000]
    return "".join(char if char.isprintable() else "�" for char in line)


def record_changes(project, paths):
    names = []
    for value in paths:
        if not isinstance(value, str) or not value or len(value) > 1024:
            continue
        full = (project.root / value).resolve()
        if full.is_relative_to(project.root):
            path = full.relative_to(project.root)
            if path.parts and path.parts[0] not in (".git", ".agent-state"):
                names.append(path.as_posix())
    if names:
        state = project.state(create=True)
        with file_lock(state / "changes.lock", timeout=0.1):
            path = state / "changes.json"
            previous = read_json(path, default=[])
            current = list(dict.fromkeys([*names, *previous]))[:32]
            if current != previous:
                atomic_json(path, current)


def render(project, *, sync=False, session=None):
    from . import beads_store

    records = beads_store.latest(project, sync=sync)
    changes = []
    result = None
    if sync and project.trusted:
        try:
            changes = read_json(project.state() / "changes.json", default=[])
            if session:
                result = read_json(project.session_dir(session) / "tests.json", default={}).get("latest")
        except FileNotFoundError:
            pass
    if not records and not changes and not result:
        return ""
    lines = ["# QMH handoff", ""]
    completed = {"done", "completed", "closed", "cancelled"}
    records.sort(key=lambda record: record["status"] in completed)
    for record in records[:12]:
        lines.append(f"## {record['id']} — {_line(record['title'])}")
        lines.append(f"Status: {_line(record['status'])}")
        if record.get("parent"):
            lines.append(f"Parent: {_line(record['parent'])}")
        for field, label in (("files", "Files"), ("blocks", "Blocks"),
                             ("decisions", "Decisions"), ("rejected", "Rejected approaches")):
            if record.get(field):
                lines.append(label + ":")
                lines.extend(f"- {_line(value)}" for value in record[field][:12])
        lines.append("")
    if changes:
        lines.append("## Recently changed files")
        lines.extend(f"- {_line(value)}" for value in changes[:12])
        lines.append("")
    if result:
        lines.extend(("## Last observed standalone test", f"Exit code: {int(result['exit_code'])}"))
        if result.get("log"):
            lines.append(f"Log: {_line(result['log'])}")
        lines.append("")
    markdown = "\n".join(lines)
    if len(markdown.encode("utf-8")) > MAX_HANDOFF:
        markdown = markdown.encode("utf-8")[:MAX_HANDOFF - 16].decode("utf-8", "ignore") + "\n…\n"
    return markdown


def refresh(project, *, session=None):
    if not project.trusted:
        return ""
    try:
        state = project.state()
    except FileNotFoundError:
        return ""
    # Lock before reading the journal so older concurrent renders cannot win.
    with file_lock(state / "handoff.lock"):
        text = render(project, sync=True, session=session)
        target = state / "HANDOFF.md"
        try:
            previous = read_text(target, limit=MAX_HANDOFF)
        except FileNotFoundError:
            previous = ""
        if text != previous:
            atomic_text(target, text)
        return text


def load(project):
    try:
        state = project.state()
    except FileNotFoundError:
        return ""
    target = state / "HANDOFF.md"
    try:
        saved = read_text(target, limit=MAX_HANDOFF)
        created = target.stat().st_mtime_ns
    except FileNotFoundError:
        return render(project, sync=True)
    for source in (state / "beads.jsonl", state / "changes.json"):
        try:
            if source.stat().st_mtime_ns > created:
                return render(project, sync=True)
        except FileNotFoundError:
            pass
    return saved
