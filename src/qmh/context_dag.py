"""Explicit immutable message-array checkpoints, forks, and two-parent merges."""

import hashlib
import json
import re

from .safety import atomic_json, checked_dir, file_lock, read_json

_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z")
_ID = re.compile(r"[0-9a-f]{64}\Z")
_LIMIT = 4 * 1024 * 1024


def _name(value):
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise ValueError("Invalid branch name")
    return value


def _node(directory, node_id):
    if not isinstance(node_id, str) or not _ID.fullmatch(node_id):
        raise ValueError("Invalid context node ID")
    value = read_json(directory / (node_id + ".json"), limit=_LIMIT)
    if value is None or value.get("id") != node_id:
        raise ValueError("Unknown context node")
    return value


def _checkpoint(directory, messages, parents):
    if not isinstance(messages, list) or any(not isinstance(message, dict) for message in messages):
        raise ValueError("Expected a native array of message objects")
    value = {"parents": parents, "messages": messages}
    raw = json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False).encode()
    if len(raw) > _LIMIT // 2:
        raise ValueError("Context checkpoint exceeds the 2 MiB cap")
    node_id = hashlib.sha256(raw).hexdigest()
    target = directory / (node_id + ".json")
    if not target.is_file():
        atomic_json(target, {"id": node_id, **value})
    return node_id


def operate(project, session, request):
    if not project.trusted:
        raise PermissionError("QMH is disabled for this project path")
    session_dir = project.session_dir(session, create=True)
    directory = checked_dir(session_dir / "context-dag", create=True)
    refs_path = directory / "refs.json"
    op = request.get("op")
    with file_lock(directory / "refs.lock", timeout=0.5):
        refs = read_json(refs_path, default={})
        if op == "list":
            return {"branches": refs}
        name = _name(request.get("branch", "main"))
        head = refs.get(name)
        if op == "read":
            return _node(directory, request.get("id") or head)
        if "expected" in request and request["expected"] != head:
            raise ValueError("Branch head advanced; reread it before retrying")
        if op == "fork":
            if head is not None:
                raise ValueError("Destination branch already exists")
            node_id = refs.get(_name(request.get("from", "main")))
            _node(directory, node_id)
        elif op in ("save", "merge"):
            parents = [head] if head else []
            if op == "merge":
                other = refs.get(_name(request.get("from")))
                if not head or not other or other == head:
                    raise ValueError("Merge requires two different existing heads")
                parents.append(other)
            node_id = _checkpoint(directory, request.get("messages"), parents)
        else:
            raise ValueError("Unsupported context DAG operation")
        refs[name] = node_id
        atomic_json(refs_path, refs)
        return {"branch": name, "id": node_id}
