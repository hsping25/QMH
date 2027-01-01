"""Compile a trusted prompt or account for a model's completed source reads."""

from ..workspace import relative, source
from .session_ledger import ledger, mark_used, remember


def compile_context(project, session, prompt, *, index=None, limit=8000, max_age=0, deliver=None):
    from ..config import load_settings
    from .prompt import should_compile

    if not project.trusted or not session or not should_compile(prompt) or not load_settings(project).compiler:
        return ""
    from ..telemetry.db import rule_enabled
    from .ast_indexer import Index
    from .progressive_pack import pack
    from .topk_gate import custom_aliases, paths_in, select
    from ..safety import read_json

    anchors = _available(project, paths_in(prompt))
    try:
        recent = _available(project, read_json(project.state() / "changes.json", default=[], limit=65_536))
    except FileNotFoundError:
        recent = []
    index = (index or Index(project).load()).refresh(anchors=(*anchors, *recent), max_age=max_age, passive=True)
    candidates = {*index.files, *recent, *anchors}
    # Bare file names can also uniquely match an indexed file in a subdirectory.
    lookup = [*anchors, *(name for name in paths_in(prompt) if "/" not in name)]
    selected, paths = select(prompt, index.symbols, candidates, recent, custom_aliases(project),
                             fuzzy=rule_enabled(project, "compiler"), anchors=lookup)
    if not selected and not paths:
        return ""
    with ledger(project, session) as state:
        result = pack(index, selected, paths, state, limit=limit)
        if deliver is not None and result:
            deliver(result)
        return result


def _available(project, paths):
    names = []
    for value in paths:
        try:
            name = relative(project.root, value)
            if (project.root / name).is_file():
                names.append(name)
        except (ValueError, OSError):
            pass
    return list(dict.fromkeys(names))


def note_files(project, session, paths, *, read_content=None, mismatch=False, edited=False):
    if not project.trusted or not session:
        return
    names = []
    for path in paths:
        try:
            names.append(relative(project.root, path))
        except (ValueError, OSError):
            pass
    if not names:
        return
    if not isinstance(read_content, str):
        try:
            directory = project.session_dir(session)
        except FileNotFoundError:
            return
        if not (directory / "context.json").is_file():
            return
    trip = False
    with ledger(project, session) as state:
        mark_used(state, names)
        for name in names:
            if mismatch and state["fixes"].pop(name, None):
                state["mismatches"] += 1
                trip = state["mismatches"] / max(1, state["heal_count"]) > 0.1
            if edited:
                state["fixes"].pop(name, None)
        if isinstance(read_content, str) and len(names) == 1:
            try:
                text = source(project.root, names[0])
            except (OSError, ValueError):
                return
            if text.rstrip("\n") != read_content.rstrip("\n"):
                return
            from .ast_indexer import Parsers

            remember(state, f"{names[0]}::@file", names[0], 0, injected=False)
            for symbol in Parsers().symbols(names[0], text):
                remember(state, symbol.id, symbol.body, 2, injected=False)
    if trip:
        from ..telemetry.db import trip_healer

        trip_healer(project, state["mismatches"], state["heal_count"])
