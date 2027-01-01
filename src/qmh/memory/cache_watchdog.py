"""Read bounded transcript tails and per-session cache counters."""

import json
import math
import os
import time
from datetime import datetime
from pathlib import Path

from ..safety import atomic_json, file_lock, read_json

IDLE_SECONDS = 50 * 60
TAIL_BYTES = 256 * 1024
USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


def _object(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    if type(value) in (int, float) and 0 <= value <= 10**15 and math.isfinite(value):
        return value
    return None


def _numeric_fields(data, names):
    return {name: _number(data.get(name)) for name in names if name in data}


def codex_usage(usage):
    tokens = _number(usage.get("input_tokens"))
    cached = _number(usage.get("cached_input_tokens")) or 0
    written = _number(usage.get("cache_write_input_tokens")) or 0
    return {"input_tokens": max(0, tokens - cached - written) if tokens is not None else None,
            "cache_read_input_tokens": cached, "cache_creation_input_tokens": written,
            "output_tokens": _number(usage.get("output_tokens"))}


def _codex_rates(payload):
    result = {}
    for kind in ("primary", "secondary"):
        window = _object(payload.get(kind))
        key = {300: "five_hour", 10080: "seven_day"}.get(window.get("window_minutes"))
        if key:
            result[key] = {"used_percentage": window.get("used_percent"), "resets_at": window.get("resets_at")}
    return result


def tail_usage(transcript):
    if not isinstance(transcript, str) or not transcript:
        return {}
    try:
        with Path(transcript).expanduser().open("rb") as stream:
            offset = max(0, stream.seek(0, os.SEEK_END) - TAIL_BYTES)
            stream.seek(offset)
            lines = stream.read(TAIL_BYTES).split(b"\n")
    except FileNotFoundError:
        return {}
    for line in reversed(lines[bool(offset):]):
        try:
            entry = _object(json.loads(line))
        except (ValueError, UnicodeError):
            continue
        payload = _object(entry.get("payload"))
        additional = {}
        if entry.get("type") == "assistant" and not entry.get("isSidechain"):
            message = _object(entry.get("message"))
            counters = _numeric_fields(_object(message.get("usage")), USAGE_KEYS)
        elif entry.get("type") == "event_msg" and payload.get("type") == "token_count":
            message = {}
            info = _object(payload.get("info"))
            counters = codex_usage(_object(info.get("last_token_usage")))
            additional = {"context_window_size": _number(info.get("model_context_window")),
                          "rate_limits": _codex_rates(_object(payload.get("rate_limits")))}
        else:
            continue
        if not any(counters.values()):
            continue
        stamp = entry.get("timestamp")
        try:
            activity = datetime.fromisoformat(stamp).timestamp() if isinstance(stamp, str) else None
        except ValueError:
            activity = None
        return {**additional, "current_usage": counters, "last_response_at": activity,
                "model": message.get("model") if isinstance(message.get("model"), str) else None}
    return {}


def snapshot(payload, now):
    context = _object(payload.get("context_window"))
    cache_payload = _object(payload.get("prompt_cache"))
    cache = _numeric_fields(cache_payload, ("recache_tokens_if_cold", "expires_at", "hit_ratio"))
    if isinstance(cache_payload.get("warm"), bool):
        cache["warm"] = cache_payload["warm"]
    rates = _object(payload.get("rate_limits"))
    return {"observed_at": now, "context_window_size": _number(context.get("context_window_size")),
            "total_input_tokens": _number(context.get("total_input_tokens")),
            "current_usage": _numeric_fields(_object(context.get("current_usage")), USAGE_KEYS),
            "has_current_usage": "current_usage" in context,
            "prompt_cache": cache,
            "rate_limits": {name: _numeric_fields(rates[name], ("used_percentage", "resets_at"))
                             for name in ("five_hour", "seven_day") if isinstance(rates.get(name), dict)}}


def hit_percent(payload):
    status = snapshot(payload, 0)
    ratio = status["prompt_cache"].get("hit_ratio")
    if ratio is not None and ratio <= 1:
        return round(100 * ratio)
    usage = status["current_usage"] or tail_usage(payload.get("transcript_path")).get("current_usage", {})
    counters = [usage.get(key) for key in USAGE_KEYS[:-1]]
    if all(value is not None for value in counters) and sum(counters):
        return round(100 * counters[-1] / sum(counters))
    return None


def capture(project, session, payload):
    now = time.time()
    status = snapshot(payload, now)
    directory = project.session_dir(session, create=True)
    state = project.state()
    for parent in (directory, state):
        with file_lock(parent / "statusline.lock"):
            path = parent / "statusline.json"
            previous = read_json(path, default={})
            if previous.get("observed_at", 0) <= now:
                atomic_json(path, {**status, "session": directory.name})


def session_status(project, session):
    try:
        return read_json(project.session_dir(session) / "statusline.json", default={})
    except FileNotFoundError:
        return {}


def assess(status, transcript=None, *, now=None):
    now = time.time() if now is None else now
    tail = tail_usage(transcript)
    usage = _object(status.get("current_usage"))
    activity = tail.get("last_response_at")
    tail_is_newer = activity is not None and activity > status.get("observed_at", 0)
    total = _number(status.get("total_input_tokens"))
    if tail_is_newer or (total is None and not usage and not status.get("has_current_usage")):
        usage = _object(tail.get("current_usage"))
        total = None
    if total is None and usage:
        total = sum(_number(usage.get(key)) or 0 for key in USAGE_KEYS[:-1])
    window = _number(status.get("context_window_size")) or _number(tail.get("context_window_size"))
    limit = min(int(window * 0.2), 60_000) if window else None
    cache = _object(status.get("prompt_cache"))
    expiry = _number(cache.get("expires_at"))
    return {"used_tokens": total, "split_at": limit,
            "split_recommended": limit is not None and total is not None and total >= limit,
            "idle": activity is not None and now - activity >= IDLE_SECONDS,
            "cache_expiring": not tail_is_newer and expiry is not None and expiry - now <= 300,
            "recache_tokens_if_cold": cache.get("recache_tokens_if_cold"),
            "rate_limits": _object(status.get("rate_limits")) or _object(tail.get("rate_limits"))}


def advisory(assessment):
    if assessment["split_recommended"]:
        return (f"QMH: context is {assessment['used_tokens']:,} tokens "
                f"(handoff threshold {assessment['split_at']:,}); consider a new session with qmh handoff.")
    if assessment["idle"] or assessment["cache_expiring"]:
        cost = assessment["recache_tokens_if_cold"]
        suffix = f" Resuming may recache {cost:,} tokens." if cost else ""
        return "QMH: the prompt cache is near expiry or cold." + suffix
    return ""
