"""Local completion measurements; no transcript text is kept in telemetry."""

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from ..safety import utc_now, wal_database

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS task_runs (
        run_id TEXT PRIMARY KEY,
        host_tool TEXT NOT NULL,
        worktree_hash TEXT NOT NULL,
        size_bucket TEXT NOT NULL,
        model_name TEXT NOT NULL,
        total_turns INTEGER NOT NULL,
        input_tokens INTEGER NOT NULL,
        cache_read_tokens INTEGER NOT NULL,
        output_tokens INTEGER NOT NULL,
        healer_fixes INTEGER DEFAULT 0,
        healer_edit_mismatches INTEGER DEFAULT 0,
        injected_symbols INTEGER DEFAULT 0,
        used_symbols INTEGER DEFAULT 0,
        tests_passed INTEGER NOT NULL,
        active_rules TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS rule_health (
        rule_id TEXT PRIMARY KEY,
        enabled INTEGER NOT NULL DEFAULT 1,
        direct_waste_rate REAL DEFAULT 0.0,
        sample_count INTEGER DEFAULT 0,
        disabled_reason TEXT,
        updated_at TEXT NOT NULL
    )""",
)


def size_bucket(changed_files, changed_lines):
    for value in (changed_files, changed_lines):
        if type(value) is not int or value < 0:
            raise ValueError("Changed file and line counts must be nonnegative integers")
    if changed_files <= 1 and changed_lines < 30:
        return "S"
    return "M" if changed_files <= 5 else "L"


@dataclass(frozen=True)
class TaskRun:
    run_id: str
    host_tool: str
    worktree_hash: str
    size_bucket: str
    model_name: str
    total_turns: int
    input_tokens: int
    cache_read_tokens: int
    output_tokens: int
    tests_passed: bool
    active_rules: list[str] = field(default_factory=list)
    healer_fixes: int = 0
    healer_edit_mismatches: int = 0
    injected_symbols: int = 0
    used_symbols: int = 0
    created_at: str = field(default_factory=utc_now)

    @classmethod
    def from_measurement(cls, project, fields):
        if not isinstance(fields, dict):
            raise ValueError("A measurement must be a JSON object")
        fields = fields.copy()
        bucket = size_bucket(fields.pop("changed_files"), fields.pop("changed_lines"))
        return cls(worktree_hash=project.key, size_bucket=bucket, **fields)

    def validate(self):
        if self.host_tool not in ("claude_code", "codex", "antigravity") or self.size_bucket not in ("S", "M", "L"):
            raise ValueError("Invalid host tool or size bucket")
        for value in (self.run_id, self.worktree_hash, self.model_name, self.created_at):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Missing task identifier, model or time")
        for name in ("total_turns", "input_tokens", "cache_read_tokens", "output_tokens", "healer_fixes",
                     "healer_edit_mismatches", "injected_symbols", "used_symbols"):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value < 2**63:
                raise ValueError(f"Invalid {name}")
        if self.used_symbols > self.injected_symbols or self.healer_edit_mismatches > self.healer_fixes:
            raise ValueError("Event counts exceed opportunities")
        if type(self.tests_passed) not in (int, bool) or self.tests_passed not in (0, 1):
            raise ValueError("tests_passed must be 0 or 1")
        if not isinstance(self.active_rules, list) or any(not isinstance(rule, str) for rule in self.active_rules):
            raise ValueError("active_rules must be an array of rule names")


def record_run(path, run):
    from .circuit_breaker import update_health

    run.validate()
    created_at = datetime.fromisoformat(run.created_at)
    if created_at.tzinfo is None:
        raise ValueError("created_at must include a time zone")
    values = asdict(run)
    values["created_at"] = created_at.astimezone(timezone.utc).isoformat(timespec="microseconds")
    values["active_rules"] = json.dumps(run.active_rules, ensure_ascii=True)
    columns = ", ".join(values)
    parameters = ", ".join(":" + key for key in values)
    with wal_database(path) as conn:
        for statement in _SCHEMA:
            conn.execute(statement)
        conn.execute(f"INSERT INTO task_runs ({columns}) VALUES ({parameters}) ON CONFLICT(run_id) DO NOTHING", values)
        return update_health(conn)


def summary(path):
    with wal_database(path) as conn:
        groups = conn.execute("""SELECT size_bucket, COUNT(*) AS runs, SUM(tests_passed) AS passed,
                                SUM(total_turns) AS turns, SUM(input_tokens) AS input_tokens,
                                SUM(cache_read_tokens) AS cache_read_tokens, SUM(output_tokens) AS output_tokens
                                FROM task_runs GROUP BY size_bucket ORDER BY size_bucket""").fetchall()
        rules = conn.execute("SELECT * FROM rule_health ORDER BY rule_id").fetchall()
        return {"task_runs": [dict(row) for row in groups], "rule_health": [dict(row) for row in rules]}


def rule_enabled(project, rule_id):
    try:
        path = project.state() / "telemetry.db"
    except FileNotFoundError:
        return True
    if not path.is_file():
        return True
    with wal_database(path) as conn:
        row = conn.execute("SELECT enabled FROM rule_health WHERE rule_id=?", (rule_id,)).fetchone()
    return row is None or bool(row[0])


def trip_healer(project, mismatches, fixes):
    from .circuit_breaker import _update

    with wal_database(project.state(create=True) / "telemetry.db") as conn:
        for statement in _SCHEMA:
            conn.execute(statement)
        _update(conn, ("healer.stage2", "healer.stage3"), [(fixes, mismatches)], minimum=1, threshold=0.1,
                reason="Observed post-healing edit mismatches exceeded 10% in a live session")
