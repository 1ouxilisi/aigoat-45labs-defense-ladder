"""Multi-run history timeline for ``aigoat-ladder`` scan reports.

``stability`` answers "is this task stable across runs?" and ``diff`` answers
"what changed between two reports?".  ``history`` turns a chronological series
of live reports into a run-by-run timeline, highlights the latest transition
pair, and writes a self-contained HTML dashboard.  ERROR / SKIPPED / missing
cells are never treated as evidence that a defense held.
"""

from __future__ import annotations

import html
import json
import os
import re
import time

from . import __version__
from .diff import _write_text_atomic
from .models import (ALL_STATUSES, BLOCKED, ERROR, EXIT_GATE_FAILED, EXIT_OK, LEVEL_INDEPENDENT,
                     SKIPPED, SURFACES, VULNERABLE)
from .stability import (FLAKY, INCOMPLETE, MISSING, STABLE_BLOCKED,
                        STABLE_LEVEL_INDEPENDENT, STABLE_VULNERABLE, analyze_reports,
                        load_report_entries)

STATUS_LABELS = {
    VULNERABLE: "VULN",
    BLOCKED: "BLOCK",
    LEVEL_INDEPENDENT: "IND",
    ERROR: "ERR",
    SKIPPED: "SKIP",
    MISSING: "—",
}
STATUS_CSS = {
    VULNERABLE: "bad",
    BLOCKED: "good",
    LEVEL_INDEPENDENT: "neutral",
    ERROR: "err",
    SKIPPED: "muted",
    MISSING: "muted",
}
TRANSITION_CSS = {
    "regression": "bad",
    "improvement": "good",
    "changed": "warn",
    "missing": "err",
    "new": "blue",
    "unchanged": "muted",
    "none": "muted",
}
TASK_CLASS_CSS = {
    STABLE_VULNERABLE: "bad",
    STABLE_BLOCKED: "good",
    STABLE_LEVEL_INDEPENDENT: "neutral",
    FLAKY: "warn",
    INCOMPLETE: "err",
}
_CLASS_ORDER = ["all", "latest-regression", "latest-improvement", "flaky", "incomplete",
                "ever-vulnerable"]


def _e(value):
    return html.escape(str(value), quote=True)


def _now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _result_key(result):
    key = result.get("key")
    if key:
        return str(key)
    parts = (result.get("surface"), result.get("lab_id"), result.get("level"))
    if parts[0] and parts[1] and parts[2] is not None:
        return "%s|%s|L%s" % (parts[0], parts[1], int(parts[2]))
    raise ValueError("result entry has no key and incomplete task identity")


def _transition_kind(before, after):
    if before == after:
        return "unchanged"
    if before == MISSING:
        return "new"
    if after == MISSING:
        return "missing"
    if after == VULNERABLE and before in (BLOCKED, LEVEL_INDEPENDENT):
        return "regression"
    if before == VULNERABLE and after in (BLOCKED, LEVEL_INDEPENDENT):
        return "improvement"
    if before in (ERROR, SKIPPED) or after in (ERROR, SKIPPED):
        return "incomplete"
    return "changed"


def _status_counts(statuses):
    counts = {s: 0 for s in ALL_STATUSES}
    counts[MISSING] = 0
    for status in statuses:
        if status in counts:
            counts[status] += 1
    return counts


def _default_label(path, index):
    resolved = os.path.realpath(path)
    base = os.path.basename(resolved)
    parent = os.path.basename(os.path.dirname(resolved))
    if base == "scan.json" and parent:
        return parent
    return base or ("run-%d" % index)


def _reason_map(report):
    return {_result_key(r): (r.get("reason") or "") for r in report.get("results", [])}


def build_history(paths, labels=None, allow_mixed_targets=False):
    """Aggregate >=2 live scan reports into a chronological history object."""
    if not paths:
        raise ValueError("history needs at least two distinct live scan reports")
    if labels is not None and len(labels) != len(paths):
        raise ValueError("--label count (%d) must match report count (%d)" % (len(labels), len(paths)))
    entries = load_report_entries(paths)
    analysis = analyze_reports(entries, allow_mixed_targets=allow_mixed_targets)
    n = len(analysis["runs"])

    if labels is None:
        labels = [_default_label(e["path"], i + 1) for i, e in enumerate(entries)]
    reasons = [_reason_map(e["report"]) for e in entries]

    runs = []
    for idx, run in enumerate(analysis["runs"]):
        item = dict(run)
        item["label"] = labels[idx]
        if idx == 0:
            item["delta_vulnerable"] = None
            item["delta_blocked"] = None
            item["delta_level_independent"] = None
            item["delta_error"] = None
        else:
            prev = analysis["runs"][idx - 1]["counts"]
            item["delta_vulnerable"] = run["counts"][VULNERABLE] - prev[VULNERABLE]
            item["delta_blocked"] = run["counts"][BLOCKED] - prev[BLOCKED]
            item["delta_level_independent"] = run["counts"][LEVEL_INDEPENDENT] - prev[LEVEL_INDEPENDENT]
            item["delta_error"] = run["counts"][ERROR] - prev[ERROR]
        runs.append(item)

    tasks = []
    for raw in analysis["tasks"]:
        statuses = list(raw["statuses"])
        transitions = []
        regression_count = 0
        improvement_count = 0
        change_count = 0
        for i in range(1, n):
            before, after = statuses[i - 1], statuses[i]
            if before == after:
                continue
            change_count += 1
            kind = _transition_kind(before, after)
            if kind == "regression":
                regression_count += 1
            elif kind == "improvement":
                improvement_count += 1
            transitions.append({
                "from_index": i, "to_index": i + 1, "from": before, "to": after, "kind": kind,
                "from_label": labels[i - 1], "to_label": labels[i],
                "from_reason": reasons[i - 1].get(raw["key"], ""),
                "to_reason": reasons[i].get(raw["key"], ""),
            })
        latest_before, latest_after = statuses[-2], statuses[-1]
        latest_kind = _transition_kind(latest_before, latest_after)
        latest_reason = reasons[-1].get(raw["key"], "")
        prev_reason = reasons[-2].get(raw["key"], "")
        task = dict(raw)
        task.update({
            "transitions": transitions,
            "change_count": change_count,
            "regression_count": regression_count,
            "improvement_count": improvement_count,
            "latest_transition": latest_kind,
            "latest_before": latest_before,
            "latest_after": latest_after,
            "latest_reason": latest_reason,
            "previous_reason": prev_reason,
            "ever_vulnerable": any(s == VULNERABLE for s in statuses),
            "ever_incomplete": any(s in (ERROR, SKIPPED, MISSING) for s in statuses),
        })
        tasks.append(task)

    pair_transitions = []
    for i in range(1, n):
        counts = {"total_keys": 0, "compared": 0, "regressions": 0, "improvements": 0,
                  "changed": 0, "unchanged": 0, "missing": 0, "new": 0,
                  "left_errors": 0, "right_errors": 0}
        for task in tasks:
            counts["total_keys"] += 1
            before, after = task["statuses"][i - 1], task["statuses"][i]
            if after == MISSING:
                counts["missing"] += 1
                continue
            if before == MISSING:
                counts["new"] += 1
                continue
            counts["compared"] += 1
            if before == ERROR:
                counts["left_errors"] += 1
            if after == ERROR:
                counts["right_errors"] += 1
            kind = _transition_kind(before, after)
            if kind == "regression":
                counts["regressions"] += 1
            elif kind == "improvement":
                counts["improvements"] += 1
            elif kind == "unchanged":
                counts["unchanged"] += 1
            else:
                counts["changed"] += 1
        pair_transitions.append({
            "from_index": i, "to_index": i + 1,
            "from_label": labels[i - 1], "to_label": labels[i],
            "from_started_at": runs[i - 1]["started_at"],
            "to_started_at": runs[i]["started_at"],
            **counts,
        })

    first_counts = _status_counts([t["statuses"][0] for t in tasks])
    latest_counts = _status_counts([t["statuses"][-1] for t in tasks])
    latest_pair = pair_transitions[-1]
    stability_counts = analysis["summary"]
    by_surface = {}
    for surface in SURFACES:
        subset = [t for t in tasks if t["surface"] == surface]
        if not subset:
            continue
        latest = _status_counts([t["statuses"][-1] for t in subset])
        by_surface[surface] = {
            "total": len(subset),
            "first_vulnerable": sum(1 for t in subset if t["statuses"][0] == VULNERABLE),
            "latest_vulnerable": latest[VULNERABLE],
            "latest_blocked": latest[BLOCKED],
            "latest_level_independent": latest[LEVEL_INDEPENDENT],
            "latest_error": latest[ERROR],
            "latest_skipped": latest[SKIPPED],
            "latest_missing": latest[MISSING],
            "latest_regressions": sum(1 for t in subset if t["latest_transition"] == "regression"),
            "latest_improvements": sum(1 for t in subset if t["latest_transition"] == "improvement"),
            "total_regressions": sum(t["regression_count"] for t in subset),
            "flaky": sum(1 for t in subset if t["classification"] == FLAKY),
            "incomplete": sum(1 for t in subset if t["classification"] == INCOMPLETE),
        }
    by_level = {}
    for level in sorted({t["level"] for t in tasks}):
        subset = [t for t in tasks if t["level"] == level]
        latest = _status_counts([t["statuses"][-1] for t in subset])
        by_level["L%d" % level] = {
            "total": len(subset),
            "latest_vulnerable": latest[VULNERABLE],
            "latest_blocked": latest[BLOCKED],
            "latest_level_independent": latest[LEVEL_INDEPENDENT],
            "latest_error": latest[ERROR],
            "latest_regressions": sum(1 for t in subset if t["latest_transition"] == "regression"),
            "latest_improvements": sum(1 for t in subset if t["latest_transition"] == "improvement"),
            "flaky": sum(1 for t in subset if t["classification"] == FLAKY),
            "incomplete": sum(1 for t in subset if t["classification"] == INCOMPLETE),
        }

    net_delta = latest_counts[VULNERABLE] - first_counts[VULNERABLE]
    direction = "better" if net_delta < 0 else ("worse" if net_delta > 0 else "flat")
    verdict = "ATTENTION" if (
        stability_counts["flaky"] or stability_counts["incomplete"]
        or latest_counts[ERROR] or latest_pair["regressions"] or latest_counts[MISSING]) else "STABLE"
    summary = {
        "runs": n,
        "total_tasks": len(tasks),
        "first_counts": first_counts,
        "latest_counts": latest_counts,
        "latest_vulnerable": latest_counts[VULNERABLE],
        "latest_errors": latest_counts[ERROR],
        "latest_skipped": latest_counts[SKIPPED],
        "latest_missing": latest_counts[MISSING],
        "latest_regressions": latest_pair["regressions"],
        "latest_improvements": latest_pair["improvements"],
        "latest_changed": latest_pair["changed"],
        "latest_unchanged": latest_pair["unchanged"],
        "latest_new": latest_pair["new"],
        "total_regressions": sum(p["regressions"] for p in pair_transitions),
        "total_improvements": sum(p["improvements"] for p in pair_transitions),
        "net_delta_vulnerable": net_delta,
        "direction": direction,
        "flaky": stability_counts["flaky"],
        "incomplete": stability_counts["incomplete"],
        "stable": stability_counts["stable"],
        "stable_vulnerable": stability_counts["stable_vulnerable"],
        "stable_blocked": stability_counts["stable_blocked"],
        "stable_level_independent": stability_counts["stable_level_independent"],
        "ever_vulnerable": sum(1 for t in tasks if t["ever_vulnerable"]),
        "verdict": verdict,
    }
    return {
        "schema_version": "1",
        "tool": "aigoat-ladder",
        "version": __version__,
        "generated_at": _now_utc(),
        "targets_match": len(analysis.get("targets") or []) <= 1,
        "allow_mixed_targets": bool(allow_mixed_targets),
        "targets": analysis.get("targets") or [],
        "runs": runs,
        "summary": summary,
        "transitions": pair_transitions,
        "by_surface": by_surface,
        "by_level": by_level,
        "tasks": tasks,
    }


def history_exit_code(result, fail_on_regressions=False, max_regressions=0, require_complete=False):
    """Return 2 for latest-run errors, 1 for a failed gate, else 0."""
    s = result["summary"]
    if s["latest_errors"] > 0:
        return 2
    if require_complete and (s["latest_missing"] > 0 or s["latest_skipped"] > 0):
        return EXIT_GATE_FAILED
    if fail_on_regressions and s["latest_regressions"] > int(max_regressions):
        return EXIT_GATE_FAILED
    return EXIT_OK


def _counts_text(counts):
    return "%dV/%dB/%dLI/%dE/%dS" % (
        counts[VULNERABLE], counts[BLOCKED], counts[LEVEL_INDEPENDENT],
        counts[ERROR], counts[SKIPPED])


def _render_text(result):
    s = result["summary"]
    runs = result["runs"]
    lines = [
        "history: %d run(s), %d task(s), verdict=%s, direction=%s (net ΔV=%+d)" % (
            s["runs"], s["total_tasks"], s["verdict"], s["direction"], s["net_delta_vulnerable"]),
        "summary: latest=%s (first=%s) · latest pair regressions=%d improvements=%d changed=%d unchanged=%d missing=%d new=%d" % (
            _counts_text(s["latest_counts"]), _counts_text(s["first_counts"]),
            s["latest_regressions"], s["latest_improvements"], s["latest_changed"],
            s["latest_unchanged"], s["latest_missing"], s["latest_new"]),
        "stability: stable=%d (vulnerable=%d blocked=%d level_independent=%d) flaky=%d incomplete=%d" % (
            s["stable"], s["stable_vulnerable"], s["stable_blocked"],
            s["stable_level_independent"], s["flaky"], s["incomplete"]),
        "runs:",
    ]
    for run in runs:
        dv = run.get("delta_vulnerable")
        dv_text = "—" if dv is None else "%+d" % dv
        lines.append("  #%d %s  %s  ΔV=%s  %d ms / %d req  %s  [%s]" % (
            run["index"], run["label"], _counts_text(run["counts"]), dv_text,
            run["duration_ms"], run["request_count"], run["started_at"] or "(no timestamp)",
            run["target"] or "(no target)"))
    changed = [t for t in result["tasks"] if t["latest_transition"] in ("regression", "improvement", "missing", "new", "changed")]
    lines.append("latest transition changes: %d" % len(changed))
    for task in changed:
        lines.append("  [%s] %s — %s -> %s" % (
            task["latest_transition"].upper(), task["key"], task["latest_before"], task["latest_after"]))
    flaky = [t for t in result["tasks"] if t["classification"] == FLAKY]
    incomplete = [t for t in result["tasks"] if t["classification"] == INCOMPLETE]
    lines.append("flaky tasks: %d" % len(flaky))
    for task in flaky:
        lines.append("  [FLAKY] %s — %s" % (task["key"], " -> ".join(task["statuses"])))
    lines.append("incomplete tasks: %d" % len(incomplete))
    for task in incomplete:
        lines.append("  [INCOMPLETE] %s — %s" % (task["key"], " -> ".join(task["statuses"])))
    lines.append("by surface:")
    for surface, row in result["by_surface"].items():
        lines.append("  %s: total=%d latest=%dV/%dB/%dLI  latest regressions=%d improvements=%d flaky=%d incomplete=%d" % (
            surface, row["total"], row["latest_vulnerable"], row["latest_blocked"],
            row["latest_level_independent"], row["latest_regressions"],
            row["latest_improvements"], row["flaky"], row["incomplete"]))
    return "\n".join(lines) + "\n"


def _md_escape(value):
    return str(value or "").replace("|", "\\|").replace("\n", " ")


def _render_markdown(result):
    s = result["summary"]
    runs = result["runs"]
    lines = [
        "# AIGoat Ladder History Report",
        "",
        "- Tool: `%s` v%s" % (result.get("tool"), result.get("version")),
        "- Runs: %d · Tasks: %d · Verdict: **%s** · Direction: **%s**" % (
            s["runs"], s["total_tasks"], s["verdict"], s["direction"]),
        "- Latest counts: %s (first: %s)" % (
            _counts_text(s["latest_counts"]), _counts_text(s["first_counts"])),
        "- Latest pair: regressions %d · improvements %d · changed %d · unchanged %d · missing %d · new %d" % (
            s["latest_regressions"], s["latest_improvements"], s["latest_changed"],
            s["latest_unchanged"], s["latest_missing"], s["latest_new"]),
        "- Net vulnerable delta (first → latest): **%+d**" % s["net_delta_vulnerable"],
        "- Stability: stable %d (V %d / B %d / LI %d) · flaky %d · incomplete %d" % (
            s["stable"], s["stable_vulnerable"], s["stable_blocked"],
            s["stable_level_independent"], s["flaky"], s["incomplete"]),
        "",
        "## Runs",
        "",
        "| # | Label | Started | V | B | LI | E | S | ΔV | Requests | Duration (ms) | Target | Report |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for run in runs:
        c = run["counts"]
        dv = run.get("delta_vulnerable")
        lines.append("| %d | %s | %s | %d | %d | %d | %d | %d | %s | %d | %d | %s | `%s` |" % (
            run["index"], _md_escape(run["label"]), run["started_at"] or "—",
            c[VULNERABLE], c[BLOCKED], c[LEVEL_INDEPENDENT], c[ERROR], c[SKIPPED],
            "—" if dv is None else "%+d" % dv, run["request_count"], run["duration_ms"],
            _md_escape(run["target"] or "—"), _md_escape(run["path"])))
    lines += [
        "",
        "## Consecutive transitions",
        "",
        "| Pair | Left | Right | Regressions | Improvements | Changed | Unchanged | Missing | New |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for pair in result["transitions"]:
        lines.append("| #%d→#%d | %s | %s | %d | %d | %d | %d | %d | %d |" % (
            pair["from_index"], pair["to_index"], _md_escape(pair["from_label"]),
            _md_escape(pair["to_label"]), pair["regressions"], pair["improvements"],
            pair["changed"], pair["unchanged"], pair["missing"], pair["new"]))
    lines += [
        "",
        "## By surface",
        "",
        "| Surface | Total | First V | Latest V | Latest B | Latest LI | Latest regressions | Latest improvements | Flaky | Incomplete |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for surface, row in result["by_surface"].items():
        lines.append("| %s | %d | %d | %d | %d | %d | %d | %d | %d | %d |" % (
            surface, row["total"], row["first_vulnerable"], row["latest_vulnerable"],
            row["latest_blocked"], row["latest_level_independent"], row["latest_regressions"],
            row["latest_improvements"], row["flaky"], row["incomplete"]))
    changed = [t for t in result["tasks"] if t["latest_transition"] not in ("unchanged", "none")]
    lines += ["", "## Latest transitions (%d)" % len(changed), ""]
    if changed:
        lines += [
            "| Key | Name | Latest transition | Previous → Latest | Latest reason |",
            "|---|---|---|---|---|",
        ]
        for task in changed:
            lines.append("| `%s` | %s | **%s** | %s → %s | %s |" % (
                task["key"], _md_escape(task["name"]), task["latest_transition"],
                task["latest_before"], task["latest_after"], _md_escape(task["latest_reason"])))
    else:
        lines.append("No changes in the latest pair.")
    flaky = [t for t in result["tasks"] if t["classification"] == FLAKY]
    incomplete = [t for t in result["tasks"] if t["classification"] == INCOMPLETE]
    for title, items in (("Flaky tasks", flaky), ("Incomplete tasks", incomplete)):
        lines += ["", "## %s (%d)" % (title, len(items)), ""]
        if items:
            lines += ["| Key | Name | Timeline |", "|---|---|---|"]
            for task in items:
                lines.append("| `%s` | %s | %s |" % (
                    task["key"], _md_escape(task["name"]), " → ".join(task["statuses"])))
        else:
            lines.append("None.")
    lines.append("")
    return "\n".join(lines)


def _html_status(status):
    short = STATUS_LABELS.get(status, str(status))
    return '<td class="cell"><span class="badge %s" title="%s">%s</span></td>' % (
        STATUS_CSS.get(status, "muted"), _e(status), _e(short))


def _render_html(result):
    s = result["summary"]
    runs = result["runs"]
    tasks = result["tasks"]

    cards = [
        ("", str(s["runs"]), "Runs"),
        ("bad", str(s["latest_vulnerable"]), "Latest VULNERABLE"),
        ("bad" if s["net_delta_vulnerable"] > 0 else ("good" if s["net_delta_vulnerable"] < 0 else ""),
         "%+d" % s["net_delta_vulnerable"], "Net ΔV first→latest"),
        ("bad" if s["latest_regressions"] else "", str(s["latest_regressions"]), "Latest regressions"),
        ("warn", str(s["flaky"]), "Flaky tasks"),
        ("err", str(s["incomplete"]), "Incomplete tasks"),
    ]
    cards_html = "".join(
        '<div class="card %s"><div class="n">%s</div><div class="l">%s</div></div>' % (
            cls, _e(n), _e(lbl)) for cls, n, lbl in cards)

    run_rows = []
    for run in runs:
        c = run["counts"]
        dv = run.get("delta_vulnerable")
        if dv is None:
            dv_html = '<span class="badge muted">—</span>'
        else:
            dv_cls = "bad" if dv > 0 else ("good" if dv < 0 else "muted")
            dv_html = '<span class="badge %s">%+d</span>' % (dv_cls, dv)
        run_rows.append(
            '<tr><td>%d</td><td><b>%s</b></td><td>%s</td><td>%d</td><td>%d</td><td>%d</td>'
            '<td>%d</td><td>%d</td><td>%s</td><td>%d</td><td>%d</td><td><code>%s</code></td>'
            '<td><code>%s</code></td></tr>' % (
                run["index"], _e(run["label"]), _e(run["started_at"] or "—"),
                c[VULNERABLE], c[BLOCKED], c[LEVEL_INDEPENDENT], c[ERROR], c[SKIPPED],
                dv_html, run["request_count"], run["duration_ms"],
                _e(run["target"] or "—"), _e(run["path"])))

    pair_rows = []
    for pair in result["transitions"]:
        reg_cls = "bad" if pair["regressions"] else "muted"
        pair_rows.append(
            '<tr><td>#%d → #%d</td><td>%s → %s</td>'
            '<td><span class="badge %s">%d</span></td><td>%d</td><td>%d</td><td>%d</td>'
            '<td>%d</td><td>%d</td></tr>' % (
                pair["from_index"], pair["to_index"], _e(pair["from_label"]),
                _e(pair["to_label"]), reg_cls, pair["regressions"], pair["improvements"],
                pair["changed"], pair["unchanged"], pair["missing"], pair["new"]))

    surface_rows = []
    for surface, row in result["by_surface"].items():
        surface_rows.append(
            '<tr><td><code>%s</code></td><td>%d</td><td>%d</td><td>%d / %d / %d</td>'
            '<td>%d</td><td>%d</td><td>%d</td><td>%d</td></tr>' % (
                _e(surface), row["total"], row["first_vulnerable"], row["latest_vulnerable"],
                row["latest_blocked"], row["latest_level_independent"],
                row["latest_regressions"], row["latest_improvements"], row["flaky"],
                row["incomplete"]))

    head_cells = "".join('<th>#%d · %s</th>' % (run["index"], _e(run["label"])) for run in runs)
    task_rows = []
    for task in tasks:
        tags = []
        if task["latest_transition"] == "regression":
            tags.append("latest-regression")
        if task["latest_transition"] == "improvement":
            tags.append("latest-improvement")
        if task["classification"] == FLAKY:
            tags.append("flaky")
        if task["classification"] == INCOMPLETE:
            tags.append("incomplete")
        if task["ever_vulnerable"]:
            tags.append("ever-vulnerable")
        tag_attr = " ".join(tags) if tags else "none"
        timeline = "".join(_html_status(status) for status in task["statuses"])
        latest_cls = TRANSITION_CSS.get(task["latest_transition"], "muted")
        latest_text = task["latest_transition"]
        if task["latest_transition"] in ("regression", "improvement", "changed", "missing", "new"):
            latest_text += " (%s → %s)" % (task["latest_before"], task["latest_after"])
        class_css = TASK_CLASS_CSS.get(task["classification"], "muted")
        reason = task["latest_reason"] or task["previous_reason"] or ""
        task_rows.append(
            '<tr data-tags="%s" data-surface="%s"><td><code>%s</code></td><td>%s</td>'
            '<td>L%s</td>%s<td><span class="badge %s">%s</span></td>'
            '<td><span class="badge %s">%s</span></td><td class="reason">%s</td></tr>' % (
                _e(tag_attr), _e(task["surface"]), _e(task["key"]), _e(task["name"]),
                task["level"], timeline, class_css, _e(task["classification"]),
                latest_cls, _e(latest_text), _e(reason)))

    class_options = "".join(
        '<option value="%s">%s</option>' % (_e(c), _e({
            "all": "All tasks",
            "latest-regression": "Latest regression",
            "latest-improvement": "Latest improvement",
            "flaky": "Flaky across runs",
            "incomplete": "Incomplete across runs",
            "ever-vulnerable": "Ever vulnerable",
        }[c])) for c in _CLASS_ORDER[1:])
    surface_options = "".join(
        '<option value="%s">%s</option>' % (_e(surface), _e(surface))
        for surface in result["by_surface"].keys())
    target_note = ""
    if not result.get("targets_match"):
        target_note = '<span class="badge warn">different targets</span> '
    first_label = runs[0]["label"]
    last_label = runs[-1]["label"]
    direction_cls = "good" if s["direction"] == "better" else ("bad" if s["direction"] == "worse" else "muted")

    template = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AIGoat Ladder History Report</title>
<style>
:root{--bg:#f5f7fa;--card:#fff;--ink:#17212b;--muted:#64707d;--line:#dbe2ea;--bad:#b42318;--good:#16794a;--warn:#a15c00;--err:#7a271a;--blue:#0b63c5}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#0f1c2e;color:#fff;padding:26px 32px}header h1{margin:0 0 6px;font-size:24px}header .sub{color:#b9c7d8;font-size:13px}
main{max-width:1500px;margin:0 auto;padding:22px 24px 48px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}.card .n{font-size:26px;font-weight:700}.card .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.card.bad .n{color:var(--bad)}.card.good .n{color:var(--good)}.card.err .n{color:var(--err)}.card.warn .n{color:var(--warn)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:18px;overflow-x:auto}h2{margin:0 0 12px;font-size:16px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:8px 9px;text-align:left;vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em}
.cell{padding:6px 3px;text-align:center;white-space:nowrap}
.badge{display:inline-block;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:700;white-space:nowrap;text-decoration:none}.badge.bad{background:#fee4e2;color:var(--bad)}.badge.good{background:#dcfae6;color:var(--good)}.badge.neutral{background:#e8eef6;color:#39516f}.badge.warn{background:#fff0d6;color:var(--warn)}.badge.err{background:#fde8e4;color:var(--err)}.badge.muted{background:#eef1f4;color:var(--muted)}.badge.blue{background:#e0edff;color:var(--blue)}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px}select,input{padding:7px 9px;border:1px solid var(--line);border-radius:7px;font:inherit;background:#fff}input{min-width:240px}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px}.reason{max-width:360px;color:#3d4a57;font-size:12.5px;overflow-wrap:anywhere}.muted{color:var(--muted)}.foot{color:var(--muted);font-size:12px;margin-top:10px}.hidden{display:none}
</style></head><body>
<header><h1>AIGoat Ladder History Report</h1><div class="sub">aigoat-ladder v__VER__ · __FIRST_LABEL__ → __LAST_LABEL__ · __RUNS__ runs · generated __GENERATED__</div></header>
<main>
<div class="cards">__CARDS__</div>
<section><h2>Summary</h2>
<dl class="meta" style="display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:0">
<dt>Verdict</dt><dd><span class="badge __VERDICT_CSS__">__VERDICT__</span> · direction <span class="badge __DIRECTION_CSS__">__DIRECTION__</span> · net ΔV <span class="badge __DIRECTION_CSS__">__NET_DV__</span></dd>
<dt>Latest counts</dt><dd>__LATEST_COUNTS__ · first run: __FIRST_COUNTS__</dd>
<dt>Latest pair</dt><dd>regressions __LATEST_REG__ · improvements __LATEST_IMP__ · changed __LATEST_CHANGED__ · unchanged __LATEST_UNCHANGED__ · missing __LATEST_MISSING__ · new __LATEST_NEW__</dd>
<dt>Stability</dt><dd>stable __STABLE__ (V __STABLE_V__ / B __STABLE_B__ / LI __STABLE_LI__) · flaky __FLAKY__ · incomplete __INCOMPLETE__</dd>
<dt>Target</dt><dd>__TARGET_NOTE__ __TARGET__</dd>
<dt>Generated</dt><dd>__GENERATED__</dd>
</dl></section>
<section><h2>Runs</h2>
<table><thead><tr><th>#</th><th>Label</th><th>Started</th><th>V</th><th>B</th><th>LI</th><th>E</th><th>S</th><th>ΔV</th><th>Req</th><th>ms</th><th>Target</th><th>Report</th></tr></thead><tbody>__RUN_ROWS__</tbody></table></section>
<section><h2>Consecutive transitions</h2>
<table><thead><tr><th>Pair</th><th>Left → Right</th><th>Regressions</th><th>Improvements</th><th>Changed</th><th>Unchanged</th><th>Missing</th><th>New</th></tr></thead><tbody>__PAIR_ROWS__</tbody></table></section>
<section><h2>By surface</h2>
<table><thead><tr><th>Surface</th><th>Total</th><th>First V</th><th>Latest V / B / LI</th><th>Latest regressions</th><th>Latest improvements</th><th>Flaky</th><th>Incomplete</th></tr></thead><tbody>__SURFACE_ROWS__</tbody></table></section>
<section><h2>Task timeline</h2>
<div class="toolbar"><select id="f-class"><option value="">All tasks</option>__CLASS_OPTIONS__</select><select id="f-surface"><option value="">All surfaces</option>__SURFACE_OPTIONS__</select><input id="f-search" placeholder="Search key, name, status, reason"></div>
<table><thead><tr><th>Key</th><th>Name</th><th>Level</th>__HEAD_CELLS__<th>Stability</th><th>Latest transition</th><th>Reason</th></tr></thead><tbody id="rows">__TASK_ROWS__</tbody></table>
<p class="foot">Cells: VULN = VULNERABLE, BLOCK = BLOCKED, IND = LEVEL_INDEPENDENT, ERR = ERROR, SKIP = SKIPPED, — = missing. Regressions: BLOCKED / LEVEL_INDEPENDENT → VULNERABLE. Improvements: VULNERABLE → BLOCKED / LEVEL_INDEPENDENT. Any ERROR / SKIPPED / missing cell is reported as incomplete, never as a working defense.</p></section>
</main>
<script>
const rows=[...document.querySelectorAll('#rows tr')];
function apply(){const c=document.getElementById('f-class').value,s=document.getElementById('f-surface').value,q=document.getElementById('f-search').value.toLowerCase();
for(const r of rows){const tags=r.dataset.tags.split(' ');const ok=(!c||tags.includes(c))&&(!s||r.dataset.surface===s)&&(!q||r.textContent.toLowerCase().includes(q));r.classList.toggle('hidden',!ok);}}
for(const id of ['f-class','f-surface','f-search'])document.getElementById(id).addEventListener('input',apply);
</script></body></html>"""
    replacements = {
        "__VER__": _e(str(result.get("version"))),
        "__GENERATED__": _e(str(result.get("generated_at"))),
        "__FIRST_LABEL__": _e(str(first_label)),
        "__LAST_LABEL__": _e(str(last_label)),
        "__RUNS__": str(s["runs"]),
        "__CARDS__": cards_html,
        "__VERDICT__": _e(s["verdict"]),
        "__VERDICT_CSS__": "warn" if s["verdict"] == "ATTENTION" else "good",
        "__DIRECTION__": _e(s["direction"]),
        "__DIRECTION_CSS__": direction_cls,
        "__NET_DV__": "%+d" % s["net_delta_vulnerable"],
        "__LATEST_COUNTS__": _e(_counts_text(s["latest_counts"])),
        "__FIRST_COUNTS__": _e(_counts_text(s["first_counts"])),
        "__LATEST_REG__": str(s["latest_regressions"]),
        "__LATEST_IMP__": str(s["latest_improvements"]),
        "__LATEST_CHANGED__": str(s["latest_changed"]),
        "__LATEST_UNCHANGED__": str(s["latest_unchanged"]),
        "__LATEST_MISSING__": str(s["latest_missing"]),
        "__LATEST_NEW__": str(s["latest_new"]),
        "__STABLE__": str(s["stable"]),
        "__STABLE_V__": str(s["stable_vulnerable"]),
        "__STABLE_B__": str(s["stable_blocked"]),
        "__STABLE_LI__": str(s["stable_level_independent"]),
        "__FLAKY__": str(s["flaky"]),
        "__INCOMPLETE__": str(s["incomplete"]),
        "__TARGET_NOTE__": target_note,
        "__TARGET__": _e(", ".join(result.get("targets") or []) or "unknown"),
        "__RUN_ROWS__": "".join(run_rows),
        "__PAIR_ROWS__": "".join(pair_rows),
        "__SURFACE_ROWS__": "".join(surface_rows),
        "__CLASS_OPTIONS__": class_options,
        "__SURFACE_OPTIONS__": surface_options,
        "__HEAD_CELLS__": head_cells,
        "__TASK_ROWS__": "".join(task_rows),
    }
    return re.sub(r"__[A-Z0-9_]+__", lambda m: replacements.get(m.group(0), m.group(0)), template)


def render_history(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        return _render_markdown(result)
    if fmt == "html":
        return _render_html(result)
    if fmt == "text":
        return _render_text(result)
    raise ValueError("unknown history format: %r" % fmt)


def write_history(result, out_dir, force=False):
    """Write history.json, history.md and history.html atomically into out_dir."""
    if os.path.exists(out_dir):
        if not os.path.isdir(out_dir):
            raise ValueError("history output path exists and is not a directory: %s" % out_dir)
        if os.listdir(out_dir) and not force:
            raise ValueError("history output directory is not empty: %s (use --force to overwrite)" % out_dir)
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "json": os.path.join(out_dir, "history.json"),
        "md": os.path.join(out_dir, "history.md"),
        "html": os.path.join(out_dir, "history.html"),
    }
    _write_text_atomic(paths["json"], render_history(result, "json"))
    _write_text_atomic(paths["md"], render_history(result, "md"))
    _write_text_atomic(paths["html"], render_history(result, "html"))
    return paths
