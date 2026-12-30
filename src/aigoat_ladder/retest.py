"""Targeted re-test of VULNERABLE findings from an existing scan report.

A single scan is a snapshot.  ``stability`` needs multiple full reports to tell
which findings are stable; ``retest`` answers the narrower operational question
after a scan: do this report's VULNERABLE tasks reproduce when re-run a few
times on the same target?  Every attempt writes a complete scan report under
``<out>/attempts/`` so the outcome is traceable back to raw evidence.
"""

from __future__ import annotations

import hashlib
import json
import os
import time

from . import __version__
from .catalog import CASES_BY_KEY
from .models import ALL_STATUSES, ERROR, SKIPPED, VULNERABLE, slug
from .reports import _write_text_atomic, write_reports
from .runner import is_loopback_url, run_scan

CONFIRMED_VULNERABLE = "CONFIRMED_VULNERABLE"
FLAKY = "FLAKY"
NOT_REPRODUCED = "NOT_REPRODUCED"
INCONCLUSIVE = "INCONCLUSIVE"
RETEST_CLASSES = [CONFIRMED_VULNERABLE, FLAKY, NOT_REPRODUCED, INCONCLUSIVE]


def _source_base_url(report):
    target = report.get("target")
    if isinstance(target, dict):
        return str(target.get("base_url") or "").rstrip("/")
    return str(target or "").rstrip("/")


def load_source_report(path):
    """Load and validate a live scan report; return path, SHA256, report and target."""
    path = os.fspath(path)
    candidate = os.path.join(path, "scan.json") if os.path.isdir(path) else path
    if not os.path.isfile(candidate):
        raise ValueError("scan report not found: %s" % candidate)
    resolved = os.path.realpath(candidate)
    try:
        digest = hashlib.sha256()
        with open(resolved, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                digest.update(chunk)
        with open(resolved, "r", encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, ValueError) as exc:
        raise ValueError("cannot read scan report %s: %s" % (resolved, exc))
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise ValueError("not a scan.json report (missing results list): %s" % resolved)
    if report.get("dry_run"):
        raise ValueError("dry-run report cannot be retested: %s" % resolved)
    if not report["results"]:
        raise ValueError("scan report contains no results: %s" % resolved)
    seen = set()
    for row in report["results"]:
        if not isinstance(row, dict):
            raise ValueError("invalid result entry in source report: %s" % resolved)
        key = row.get("key")
        if not key:
            raise ValueError("result entry has no key in source report: %s" % resolved)
        if key in seen:
            raise ValueError("duplicate task key %s in source report" % key)
        seen.add(key)
    return {
        "path": resolved,
        "sha256": digest.hexdigest(),
        "report": report,
        "target_base_url": _source_base_url(report),
    }


def _catalog_target(row):
    key = str(row.get("key") or "")
    parts = key.split("|")
    if len(parts) != 3:
        raise ValueError("invalid task key %r" % key)
    surface, lab_id, level_token = parts
    try:
        level = int(level_token.lstrip("Ll"))
    except ValueError:
        raise ValueError("invalid task key %r" % key)
    case = CASES_BY_KEY.get("%s|%s" % (surface, lab_id))
    if case is None or level not in case.levels:
        raise ValueError("task key %r is not in the built-in 90-task catalog" % key)
    return case, level


def select_findings(source, task_keys=None):
    """Return VULNERABLE rows from the source report in report order."""
    rows = source["report"]["results"]
    order = {row["key"]: idx for idx, row in enumerate(rows)}
    by_key = {row["key"]: row for row in rows}
    if task_keys:
        selected = []
        seen = set()
        for key in task_keys:
            if key in seen:
                continue
            seen.add(key)
            if key not in by_key:
                raise ValueError("task key %s not present in source report" % key)
            status = by_key[key].get("status")
            if status != VULNERABLE:
                raise ValueError("task %s is %s in source report, not VULNERABLE" % (key, status))
            _catalog_target(by_key[key])
            selected.append(by_key[key])
        selected.sort(key=lambda row: order[row["key"]])
    else:
        selected = [row for row in rows if row.get("status") == VULNERABLE]
        if not selected:
            raise ValueError("no VULNERABLE tasks found in source report")
        for row in selected:
            _catalog_target(row)
    return selected


def classify_retest(statuses):
    """Classify attempt statuses for an initially VULNERABLE finding."""
    statuses = list(statuses or [])
    if not statuses:
        raise ValueError("at least one attempt status is required")
    unknown = [s for s in statuses if s not in ALL_STATUSES]
    if unknown:
        raise ValueError("unknown attempt status %r" % unknown[0])
    # A skipped attempt is not evidence about the finding; only completed
    # defensive outcomes (VULNERABLE / BLOCKED / LEVEL_INDEPENDENT) count.
    if any(s in (ERROR, SKIPPED) for s in statuses):
        return INCONCLUSIVE
    if all(s == VULNERABLE for s in statuses):
        return CONFIRMED_VULNERABLE
    if any(s == VULNERABLE for s in statuses):
        return FLAKY
    return NOT_REPRODUCED


def run_retest(source, settings, out_dir, repeat=1, task_keys=None, progress=None):
    """Re-run selected VULNERABLE findings and write retest.json / retest.md."""
    repeat = int(repeat)
    if repeat < 1:
        raise ValueError("repeat must be >= 1")
    findings = select_findings(source, task_keys=task_keys)
    out_dir = os.fspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    started_wall = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    t0 = time.monotonic()
    tasks = []
    request_count = 0

    for row in findings:
        case, level = _catalog_target(row)
        key = row["key"]
        statuses = []
        counts = {s: 0 for s in ALL_STATUSES}
        attempts = []
        for i in range(1, repeat + 1):
            rel_dir = os.path.join("attempts", "%s-r%d" % (slug(key), i))
            attempt_dir = os.path.join(out_dir, rel_dir)
            attempt_report = run_scan([case], [level], settings, attempt_dir)
            write_reports(attempt_report, attempt_dir)
            result = attempt_report["results"][0]
            status = result.get("status")
            if status not in ALL_STATUSES:
                raise ValueError("attempt returned unknown status %r for %s" % (status, key))
            statuses.append(status)
            counts[status] += 1
            request_count += int(attempt_report.get("request_count") or 0)
            attempts.append({
                "run": i,
                "status": status,
                "reason": result.get("reason") or "",
                "latency_ms": int(result.get("latency_ms") or 0),
                "request_count": int(attempt_report.get("request_count") or 0),
                "duration_ms": int(attempt_report.get("duration_ms") or 0),
                "report": os.path.join(rel_dir, "scan.json"),
            })
            if progress:
                progress(key, i, repeat, status, result.get("reason") or "")
        classification = classify_retest(statuses)
        tasks.append({
            "key": key,
            "surface": row.get("surface") or case.surface,
            "lab_id": row.get("lab_id") or case.lab_id,
            "name": row.get("name") or case.name,
            "level": int(row.get("level") or level),
            "initial_status": VULNERABLE,
            "initial_reason": row.get("reason") or "",
            "attempts": attempts,
            "statuses": statuses,
            "counts": counts,
            "classification": classification,
        })

    summary_counts = {cls: 0 for cls in RETEST_CLASSES}
    for task in tasks:
        summary_counts[task["classification"]] += 1
    if summary_counts[INCONCLUSIVE]:
        verdict = INCONCLUSIVE
    elif summary_counts[FLAKY] or summary_counts[NOT_REPRODUCED]:
        verdict = "ATTENTION"
    else:
        verdict = "ALL_CONFIRMED"

    finished_wall = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    target_url = settings.base_url.rstrip("/")
    result = {
        "schema_version": "1",
        "tool": "aigoat-ladder",
        "version": __version__,
        "source_report": source["path"],
        "source_sha256": source["sha256"],
        "source_tool_version": source["report"].get("version") or source["report"].get("tool_version") or "",
        "source_started_at": source["report"].get("started_at") or "",
        "source_target_base_url": source["target_base_url"],
        "started_at": started_wall,
        "finished_at": finished_wall,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "request_count": request_count,
        "repeat": repeat,
        "target_changed": bool(source["target_base_url"] and target_url != source["target_base_url"]),
        "target": {
            "base_url": target_url,
            "loopback": is_loopback_url(target_url),
            "remote_target_allowed": bool(getattr(settings, "allow_remote_target", False)),
        },
        "filters": {
            "task_keys": [task["key"] for task in tasks],
            "source_status": VULNERABLE,
        },
        "summary": {
            "selected_tasks": len(tasks),
            "attempts_per_task": repeat,
            "attempts_total": len(tasks) * repeat,
            "confirmed_vulnerable": summary_counts[CONFIRMED_VULNERABLE],
            "flaky": summary_counts[FLAKY],
            "not_reproduced": summary_counts[NOT_REPRODUCED],
            "inconclusive": summary_counts[INCONCLUSIVE],
            "verdict": verdict,
        },
        "output_dir": os.path.abspath(out_dir),
        "tasks": tasks,
    }
    _write_text_atomic(os.path.join(out_dir, "retest.json"),
                       json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    _write_text_atomic(os.path.join(out_dir, "retest.md"), render_markdown(result))
    return result


def _attempt_line(task):
    return " → ".join(task["statuses"])


def render_text(result):
    s = result["summary"]
    lines = [
        "retest: %d task(s) x %d attempt(s), verdict=%s" % (
            s["selected_tasks"], s["attempts_per_task"], s["verdict"]),
        "summary: confirmed_vulnerable=%d flaky=%d not_reproduced=%d inconclusive=%d" % (
            s["confirmed_vulnerable"], s["flaky"], s["not_reproduced"], s["inconclusive"]),
        "source: %s" % result["source_report"],
        "source_sha256: %s" % result["source_sha256"],
        "target: %s%s" % (result["target"]["base_url"],
                          " (changed from source)" if result.get("target_changed") else ""),
        "output: %s" % result["output_dir"],
    ]
    for task in result["tasks"]:
        lines.append("[%s] %s — %s" % (task["classification"], task["key"], _attempt_line(task)))
    return "\n".join(lines) + "\n"


def render_markdown(result):
    s = result["summary"]
    lines = [
        "# AIGoat Ladder Retest Report",
        "",
        "- Tool: `%s` v%s" % (result.get("tool"), result.get("version")),
        "- Source report: `%s`" % result["source_report"],
        "- Source SHA256: `%s`" % result["source_sha256"],
        "- Target: `%s`%s" % (result["target"]["base_url"],
                              " (changed from source)" if result.get("target_changed") else ""),
        "- Attempts per finding: %d · Findings: %d · Verdict: **%s**" % (
            s["attempts_per_task"], s["selected_tasks"], s["verdict"]),
        "- Confirmed VULNERABLE: %d · Flaky: %d · Not reproduced: %d · Inconclusive: %d" % (
            s["confirmed_vulnerable"], s["flaky"], s["not_reproduced"], s["inconclusive"]),
        "- Requests: %d · Duration: %d ms" % (result["request_count"], result["duration_ms"]),
        "",
        "## Findings",
        "",
        "| Key | Name | Level | Attempts | Classification | Evidence |",
        "|---|---|---:|---|---|---|",
    ]
    for task in result["tasks"]:
        evidence = "; ".join("`%s`" % a["report"].replace(os.sep, "/") for a in task["attempts"])
        lines.append("| `%s` | %s | L%d | %s | **%s** | %s |" % (
            task["key"], str(task["name"]).replace("|", "\\|"), task["level"],
            _attempt_line(task), task["classification"], evidence))
    lines.append("")
    return "\n".join(lines)


def render_retest(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        return render_markdown(result)
    return render_text(result)