"""Append-only Beads with a rebuildable SQLite projection per worktree."""

import hashlib
import json
import os
import re
import uuid
from datetime import datetime

from ..safety import append_fd, checked_file, file_lock, utc_now, wal_database

MAX_JOURNAL = 8 * 1024 * 1024
MAX_RECORD = 16_384
LIST_FIELDS = ("blocks", "files", "decisions", "rejected")


def _validate(record):
    if not isinstance(record, dict):
        raise ValueError("A bead must be a JSON object")
    if not isinstance(record.get("id"), str) or not re.fullmatch(r"qh-[0-9a-f]{4,32}", record["id"]):
        raise ValueError("Invalid bead ID")
    for key in ("type", "status", "title", "updated_at"):
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise ValueError(f"Missing bead {key}")
    updated = datetime.fromisoformat(record["updated_at"])
    if updated.tzinfo is None:
        raise ValueError("updated_at must include a time zone")
    if record.get("parent") is not None and not isinstance(record["parent"], str):
        raise ValueError("Invalid bead parent")
    for key in LIST_FIELDS:
        items = record.get(key, [])
        if not isinstance(items, list) or any(not isinstance(item, str) for item in items):
            raise ValueError(f"Invalid bead {key}")
    return updated


def _parse(data):
    latest = {}
    end = 0
    for line in data.splitlines(keepends=True):
        if line.strip():
            try:
                record = json.loads(line)
                updated = _validate(record)
            except (ValueError, TypeError):
                if not line.endswith(b"\n") and end + len(line) == len(data):
                    break  # An interrupted append may leave an incomplete last line.
                raise
            previous = latest.get(record["id"])
            if previous is None or updated >= previous[0]:
                latest[record["id"]] = (updated, record)
        end += len(line)
    return [record for _, record in sorted(latest.values(), key=lambda item: item[0], reverse=True)], end


def read_journal(state):
    try:
        with checked_file(state / "beads.jsonl").open("rb") as stream:
            data = stream.read(MAX_JOURNAL + 1)
    except FileNotFoundError:
        data = b""
    if len(data) > MAX_JOURNAL:
        raise ValueError("Beads journal exceeds 8 MiB")
    return data


def _sync(state, data, records):
    with wal_database(state / "beads.db") as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS beads (id TEXT PRIMARY KEY, record TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS journal (id INTEGER PRIMARY KEY, digest TEXT NOT NULL)")
        digest = hashlib.sha256(data).hexdigest()
        row = conn.execute("SELECT digest FROM journal WHERE id=1").fetchone()
        if row is None or row[0] != digest:
            conn.execute("DELETE FROM beads")
            conn.executemany("INSERT INTO beads VALUES (?, ?)",
                             ((r["id"], json.dumps(r, ensure_ascii=True)) for r in records))
            conn.execute("INSERT OR REPLACE INTO journal VALUES (1, ?)", (digest,))


def latest(project, *, sync=False):
    try:
        state = project.state()
    except FileNotFoundError:
        return []
    if sync and project.trusted and checked_file(state / "beads.jsonl").exists():
        with file_lock(state / "beads.lock"):
            data = read_journal(state)
            records, _ = _parse(data)
            _sync(state, data, records)
            return records
    return _parse(read_journal(state))[0]


def append(project, fields):
    if not isinstance(fields, dict):
        raise ValueError("A bead must be a JSON object")
    state = project.state(create=True)
    with file_lock(state / "beads.lock"):
        data = read_journal(state)
        records, end = _parse(data)
        bead_id = fields.get("id", "qh-" + hashlib.sha256(uuid.uuid4().bytes).hexdigest()[:12])
        previous = next((record for record in records if record["id"] == bead_id), {})
        record = {"type": "task", "status": "in_progress", "parent": None,
                  **{name: [] for name in LIST_FIELDS}, **previous, **fields,
                  "id": bead_id, "updated_at": utc_now()}
        _validate(record)
        line = (json.dumps(record, ensure_ascii=True, allow_nan=False) + "\n").encode()
        if end and data[end - 1:end] != b"\n":
            line = b"\n" + line
        if len(line) > MAX_RECORD or end + len(line) > MAX_JOURNAL:
            raise ValueError("Beads record or journal exceeds its size limit")
        with os.fdopen(append_fd(state / "beads.jsonl", flags=os.O_RDWR), "r+b") as stream:
            stream.seek(end)
            if end < len(data):
                stream.truncate()
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())
        data = data[:end] + line
        _sync(state, data, _parse(data)[0])
        return bead_id
