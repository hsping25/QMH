"""Pack complete L0/L1/L2 entries and publish only receipts that fit the host cap."""

import difflib
import json
from pathlib import Path

from ..safety import repo_context
from .session_ledger import digest, remember


def layers(index, selected, paths):
    selected_paths = list(dict.fromkeys([*paths, *(item.path for item in selected)]))
    yield from ((f"{path}::@file", f"L0 {path}", path, 0) for path in selected_paths)
    if not selected_paths:
        return
    core = selected[:2]
    for symbol in core:
        if symbol.body:
            yield symbol.id, f"L2 {symbol.id} [{symbol.start}:{symbol.end}]", symbol.body, 2
    names = {symbol.name.rsplit(".", 1)[-1] for symbol in core}
    calls = {call for symbol in core for call in symbol.calls}
    for symbol in dict.fromkeys([*selected, *index.symbols]):
        if symbol in core:
            continue
        if symbol in selected or symbol.name.rsplit(".", 1)[-1] in calls or names.intersection(symbol.calls):
            yield symbol.id, f"L1 {symbol.id}", symbol.signature, 1
    stems = {Path(path).stem for path in selected_paths}
    for path in sorted(index.files.keys() - set(selected_paths)):
        candidate = Path(path)
        if candidate.stem.removeprefix("test_").removesuffix("_test") in stems:
            command = f"pytest {path}" if candidate.suffix == ".py" and all(ch.isalnum() or ch in "_/.-" for ch in path) else ""
            yield f"{path}::@file", f"L0 related {path}", command or path, 0


def pack(index, selected, paths, state, *, limit=8000, wire_limit=9000):
    blocks = []
    output = ""
    validity = {}
    for item_id, header, text, layer in layers(index, selected, paths):
        if layer:
            path = item_id.split("::", 1)[0]
            if path not in validity:
                validity[path] = index.current(path)
            if not validity[path]:
                continue
        previous = state["entries"].get(item_id)
        if previous and previous["layer"] > layer:
            continue
        body = text
        if previous and previous["layer"] == layer:
            if previous["sha256"] == digest(text):
                continue
            old = previous.get("text")
            if old is None:
                body = "Content changed; read the current file before editing."
            else:
                body = "\n".join(difflib.unified_diff(old.splitlines(), text.splitlines(), "previous", "current",
                                                      lineterm="", n=2))
        block = header + ("\n" + body if layer or body != header.removeprefix("L0 ") else "")
        raw = "\n\n".join([*blocks, block])
        rendered = repo_context(raw, limit, truncate=False)
        if not rendered or len(json.dumps(rendered)) > wire_limit:
            continue
        blocks.append(block)
        output = rendered
        remember(state, item_id, text, layer, injected=True)
    return output
