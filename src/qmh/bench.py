"""Counterbalanced paired runs in disposable copies of the same Git revision."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from .safety import atomic_json, read_json


def _metric(value):
    if not isinstance(value, dict):
        raise ValueError("Driver did not return measurements")
    required = ("total_turns", "input_tokens", "cache_read_tokens", "output_tokens")
    keys = (*required, *(key for key in ("quota_tokens", "orientation_turns", "healer_fixes", "healer_edit_mismatches",
                                          "injected_symbols", "used_symbols") if key in value))
    for field in keys:
        if type(value.get(field)) is not int or value[field] < 0:
            raise ValueError(f"Driver measurement {field} must be a nonnegative integer")
    if type(value.get("tests_passed")) is not bool:
        raise ValueError("Driver must report tests_passed as a boolean")
    for observed, opportunities in (("healer_edit_mismatches", "healer_fixes"), ("used_symbols", "injected_symbols")):
        if observed in value and opportunities in value and value[observed] > value[opportunities]:
            raise ValueError(f"Driver measurement {observed} exceeds {opportunities}")
    return {key: value[key] for key in (*keys, "tests_passed")}


def aggregate(rows):
    combined = {"A": [], "B": []}
    pairs = {}
    for row in rows:
        combined[row["arm"]].append(row.get("metrics"))
        pairs.setdefault((row["task"], row["rep"]), {})[row["arm"]] = row.get("metrics")
    completed = [pair for pair in pairs.values() if all(pair.get(arm) and pair[arm]["tests_passed"] for arm in ("A", "B"))]

    def reduction(key):
        if not completed or any(key not in pair[arm] for pair in completed for arm in ("A", "B")):
            return None
        baseline = sum(pair["A"][key] for pair in completed)
        return round(1 - sum(pair["B"][key] for pair in completed) / baseline, 6) if baseline else None

    def rate(values, observed, opportunities, *, unused=False):
        if not values or any(not value or observed not in value or opportunities not in value for value in values):
            return None
        total = sum(value[opportunities] for value in values)
        if not total:
            return None
        count = sum(value[observed] for value in values)
        return round((total - count if unused else count) / total, 6)

    return {"pairs": len(pairs), "both_passed": len(completed),
             "pass_rate": {arm: sum(bool(item and item["tests_passed"]) for item in values) / len(values) if values else None
                           for arm, values in combined.items()},
             "turn_reduction": reduction("total_turns"), "orientation_turn_reduction": reduction("orientation_turns"),
             "measured_quota_reduction": reduction("quota_tokens"),
             "healer_edit_mismatch_rate": {arm: rate(values, "healer_edit_mismatches", "healer_fixes")
                                           for arm, values in combined.items()},
             "unused_injection_rate": {arm: rate(values, "used_symbols", "injected_symbols", unused=True)
                                       for arm, values in combined.items()}}


def run(project, manifest_path, *, repetitions=3, result_path=None):
    if not project.explicit or not project.common:
        raise PermissionError("Benchmarking needs a trusted Git worktree")
    manifest = read_json(manifest_path)
    tasks = manifest.get("tasks")
    driver = manifest.get("driver")
    if not isinstance(tasks, list) or not tasks or not isinstance(driver, list) or not driver or any(
        not isinstance(word, str) or not word for word in driver
    ):
        raise ValueError("Benchmark manifest requires tasks and a driver argv array")
    if type(repetitions) is not int or not 1 <= repetitions <= 10:
        raise ValueError("Benchmark repetitions must be between 1 and 10")
    timeout = manifest.get("timeout", 900)
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("Invalid benchmark driver timeout")
    seen = set()
    for task in tasks:
        name = task.get("id")
        if not isinstance(name, str) or not name or name in seen or not isinstance(task.get("prompt"), str) or not re.fullmatch(
            r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", task.get("revision", "")
        ):
            raise ValueError("Each task needs a unique ID, prompt, and full Git revision")
        seen.add(name)
    rows = []
    from .adapters.claude_code import ENTRYPOINT

    git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    for task_index, task in enumerate(tasks):
        for rep in range(repetitions):
            for arm in ("AB" if (rep + task_index) % 2 == 0 else "BA"):
                with tempfile.TemporaryDirectory(prefix=".qmh-bench-", dir=Path.home()) as directory:
                    base = Path(directory)
                    checkout = base / "checkout"
                    subprocess.run(["git", "-c", "core.hooksPath=" + str(base / "no-hooks"), "clone", "-q",
                                    "--no-hardlinks", "--no-checkout", "--", str(project.root), str(checkout)],
                                   env=git_env, check=True, timeout=120)
                    subprocess.run(["git", "-c", "core.hooksPath=" + str(base / "no-hooks"), "checkout", "-q",
                                    "--detach", task["revision"]], cwd=checkout, env=git_env, check=True, timeout=120)
                    home = base / "home"
                    home.mkdir()
                    env = {**git_env, "HOME": str(home), "USERPROFILE": str(home), "XDG_DATA_HOME": str(base / "data"),
                           "XDG_CACHE_HOME": str(base / "cache"), "XDG_CONFIG_HOME": str(base / "config"),
                           "QMH_CONFIG_DIR": str(base / "config/qmh"),
                           "CLAUDE_CONFIG_DIR": str(base / "claude"),
                           "CODEX_HOME": str(base / "codex"), "QMH_BENCH_ARM": arm,
                           "QMH_BENCH_TASK": task["id"], "QMH_BENCH_REP": str(rep + 1),
                           "QMH_BENCH_PROMPT": task["prompt"]}
                    row = {"task": task["id"], "rep": rep + 1, "arm": arm}
                    host = task.get("host", "claude_code")
                    if arm == "B":
                        for args in (["trust"], ["init", "--host", host]):
                            subprocess.run([sys.executable, "-I", "-S", ENTRYPOINT, *args], cwd=checkout,
                                           env=env, check=True, stdout=subprocess.DEVNULL, timeout=120)
                    try:
                        with tempfile.TemporaryFile() as output:
                            result = subprocess.run(driver, cwd=checkout, env=env, stdin=subprocess.DEVNULL,
                                                    stdout=output, timeout=timeout, check=False)
                            output.seek(0)
                            data = output.read(65_537)
                        if result.returncode != 0 or len(data) > 65_536:
                            raise ValueError(f"Driver exit={result.returncode} or oversized output")
                        row["metrics"] = _metric(json.loads(data))
                    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                        row["error"] = type(exc).__name__
                    rows.append(row)
                    if result_path is not None:
                        atomic_json(result_path, {"runs": rows, "summary": aggregate(rows)})
    return {"runs": rows, "summary": aggregate(rows)}
