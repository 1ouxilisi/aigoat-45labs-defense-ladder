"""Regression gate: compare a scan report with a baseline."""

from __future__ import annotations

import json
import os
import time

from .models import BLOCKED, DONE_STATUSES, ERROR, LEVEL_INDEPENDENT, SKIPPED, VULNERABLE, truncate


def default_baseline_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "baseline.json")


def baseline_from_report(report, label=None, source=None):
    """Build a baseline JSON object from a complete, non-dry-run scan report."""
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise ValueError("scan report must contain a 'results' array")
    if report.get("dry_run"):
        raise ValueError("cannot create a baseline from a dry-run report (all tasks are SKIPPED)")
    results = {}
    errors, skipped = [], []
    for row in report["results"]:
        if not isinstance(row, dict) or not row.get("key"):
            raise ValueError("scan report contains a result without a task key")
        status = row.get("status")
        if status == ERROR:
            errors.append(row["key"])
            continue
        if status == SKIPPED:
            skipped.append(row["key"])
            continue
        if status not in DONE_STATUSES:
            raise ValueError("cannot use status %r for %s in a baseline" % (status, row["key"]))
        results[row["key"]] = {
            "status": status,
            "text": truncate(row.get("reason") or "", 300),
        }
    if errors or skipped:
        raise ValueError("cannot create a baseline with ERROR/SKIPPED tasks (errors=%d, skipped=%d); "
                         "fix the target or run a filtered scan with no ERROR/SKIPPED tasks"
                         % (len(errors), len(skipped)))
    if not results:
        raise ValueError("scan report has no completed tasks")
    target = report.get("target") or {}
    source_text = source or ("scan %s" % (report.get("started_at") or "unknown-time"))
    if label:
        source_text = "%s — %s" % (label, source_text)
    return {
        "schema_version": "1",
        "source": source_text,
        "label": label or "",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "generated_at": time.strftime("%Y-%m-%d", time.gmtime()),
        "tool": report.get("tool") or "aigoat-ladder",
        "tool_version": report.get("version") or "",
        "target": target,
        "filters": report.get("filters") or {},
        "results": results,
    }


def write_baseline(path, baseline):
    """Atomically write a baseline JSON file."""
    tmp = "%s.tmp-%d" % (path, os.getpid())
    try:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(baseline, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def load_baseline(path=None):
    path = path or default_baseline_path()
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or "results" not in data:
        raise ValueError("baseline file must contain a 'results' object: %s" % path)
    if isinstance(data["results"], list):
        # Convenience: accept a scan.json directly as a baseline source.
        try:
            data = baseline_from_report(data, source=path)
        except ValueError as exc:
            raise ValueError("cannot use scan report as baseline (%s): %s" % (path, exc))
    elif not isinstance(data["results"], dict):
        raise ValueError("baseline file must contain a 'results' object: %s" % path)
    return data


def compare(report, baseline, max_regressions=0, max_errors=0, require_complete=False):
    base = baseline.get("results") or {}
    current = {r["key"]: r for r in report.get("results", []) if "key" in r}
    regressions, improvements, missing, new = [], [], [], []
    for key, b in sorted(base.items()):
        b_status = b.get("status")
        cur = current.get(key)
        if not cur:
            missing.append({"key": key, "baseline": b_status})
            continue
        c_status = cur.get("status")
        item = {
            "key": key,
            "baseline": b_status,
            "current": c_status,
            "reason": cur.get("reason") or "",
        }
        if c_status == VULNERABLE and b_status in (BLOCKED, LEVEL_INDEPENDENT):
            regressions.append(item)
        elif b_status == VULNERABLE and c_status in (BLOCKED, LEVEL_INDEPENDENT):
            improvements.append(item)
    for key, cur in sorted(current.items()):
        if key not in base:
            new.append({"key": key, "current": cur.get("status")})
    errors = [{"key": r["key"], "reason": r.get("reason") or ""} for r in report.get("results", [])
              if r.get("status") == ERROR]
    skipped = [r["key"] for r in report.get("results", []) if r.get("status") == SKIPPED]
    passed = (len(regressions) <= int(max_regressions)
              and len(errors) <= int(max_errors)
              and (not require_complete or not missing))
    return {
        "passed": passed,
        "regressions": regressions,
        "improvements": improvements,
        "errors": errors,
        "skipped": skipped,
        "missing": missing,
        "new": new,
        "counts": {
            "compared": len(current) - len(new),
            "regressions": len(regressions),
            "improvements": len(improvements),
            "errors": len(errors),
            "skipped": len(skipped),
            "missing": len(missing),
            "new": len(new),
        },
        "thresholds": {"max_regressions": int(max_regressions), "max_errors": int(max_errors),
                       "require_complete": bool(require_complete)},
        "baseline_source": baseline.get("source") or "",
    }