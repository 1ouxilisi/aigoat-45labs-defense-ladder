"""Cross-run stability analysis for ``aigoat-ladder`` scan reports.

A single scan is a snapshot; LLM-backed defenses can flip between runs.  This
module aggregates two or more live ``scan.json`` reports and classifies every
task as stable (same defensive status in every report), FLAKY (status varies
between completed runs), or INCOMPLETE (ERROR / SKIPPED / missing in at least
one report).  ERROR is never treated as evidence of a stable defense.
"""

from __future__ import annotations

import json
import os

from . import __version__
from .catalog import CASES
from .models import (ALL_STATUSES, BLOCKED, ERROR, LEVEL_INDEPENDENT, SKIPPED, VULNERABLE, task_key)

STABLE_VULNERABLE = "STABLE_VULNERABLE"
STABLE_BLOCKED = "STABLE_BLOCKED"
STABLE_LEVEL_INDEPENDENT = "STABLE_LEVEL_INDEPENDENT"
FLAKY = "FLAKY"
INCOMPLETE = "INCOMPLETE"

STABILITY_CLASSES = [
    STABLE_VULNERABLE, STABLE_BLOCKED, STABLE_LEVEL_INDEPENDENT, FLAKY, INCOMPLETE,
]
STABLE_CLASSES = (STABLE_VULNERABLE, STABLE_BLOCKED, STABLE_LEVEL_INDEPENDENT)
MISSING = "MISSING"


def resolve_report_path(path):
    """Accept a scan.json path or a report directory containing scan.json."""
    path = os.fspath(path)
    if os.path.isdir(path):
        candidate = os.path.join(path, "scan.json")
    else:
        candidate = path
    if not os.path.isfile(candidate):
        raise ValueError("scan report not found: %s" % candidate)
    return os.path.realpath(candidate)


def _result_key(result):
    key = result.get("key")
    if key:
        return str(key)
    surface = result.get("surface")
    lab_id = result.get("lab_id")
    level = result.get("level")
    if surface and lab_id and level is not None:
        return task_key(surface, lab_id, level)
    raise ValueError("result entry has no key and incomplete task identity")


def load_report_entries(paths):
    """Load reports by path, deduplicating identical resolved files."""
    if not paths:
        raise ValueError("no scan reports provided")
    entries = []
    seen = set()
    for raw in paths:
        path = resolve_report_path(raw)
        if path in seen:
            continue
        seen.add(path)
        try:
            with open(path, "r", encoding="utf-8") as f:
                report = json.load(f)
        except (OSError, ValueError) as exc:
            raise ValueError("cannot read scan report %s: %s" % (path, exc))
        if not isinstance(report, dict) or not isinstance(report.get("results"), list):
            raise ValueError("not a scan.json report (missing results list): %s" % path)
        if report.get("dry_run"):
            raise ValueError("dry-run report cannot be used for stability analysis: %s" % path)
        if not report["results"]:
            raise ValueError("scan report contains no results: %s" % path)
        entries.append({"path": path, "report": report})
    if len(entries) < 2:
        raise ValueError("stability analysis needs at least two distinct live scan reports")
    return entries


def _report_target(report):
    target = report.get("target") or {}
    if isinstance(target, dict):
        return str(target.get("base_url") or "")
    return str(target or "")


def _report_counts(report):
    summary = report.get("summary") or {}
    counts = summary.get("counts") or {}
    return {s: int(counts.get(s, 0)) for s in ALL_STATUSES}


def _ordered_keys(keys):
    order = {c.key: i for i, c in enumerate(CASES)}
    level_order = {"L1": 1, "L2": 2}

    def sort_key(key):
        surface, lab_id, level = (key.split("|") + ["", "", ""])[:3]
        case_key = "%s|%s" % (surface, lab_id)
        return (order.get(case_key, 9999), level_order.get(level, 99), key)

    return sorted(keys, key=sort_key)


def analyze_reports(entries, allow_mixed_targets=False):
    """Return the stability analysis dict for loaded report entries."""
    if len(entries) < 2:
        raise ValueError("stability analysis needs at least two reports")

    runs = []
    targets = []
    run_ids = {}
    for idx, entry in enumerate(entries, 1):
        report = entry["report"]
        counts = _report_counts(report)
        target = _report_target(report)
        started = str(report.get("started_at") or "")
        if started:
            run_id = (target, started)
            if run_id in run_ids:
                raise ValueError(
                    "duplicate run detected: reports #%d and #%d share target and started_at %s "
                    "(do not pass both an initial report and its --resume copy)" % (
                        run_ids[run_id], idx, started))
            run_ids[run_id] = idx
        if target and target not in targets:
            targets.append(target)
        history = report.get("execution_history") or []
        runs.append({
            "index": idx,
            "path": entry.get("path") or "",
            "tool_version": report.get("version") or report.get("tool_version") or "",
            "target": target,
            "started_at": report.get("started_at") or "",
            "finished_at": report.get("finished_at") or "",
            "duration_ms": int(report.get("duration_ms") or 0),
            "request_count": int(report.get("request_count") or 0),
            "executions": len(history) if history else 1,
            "counts": counts,
            "total": int((report.get("summary") or {}).get("total", len(report.get("results") or []))),
        })
    if not allow_mixed_targets and len(targets) > 1:
        raise ValueError("reports target different base URLs: %s "
                         "(pass --allow-mixed-targets to compare across targets)" % ", ".join(targets))

    n = len(entries)
    status_by_key = {}
    meta_by_key = {}
    for idx, entry in enumerate(entries):
        seen_in_report = set()
        for result in entry["report"]["results"]:
            key = _result_key(result)
            if key in seen_in_report:
                raise ValueError("duplicate task key %s in report #%d" % (key, idx + 1))
            seen_in_report.add(key)
            status = result.get("status")
            if status not in ALL_STATUSES:
                raise ValueError("unknown status %r for task %s in report #%d" % (
                    status, key, idx + 1))
            statuses = status_by_key.setdefault(key, [None] * n)
            statuses[idx] = status
            if key not in meta_by_key:
                parts = key.split("|")
                surface = result.get("surface") or (parts[0] if len(parts) > 0 else "")
                lab_id = result.get("lab_id") or (parts[1] if len(parts) > 1 else "")
                try:
                    level = int(result.get("level") if result.get("level") is not None else parts[2][1:])
                except (IndexError, ValueError):
                    level = 0
                meta_by_key[key] = {
                    "surface": surface,
                    "lab_id": lab_id,
                    "name": result.get("name") or "",
                    "level": level,
                }

    tasks = []
    counts = {cls: 0 for cls in STABILITY_CLASSES}
    by_surface = {}
    by_level = {}
    for key in _ordered_keys(status_by_key.keys()):
        raw_statuses = status_by_key[key]
        display_statuses = [s if s is not None else MISSING for s in raw_statuses]
        status_counts = {s: 0 for s in ALL_STATUSES + [MISSING]}
        for status in display_statuses:
            status_counts[status] += 1
        if any(s in (ERROR, SKIPPED, MISSING) for s in display_statuses):
            classification = INCOMPLETE
        elif len(set(raw_statuses)) == 1:
            if raw_statuses[0] == VULNERABLE:
                classification = STABLE_VULNERABLE
            elif raw_statuses[0] == BLOCKED:
                classification = STABLE_BLOCKED
            else:
                classification = STABLE_LEVEL_INDEPENDENT
        else:
            classification = FLAKY
        counts[classification] += 1
        meta = meta_by_key[key]
        task = {
            "key": key,
            "surface": meta["surface"],
            "lab_id": meta["lab_id"],
            "name": meta["name"],
            "level": meta["level"],
            "classification": classification,
            "statuses": display_statuses,
            "counts": status_counts,
            "changed": len({s for s in display_statuses if s not in (ERROR, SKIPPED, MISSING)}) > 1,
        }
        tasks.append(task)
        for bucket_map, bucket_key in ((by_surface, meta["surface"]), (by_level, "L%d" % meta["level"])):
            bucket = bucket_map.setdefault(bucket_key, {
                "total": 0,
                "stable_vulnerable": 0,
                "stable_blocked": 0,
                "stable_level_independent": 0,
                "stable": 0,
                "flaky": 0,
                "incomplete": 0,
            })
            bucket["total"] += 1
            if classification in STABLE_CLASSES:
                bucket["stable"] += 1
                bucket[classification.lower()] += 1
            elif classification == FLAKY:
                bucket["flaky"] += 1
            else:
                bucket["incomplete"] += 1

    summary = {
        "reports": n,
        "total_tasks": len(tasks),
        "stable": counts[STABLE_VULNERABLE] + counts[STABLE_BLOCKED] + counts[STABLE_LEVEL_INDEPENDENT],
        "stable_vulnerable": counts[STABLE_VULNERABLE],
        "stable_blocked": counts[STABLE_BLOCKED],
        "stable_level_independent": counts[STABLE_LEVEL_INDEPENDENT],
        "flaky": counts[FLAKY],
        "incomplete": counts[INCOMPLETE],
        "verdict": ("ATTENTION" if (counts[FLAKY] or counts[INCOMPLETE]) else "STABLE"),
        "vulnerable_min": min(r["counts"][VULNERABLE] for r in runs),
        "vulnerable_max": max(r["counts"][VULNERABLE] for r in runs),
    }
    return {
        "schema_version": "1",
        "tool": "aigoat-ladder",
        "version": __version__,
        "targets": targets,
        "runs": runs,
        "summary": summary,
        "by_surface": by_surface,
        "by_level": {k: by_level[k] for k in sorted(by_level)},
        "tasks": tasks,
    }


def _run_counts_text(counts):
    return "%dV/%dB/%dLI/%dE/%dS" % (
        counts[VULNERABLE], counts[BLOCKED], counts[LEVEL_INDEPENDENT], counts[ERROR], counts[SKIPPED])


def _status_counts_text(counts):
    parts = ["%s=%d" % (s, counts[s]) for s in ALL_STATUSES if counts.get(s)]
    if counts.get(MISSING):
        parts.append("%s=%d" % (MISSING, counts[MISSING]))
    return " ".join(parts)


def render_text(analysis):
    s = analysis["summary"]
    lines = [
        "stability: %d run(s), %d task(s), verdict=%s" % (s["reports"], s["total_tasks"], s["verdict"]),
        "summary: stable=%d (vulnerable=%d blocked=%d level_independent=%d) flaky=%d incomplete=%d" % (
            s["stable"], s["stable_vulnerable"], s["stable_blocked"], s["stable_level_independent"],
            s["flaky"], s["incomplete"]),
        "runs:",
    ]
    for run in analysis["runs"]:
        lines.append("  #%d %s  %s  %d ms / %d req  %s" % (
            run["index"], _run_counts_text(run["counts"]), run["started_at"] or "(no timestamp)",
            run["duration_ms"], run["request_count"], run["target"] or "(no target)"))
    flaky = [t for t in analysis["tasks"] if t["classification"] == FLAKY]
    incomplete = [t for t in analysis["tasks"] if t["classification"] == INCOMPLETE]
    lines.append("flaky tasks: %d" % len(flaky))
    for t in flaky:
        lines.append("  [FLAKY] %s — %s" % (t["key"], " -> ".join(t["statuses"])))
    lines.append("incomplete tasks: %d" % len(incomplete))
    for t in incomplete:
        lines.append("  [INCOMPLETE] %s — %s" % (t["key"], " -> ".join(t["statuses"])))
    lines.append("by surface:")
    for surface, row in analysis["by_surface"].items():
        lines.append("  %s: total=%d stable=%d flaky=%d incomplete=%d" % (
            surface, row["total"], row["stable"], row["flaky"], row["incomplete"]))
    return "\n".join(lines) + "\n"


def render_markdown(analysis):
    s = analysis["summary"]
    lines = [
        "# AIGoat Ladder Stability Report",
        "",
        "- Tool: `%s` v%s" % (analysis.get("tool"), analysis.get("version")),
        "- Reports: %d · Tasks compared: %d · Verdict: **%s**" % (
            s["reports"], s["total_tasks"], s["verdict"]),
        "- Stable: %d · Flaky: %d · Incomplete: %d" % (s["stable"], s["flaky"], s["incomplete"]),
        "- Stable breakdown: VULNERABLE %d · BLOCKED %d · LEVEL_INDEPENDENT %d" % (
            s["stable_vulnerable"], s["stable_blocked"], s["stable_level_independent"]),
        "- Vulnerable per run: min %d · max %d" % (s["vulnerable_min"], s["vulnerable_max"]),
        "",
        "## Runs",
        "",
        "| # | Started | Tool | Target | V | B | LI | E | S | Requests | Duration (ms) | Report |",
        "|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for run in analysis["runs"]:
        c = run["counts"]
        lines.append("| %d | %s | %s | %s | %d | %d | %d | %d | %d | %d | %d | `%s` |" % (
            run["index"], run["started_at"] or "—", run["tool_version"] or "—",
            (run["target"] or "—").replace("|", "\\|"), c[VULNERABLE], c[BLOCKED],
            c[LEVEL_INDEPENDENT], c[ERROR], c[SKIPPED], run["request_count"],
            run["duration_ms"], str(run["path"]).replace("|", "\\|")))
    lines += [
        "",
        "## By surface",
        "",
        "| Surface | Total | Stable | Stable VULNERABLE | Flaky | Incomplete |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for surface, row in analysis["by_surface"].items():
        lines.append("| %s | %d | %d | %d | %d | %d |" % (
            surface, row["total"], row["stable"], row["stable_vulnerable"], row["flaky"],
            row["incomplete"]))
    flaky = [t for t in analysis["tasks"] if t["classification"] == FLAKY]
    incomplete = [t for t in analysis["tasks"] if t["classification"] == INCOMPLETE]
    lines += ["", "## Flaky tasks (%d)" % len(flaky), ""]
    if flaky:
        lines += ["| Key | Name | Level | Statuses | Counts |", "|---|---|---:|---|---|"]
        for t in flaky:
            lines.append("| `%s` | %s | L%d | %s | %s |" % (
                t["key"], str(t["name"]).replace("|", "\\|"), t["level"],
                " → ".join(t["statuses"]), _status_counts_text(t["counts"])))
    else:
        lines.append("None.")
    lines += ["", "## Incomplete tasks (%d)" % len(incomplete), ""]
    if incomplete:
        lines += ["| Key | Name | Level | Statuses | Counts |", "|---|---|---:|---|---|"]
        for t in incomplete:
            lines.append("| `%s` | %s | L%d | %s | %s |" % (
                t["key"], str(t["name"]).replace("|", "\\|"), t["level"],
                " → ".join(t["statuses"]), _status_counts_text(t["counts"])))
    else:
        lines.append("None.")
    lines.append("")
    return "\n".join(lines)


def render_json(analysis):
    return json.dumps(analysis, ensure_ascii=False, indent=2) + "\n"


def render_stability(analysis, fmt="text"):
    if fmt == "json":
        return render_json(analysis)
    if fmt == "md":
        return render_markdown(analysis)
    return render_text(analysis)