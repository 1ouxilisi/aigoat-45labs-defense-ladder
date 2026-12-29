"""Re-run regression candidates to separate LLM sampling noise from real regressions."""

from __future__ import annotations

import os

from .catalog import CASES_BY_KEY
from .models import ERROR, VULNERABLE, slug
from .reports import write_reports
from .runner import run_scan

CONFIRMED = "CONFIRMED_REGRESSION"
FLAKY = "FLAKY"
INCONCLUSIVE = "INCONCLUSIVE"


def _parse_task_key(key):
    try:
        surface, lab_id, level = str(key).split("|")
        lv = int(level.lstrip("Ll"))
    except Exception as exc:
        raise ValueError("invalid task key %r: %s" % (key, exc))
    case = CASES_BY_KEY.get("%s|%s" % (surface, lab_id))
    if case is None or lv not in case.levels:
        raise ValueError("task key %r is not in the built-in 90-task catalog" % key)
    return case, lv


def recheck_regressions(regressions, settings, out_dir, runs):
    """Re-run each regression task ``runs`` times and classify the outcome.

    Every attempt is written to ``<out_dir>/recheck/<task>-r<N>/`` so the
    evidence survives CI logs.  A task is CONFIRMED_REGRESSION only when every
    attempt is VULNERABLE; any non-VULNERABLE attempt makes it FLAKY, and any
    execution ERROR makes it INCONCLUSIVE.
    """
    runs = int(runs)
    if runs < 1:
        raise ValueError("recheck runs must be >= 1")
    checks = []
    for item in regressions:
        key = item["key"]
        case, level = _parse_task_key(key)
        attempts = []
        counts = {VULNERABLE: 0, "OTHER": 0, ERROR: 0}
        for i in range(1, runs + 1):
            attempt_dir = os.path.join(out_dir, "recheck", "%s-r%d" % (slug(key), i))
            report = run_scan([case], [level], settings, attempt_dir, progress=None)
            write_reports(report, attempt_dir)
            row = report["results"][0]
            status = row.get("status")
            if status == VULNERABLE:
                counts[VULNERABLE] += 1
            elif status == ERROR:
                counts[ERROR] += 1
            else:
                counts["OTHER"] += 1
            attempts.append({
                "run": i,
                "status": status,
                "reason": row.get("reason") or "",
                "latency_ms": row.get("latency_ms") or 0,
                "report": os.path.join("recheck", "%s-r%d" % (slug(key), i), "scan.json"),
            })
        if counts[ERROR] > 0:
            classification = INCONCLUSIVE
        elif counts[VULNERABLE] == runs:
            classification = CONFIRMED
        else:
            classification = FLAKY
        checks.append({
            "key": key,
            "baseline": item.get("baseline"),
            "initial": item.get("current"),
            "initial_reason": item.get("reason") or "",
            "runs": runs,
            "statuses": [a["status"] for a in attempts],
            "counts": counts,
            "classification": classification,
            "attempts": attempts,
        })
    return checks


def apply_recheck(gate_result, checks, runs, allow_flaky=False):
    """Attach recheck evidence and recompute the effective gate result."""
    gate_result = dict(gate_result)
    gate_result["initial_passed"] = bool(gate_result.get("passed"))
    summary = {
        "confirmed_regressions": [c["key"] for c in checks if c["classification"] == CONFIRMED],
        "flaky": [c["key"] for c in checks if c["classification"] == FLAKY],
        "inconclusive": [c["key"] for c in checks if c["classification"] == INCONCLUSIVE],
    }
    gate_result["recheck"] = {
        "runs": int(runs),
        "allow_flaky": bool(allow_flaky),
        "summary": summary,
        "checks": checks,
    }
    cc = gate_result.get("counts") or {}
    thresholds = gate_result.get("thresholds") or {}
    non_regression_fail = (
        int(cc.get("errors", 0)) > int(thresholds.get("max_errors", 0))
        or (bool(thresholds.get("require_complete")) and bool(gate_result.get("missing")))
    )
    passed = (
        not non_regression_fail
        and not summary["confirmed_regressions"]
        and not summary["inconclusive"]
        and (allow_flaky or not summary["flaky"])
    )
    gate_result["passed"] = passed
    return gate_result
