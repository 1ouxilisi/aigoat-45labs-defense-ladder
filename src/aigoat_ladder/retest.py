"""Targeted re-test of VULNERABLE findings from an existing scan report.

A single scan is a snapshot.  ``stability`` needs multiple full reports to tell
which findings are stable; ``retest`` answers the narrower operational question
after a scan: do this report's VULNERABLE tasks reproduce when re-run a few
times on the same target?  Every attempt writes a complete scan report under
``<out>/attempts/`` so the outcome is traceable back to raw evidence.

Outputs are resumable: a retest plan is written before the first request, and
``resume=True`` reuses completed attempts (VULNERABLE / BLOCKED /
LEVEL_INDEPENDENT) while re-running ERROR / SKIPPED attempts.  Existing v1.2.0
outputs without a plan file are migrated on first resume after validation.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import time

from . import __version__
from .catalog import CASES_BY_KEY
from .models import ALL_STATUSES, BLOCKED, ERROR, LEVEL_INDEPENDENT, SKIPPED, VULNERABLE, slug
from .reports import _write_text_atomic, write_reports
from .runner import is_loopback_url, run_scan

CONFIRMED_VULNERABLE = "CONFIRMED_VULNERABLE"
FLAKY = "FLAKY"
NOT_REPRODUCED = "NOT_REPRODUCED"
INCONCLUSIVE = "INCONCLUSIVE"
RETEST_CLASSES = [CONFIRMED_VULNERABLE, FLAKY, NOT_REPRODUCED, INCONCLUSIVE]
COMPLETED_STATUSES = {VULNERABLE, BLOCKED, LEVEL_INDEPENDENT}
PLAN_FILENAME = "retest-plan.json"


def _source_base_url(report):
    target = report.get("target")
    if isinstance(target, dict):
        return str(target.get("base_url") or "").rstrip("/")
    return str(target or "").rstrip("/")


def _now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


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


def _has_retest_artifacts(out_dir):
    if os.path.exists(os.path.join(out_dir, "retest.json")):
        return True
    if os.path.exists(os.path.join(out_dir, PLAN_FILENAME)):
        return True
    attempts_dir = os.path.join(out_dir, "attempts")
    try:
        return os.path.isdir(attempts_dir) and bool(os.listdir(attempts_dir))
    except OSError:
        return False


def _validate_plan_matches(plan, source, target_url, repeat, task_key_list):
    if plan.get("source_sha256") != source["sha256"]:
        raise ValueError("source report changed since this retest started (source_sha256 mismatch)")
    if int(plan.get("repeat") or 0) != repeat:
        raise ValueError("--repeat %d differs from existing retest plan repeat=%s; use a new --out"
                         % (repeat, plan.get("repeat")))
    plan_target = str((plan.get("target") or {}).get("base_url") or plan.get("target_base_url") or "").rstrip("/")
    if plan_target != target_url:
        raise ValueError("target %s differs from existing retest plan target %s; use a new --out"
                         % (target_url, plan_target))
    if list(plan.get("task_keys") or []) != task_key_list:
        raise ValueError("task selection differs from existing retest plan; use a new --out")


def _load_or_create_plan(out_dir, source, target_url, repeat, task_key_list, resume):
    plan_path = os.path.join(out_dir, PLAN_FILENAME)
    report_path = os.path.join(out_dir, "retest.json")
    exists_artifacts = _has_retest_artifacts(out_dir)

    if os.path.isfile(plan_path):
        if not resume:
            raise ValueError("output directory already contains a retest; pass --resume or choose a new --out")
        try:
            plan = _read_json(plan_path)
        except (OSError, ValueError) as exc:
            raise ValueError("cannot read existing retest plan %s: %s" % (plan_path, exc))
        if not isinstance(plan, dict):
            raise ValueError("invalid existing retest plan: %s" % plan_path)
        _validate_plan_matches(plan, source, target_url, repeat, task_key_list)
        history = plan.get("execution_history")
        if not isinstance(history, list):
            raise ValueError("invalid execution_history in %s" % plan_path)
        return plan, history, True

    if os.path.isfile(report_path):
        if not resume:
            raise ValueError("output directory already contains retest.json; pass --resume or choose a new --out")
        try:
            legacy = _read_json(report_path)
        except (OSError, ValueError) as exc:
            raise ValueError("cannot read existing retest.json: %s" % exc)
        if not isinstance(legacy, dict):
            raise ValueError("invalid existing retest.json")
        legacy_plan = {
            "source_sha256": legacy.get("source_sha256"),
            "repeat": legacy.get("repeat"),
            "target": legacy.get("target") or {},
            "task_keys": (legacy.get("filters") or {}).get("task_keys") or [],
        }
        _validate_plan_matches(legacy_plan, source, target_url, repeat, task_key_list)
        summary = legacy.get("summary") or {}
        history = legacy.get("execution_history")
        if not isinstance(history, list) or not history:
            history = [{
                "started_at": legacy.get("started_at") or "",
                "finished_at": legacy.get("finished_at") or "",
                "wall_duration_ms": int(legacy.get("duration_ms") or 0),
                "reused_attempts": 0,
                "executed_attempts": int(summary.get("attempts_total") or 0),
                "request_count": int(legacy.get("request_count") or 0),
                "migrated_from": "v1.2.0 retest.json",
            }]
        plan = {
            "schema_version": "1",
            "tool": "aigoat-ladder",
            "created_at": legacy.get("started_at") or _now_utc(),
            "source_report": source["path"],
            "source_sha256": source["sha256"],
            "source_tool_version": legacy.get("source_tool_version") or "",
            "source_started_at": legacy.get("source_started_at") or "",
            "target_base_url": target_url,
            "repeat": repeat,
            "task_keys": task_key_list,
            "execution_history": history,
        }
        return plan, history, True

    if exists_artifacts:
        if not resume:
            raise ValueError("output directory already contains retest artifacts; pass --resume or choose a new --out")
        raise ValueError("cannot resume: retest-plan.json is missing and retest.json is absent; existing attempts "
                         "are not enough to verify compatibility — use a new --out")

    plan = {
        "schema_version": "1",
        "tool": "aigoat-ladder",
        "created_at": _now_utc(),
        "source_report": source["path"],
        "source_sha256": source["sha256"],
        "source_tool_version": source["report"].get("version") or source["report"].get("tool_version") or "",
        "source_started_at": source["report"].get("started_at") or "",
        "target_base_url": target_url,
        "repeat": repeat,
        "task_keys": task_key_list,
        "execution_history": [],
    }
    return plan, [], False


def _write_plan(out_dir, plan):
    _write_text_atomic(os.path.join(out_dir, PLAN_FILENAME),
                       json.dumps(plan, ensure_ascii=False, indent=2) + "\n")


def _load_reusable_attempt(attempt_dir, rel_dir, run_no, key, target_url):
    report_path = os.path.join(attempt_dir, "scan.json")
    if not os.path.isfile(report_path):
        return None
    try:
        report = _read_json(report_path)
    except (OSError, ValueError) as exc:
        raise ValueError("cannot read existing attempt report %s: %s" % (report_path, exc))
    rows = report.get("results") if isinstance(report, dict) else None
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError("existing attempt report %s does not contain exactly one result" % report_path)
    result = rows[0]
    if result.get("key") != key:
        raise ValueError("existing attempt report %s is for %s, expected %s"
                         % (report_path, result.get("key"), key))
    attempt_target = _source_base_url(report)
    if attempt_target != target_url:
        raise ValueError("existing attempt report %s targets %s, expected %s"
                         % (report_path, attempt_target, target_url))
    status = result.get("status")
    if status not in ALL_STATUSES:
        raise ValueError("existing attempt report %s has unknown status %r" % (report_path, status))
    if status not in COMPLETED_STATUSES:
        return None
    return {
        "run": run_no,
        "status": status,
        "reason": result.get("reason") or "",
        "latency_ms": int(result.get("latency_ms") or 0),
        "request_count": int(report.get("request_count") or 0),
        "duration_ms": int(report.get("duration_ms") or 0),
        "report": os.path.join(rel_dir, "scan.json"),
        "reused": True,
    }


def run_retest(source, settings, out_dir, repeat=1, task_keys=None, progress=None, resume=False):
    """Re-run selected VULNERABLE findings and write retest reports.

    With ``resume=True``, completed attempts already present under ``<out>/attempts``
    are reused (zero requests) and only missing, ERROR or SKIPPED attempts run.
    """
    repeat = int(repeat)
    if repeat < 1:
        raise ValueError("repeat must be >= 1")
    findings = select_findings(source, task_keys=task_keys)
    out_dir = os.fspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    target_url = settings.base_url.rstrip("/")
    task_key_list = [row["key"] for row in findings]
    plan, history, resumed_existing = _load_or_create_plan(
        out_dir, source, target_url, repeat, task_key_list, bool(resume))
    if not resume and history:
        raise ValueError("output directory already contains retest history; pass --resume or choose a new --out")
    _write_plan(out_dir, plan)

    invocation_started = _now_utc()
    t0 = time.monotonic()
    tasks = []
    request_count = 0
    reused_total = 0
    executed_total = 0
    new_requests = 0

    for row in findings:
        case, level = _catalog_target(row)
        key = row["key"]
        statuses = []
        counts = {s: 0 for s in ALL_STATUSES}
        attempts = []
        for i in range(1, repeat + 1):
            rel_dir = os.path.join("attempts", "%s-r%d" % (slug(key), i))
            attempt_dir = os.path.join(out_dir, rel_dir)
            cached = None
            if resume:
                cached = _load_reusable_attempt(attempt_dir, rel_dir, i, key, target_url)
            if cached is not None:
                attempts.append(cached)
                status = cached["status"]
                statuses.append(status)
                counts[status] += 1
                request_count += cached["request_count"]
                reused_total += 1
                if progress:
                    progress(key, i, repeat, "%s (reused)" % status, cached["reason"])
                continue

            attempt_report = run_scan([case], [level], settings, attempt_dir)
            write_reports(attempt_report, attempt_dir)
            result = attempt_report["results"][0]
            status = result.get("status")
            if status not in ALL_STATUSES:
                raise ValueError("attempt returned unknown status %r for %s" % (status, key))
            statuses.append(status)
            counts[status] += 1
            attempt_requests = int(attempt_report.get("request_count") or 0)
            request_count += attempt_requests
            new_requests += attempt_requests
            executed_total += 1
            attempts.append({
                "run": i,
                "status": status,
                "reason": result.get("reason") or "",
                "latency_ms": int(result.get("latency_ms") or 0),
                "request_count": attempt_requests,
                "duration_ms": int(attempt_report.get("duration_ms") or 0),
                "report": os.path.join(rel_dir, "scan.json"),
                "reused": False,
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

    finished_wall = _now_utc()
    wall_ms = int((time.monotonic() - t0) * 1000)
    history.append({
        "started_at": invocation_started,
        "finished_at": finished_wall,
        "wall_duration_ms": wall_ms,
        "reused_attempts": reused_total,
        "executed_attempts": executed_total,
        "request_count": new_requests,
    })
    plan["execution_history"] = history
    _write_plan(out_dir, plan)

    result = {
        "schema_version": "1",
        "tool": "aigoat-ladder",
        "version": __version__,
        "source_report": source["path"],
        "source_sha256": source["sha256"],
        "source_tool_version": source["report"].get("version") or source["report"].get("tool_version") or "",
        "source_started_at": source["report"].get("started_at") or "",
        "source_target_base_url": source["target_base_url"],
        "started_at": plan.get("created_at") or invocation_started,
        "finished_at": finished_wall,
        "duration_ms": sum(int(entry.get("wall_duration_ms") or 0) for entry in history),
        "request_count": request_count,
        "repeat": repeat,
        "resumed": bool(resumed_existing),
        "reused_attempts": reused_total,
        "executed_attempts": executed_total,
        "execution_history": history,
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
    _write_text_atomic(os.path.join(out_dir, "retest.html"), render_html(result))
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
    if result.get("resumed") or result.get("reused_attempts"):
        lines.append("resume: reused_attempts=%d executed_attempts=%d" % (
            int(result.get("reused_attempts") or 0), int(result.get("executed_attempts") or 0)))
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
    ]
    if result.get("resumed") or result.get("reused_attempts"):
        lines.append("- Resume: reused attempts=%d · executed attempts=%d · invocations=%d" % (
            int(result.get("reused_attempts") or 0), int(result.get("executed_attempts") or 0),
            len(result.get("execution_history") or [])))
    lines += [
        "",
        "## Findings",
        "",
        "| Key | Name | Level | Attempts | Classification | Evidence |",
        "|---|---|---:|---|---|---|",
    ]
    for task in result["tasks"]:
        evidence = "; ".join(
            "`%s`%s" % (a["report"].replace(os.sep, "/"), " (reused)" if a.get("reused") else "")
            for a in task["attempts"])
        lines.append("| `%s` | %s | L%d | %s | **%s** | %s |" % (
            task["key"], str(task["name"]).replace("|", "\\|"), task["level"],
            _attempt_line(task), task["classification"], evidence))
    lines.append("")
    return "\n".join(lines)


_CLASS_CSS = {
    CONFIRMED_VULNERABLE: "bad",
    FLAKY: "warn",
    NOT_REPRODUCED: "neutral",
    INCONCLUSIVE: "err",
}
_STATUS_CSS = {
    VULNERABLE: "bad",
    BLOCKED: "good",
    LEVEL_INDEPENDENT: "neutral",
    ERROR: "err",
    SKIPPED: "muted",
}


def render_html(result):
    """Render a self-contained HTML retest report linking relative attempt evidence."""
    e = html.escape
    s = result["summary"]
    class_options = "".join('<option value="%s">%s</option>' % (e(c), e(c)) for c in RETEST_CLASSES)
    rows = []
    for task in result["tasks"]:
        cls = _CLASS_CSS.get(task["classification"], "muted")
        links = []
        for a in task["attempts"]:
            rel_scan = a["report"].replace("\\", "/")
            href = rel_scan.rsplit("/", 1)[0] + "/scan.html" if "/" in rel_scan else "scan.html"
            reused = ' <span class="reused">reused</span>' if a.get("reused") else ""
            links.append(
                '<a class="badge %s" href="%s" title="%s">r%d %s</a>%s' % (
                    _STATUS_CSS.get(a["status"], "muted"), e(href), e(a.get("reason") or ""),
                    int(a["run"]), e(a["status"]), reused))
        rows.append(
            '<tr data-class="%s"><td><code>%s</code></td><td>%s</td><td>L%s</td>'
            '<td class="attempts">%s</td><td><span class="badge %s">%s</span></td></tr>' % (
                e(task["classification"]), e(task["key"]), e(str(task["name"])), int(task["level"]),
                " ".join(links), cls, e(task["classification"])))
    history = result.get("execution_history") or []
    if len(history) > 1 or result.get("resumed"):
        resume_note = (
            '<p class="foot">Resume: reused attempts=%d · executed this invocation=%d · invocations=%d · '
            'duration and requests are cumulative across invocations.</p>' % (
                int(result.get("reused_attempts") or 0), int(result.get("executed_attempts") or 0),
                len(history)))
    else:
        resume_note = ""
    template = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AIGoat Ladder Retest Report</title>
<style>
:root{--bg:#f5f7fa;--card:#fff;--ink:#17212b;--muted:#64707d;--line:#dbe2ea;--bad:#b42318;--good:#16794a;--warn:#a15c00;--err:#7a271a;--blue:#0b63c5}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#0f1c2e;color:#fff;padding:26px 32px}header h1{margin:0 0 6px;font-size:24px}header .sub{color:#b9c7d8;font-size:13px}
main{max-width:1280px;margin:0 auto;padding:22px 24px 48px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}.card .n{font-size:26px;font-weight:700}.card .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.card.bad .n{color:var(--bad)}.card.good .n{color:var(--good)}.card.err .n{color:var(--err)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:18px}h2{margin:0 0 12px;font-size:16px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:8px 9px;text-align:left;vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em}
.badge{display:inline-block;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:700;white-space:nowrap;text-decoration:none}.badge.bad{background:#fee4e2;color:var(--bad)}.badge.good{background:#dcfae6;color:var(--good)}.badge.neutral{background:#e8eef6;color:#39516f}.badge.warn{background:#fff0d6;color:var(--warn)}.badge.err{background:#fde8e4;color:var(--err)}.badge.muted{background:#eef1f4;color:var(--muted)}
.attempts{max-width:360px}.reused{font-size:10px;color:var(--muted);margin-right:4px}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px}select,input{padding:7px 9px;border:1px solid var(--line);border-radius:7px;font:inherit;background:#fff}input{min-width:240px}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px}.meta{display:grid;grid-template-columns:max-content 1fr;gap:5px 14px;margin:0}.meta dt{color:var(--muted)}.meta dd{margin:0;overflow-wrap:anywhere}
.foot{color:var(--muted);font-size:12px;margin-top:10px}.hidden{display:none}
</style></head><body>
<header><h1>AIGoat Ladder Retest Report</h1><div class="sub">aigoat-ladder v__VER__ · target __TARGET__ · verdict __VERDICT__ · __STARTED__ → __FINISHED__ · __MS__ ms</div></header>
<main>
<div class="cards">
<div class="card bad"><div class="n">__CONFIRMED__</div><div class="l">Confirmed vulnerable</div></div>
<div class="card"><div class="n">__FLAKY__</div><div class="l">Flaky</div></div>
<div class="card"><div class="n">__NOTREPRO__</div><div class="l">Not reproduced</div></div>
<div class="card err"><div class="n">__INCONCLUSIVE__</div><div class="l">Inconclusive</div></div>
<div class="card"><div class="n">__TASKS__</div><div class="l">Findings</div></div>
<div class="card"><div class="n">__ATTEMPTS__</div><div class="l">Attempts ×__REPEAT__</div></div>
</div>
<section><h2>Run metadata</h2><dl class="meta">
<dt>Verdict</dt><dd><span class="badge __VERDICT_CSS__">__VERDICT__</span></dd>
<dt>Source report</dt><dd><code>__SOURCE__</code></dd>
<dt>Source SHA256</dt><dd><code>__SOURCE_SHA__</code></dd>
<dt>Target</dt><dd><code>__TARGET__</code>__TARGET_NOTE__</dd>
<dt>Requests · Duration</dt><dd>__REQUESTS__ requests · __MS__ ms</dd>
<dt>Started · Finished</dt><dd>__STARTED__ → __FINISHED__</dd>
</dl>__RESUME_NOTE__</section>
<section><h2>Findings</h2>
<div class="toolbar"><select id="f-class"><option value="">All classifications</option>__CLASS_OPTIONS__</select><input id="f-search" placeholder="Search key, name, status"></div>
<table><thead><tr><th>Key</th><th>Name</th><th>Level</th><th>Attempts</th><th>Classification</th></tr></thead><tbody id="rows">__ROWS__</tbody></table>
<p class="foot">Attempt badges link to the raw scan.html evidence under attempts/. ERROR and SKIPPED attempts make a finding INCONCLUSIVE and are re-run by the next --resume.</p></section>
</main>
<script>
const rows=[...document.querySelectorAll('#rows tr')];
function apply(){const c=document.getElementById('f-class').value,q=document.getElementById('f-search').value.toLowerCase();
for(const r of rows){const ok=(!c||r.dataset.class===c)&&(!q||r.textContent.toLowerCase().includes(q));r.classList.toggle('hidden',!ok);}}
for(const id of ['f-class','f-search'])document.getElementById(id).addEventListener('input',apply);
</script></body></html>"""
    verdict_css = {"ALL_CONFIRMED": "good", "ATTENTION": "warn", INCONCLUSIVE: "err"}.get(s["verdict"], "neutral")
    target_note = ' <span class="badge warn">changed from source</span>' if result.get("target_changed") else ""
    replacements = {
        "__VER__": e(str(result.get("version"))),
        "__TARGET__": e(str(result["target"]["base_url"])),
        "__TARGET_NOTE__": target_note,
        "__VERDICT__": e(str(s["verdict"])),
        "__VERDICT_CSS__": verdict_css,
        "__STARTED__": e(str(result.get("started_at"))),
        "__FINISHED__": e(str(result.get("finished_at"))),
        "__MS__": str(int(result.get("duration_ms") or 0)),
        "__CONFIRMED__": str(int(s.get("confirmed_vulnerable") or 0)),
        "__FLAKY__": str(int(s.get("flaky") or 0)),
        "__NOTREPRO__": str(int(s.get("not_reproduced") or 0)),
        "__INCONCLUSIVE__": str(int(s.get("inconclusive") or 0)),
        "__TASKS__": str(int(s.get("selected_tasks") or 0)),
        "__ATTEMPTS__": str(int(s.get("attempts_total") or 0)),
        "__REPEAT__": str(int(s.get("attempts_per_task") or 0)),
        "__SOURCE__": e(str(result["source_report"])),
        "__SOURCE_SHA__": e(str(result["source_sha256"])),
        "__REQUESTS__": str(int(result.get("request_count") or 0)),
        "__RESUME_NOTE__": resume_note,
        "__CLASS_OPTIONS__": class_options,
        "__ROWS__": "".join(rows),
    }
    for token, value in replacements.items():
        template = template.replace(token, value)
    return template


def render_retest(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        return render_markdown(result)
    return render_text(result)