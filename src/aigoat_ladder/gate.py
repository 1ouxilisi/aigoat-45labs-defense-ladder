"""Regression gate: compare a scan report with a baseline."""

from __future__ import annotations

import json
import os

from .models import BLOCKED, ERROR, LEVEL_INDEPENDENT, SKIPPED, VULNERABLE


def default_baseline_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "baseline.json")


def load_baseline(path=None):
    path = path or default_baseline_path()
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if "results" not in data or not isinstance(data["results"], dict):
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