"""Disable a rule when observed waste exceeds its measured threshold."""

import json

from ..safety import utc_now

_WINDOW = 10
_HEALER = ("healer.stage2", "healer.stage3")


def _recent(conn, rule_ids, opportunities, wasted):
    rows = conn.execute(f"SELECT active_rules, {opportunities}, {wasted} FROM task_runs "
                        f"WHERE {opportunities} > 0 ORDER BY created_at DESC, rowid DESC")
    samples = []
    for active, total, waste in rows:
        if rule_ids.intersection(json.loads(active)):
            samples.append((total, waste))
            if len(samples) == _WINDOW:
                break
    return samples


def _update(conn, ids, samples, *, minimum, threshold, reason):
    if not samples:
        return
    size = len(samples)
    total = sum(opportunities for opportunities, _ in samples)
    waste = sum(wasted for _, wasted in samples)
    rate = waste / total
    trip = size >= minimum and rate > threshold
    for rule_id in ids:
        conn.execute("""INSERT INTO rule_health VALUES (?, ?, ?, ?, ?, ?)
                     ON CONFLICT(rule_id) DO UPDATE SET
                         enabled=MIN(rule_health.enabled, excluded.enabled),
                         direct_waste_rate=excluded.direct_waste_rate, sample_count=excluded.sample_count,
                         disabled_reason=COALESCE(rule_health.disabled_reason, excluded.disabled_reason),
                         updated_at=excluded.updated_at""",
                     (rule_id, int(not trip), rate, size, reason if trip else None, utc_now()))


def update_health(conn):
    compiler = _recent(conn, {"compiler"}, "injected_symbols", "injected_symbols-used_symbols")
    healer = _recent(conn, set(_HEALER) | {"healer"}, "healer_fixes", "healer_edit_mismatches")
    _update(conn, ("compiler",), compiler, minimum=_WINDOW, threshold=0.60,
            reason="Unreferenced injections exceeded 60% across ten measured runs")
    _update(conn, _HEALER, healer, minimum=1, threshold=0.10,
            reason="Post-healing edit mismatches exceeded 10%")
    return [row[0] for row in conn.execute("SELECT rule_id FROM rule_health WHERE enabled=0 ORDER BY rule_id")]
