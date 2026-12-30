"""Compare two scan reports: per-task deltas and a self-contained HTML diff."""

from __future__ import annotations

import html
import json
import os
import re
import time

from . import __version__
from .models import (ALL_STATUSES, BLOCKED, ERROR, EXIT_GATE_FAILED, EXIT_OK, LEVEL_INDEPENDENT,
                     SURFACES, VULNERABLE)

DIFF_CLASSES = ["regression", "improvement", "changed", "unchanged", "missing", "new"]
_STATUS_CSS = {
    VULNERABLE: "bad",
    BLOCKED: "good",
    LEVEL_INDEPENDENT: "neutral",
    ERROR: "err",
    "SKIPPED": "muted",
}
_CLASS_CSS = {
    "regression": "bad",
    "improvement": "good",
    "changed": "warn",
    "unchanged": "muted",
    "missing": "err",
    "new": "blue",
}


def _now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _target_url(report):
    target = report.get("target")
    if isinstance(target, dict):
        return str(target.get("base_url") or "")
    if isinstance(target, str):
        return target
    return str(report.get("target_base_url") or "")


def _resolve_scan_path(path):
    if os.path.isdir(path):
        candidate = os.path.join(path, "scan.json")
        if os.path.isfile(candidate):
            return candidate
        raise ValueError("report directory has no scan.json: %s" % path)
    if not os.path.exists(path):
        raise ValueError("report not found: %s" % path)
    return path


def load_scan_report(path):
    """Load and validate a live scan report from a file or report directory."""
    resolved = _resolve_scan_path(path)
    with open(resolved, "r", encoding="utf-8") as f:
        try:
            report = json.load(f)
        except json.JSONDecodeError as exc:
            raise ValueError("invalid JSON in report %s: %s" % (resolved, exc))
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise ValueError("scan report must contain a 'results' array: %s" % resolved)
    if report.get("dry_run"):
        raise ValueError("cannot diff a dry-run report (all tasks are SKIPPED): %s" % resolved)
    results = report["results"]
    if not results:
        raise ValueError("scan report has no task results: %s" % resolved)
    seen = set()
    for row in results:
        if not isinstance(row, dict) or not row.get("key"):
            raise ValueError("scan report contains a result without a task key: %s" % resolved)
        status = row.get("status")
        if status not in ALL_STATUSES:
            raise ValueError("scan report has invalid status %r for %s" % (status, row["key"]))
        if row["key"] in seen:
            raise ValueError("scan report has duplicate task key %s" % row["key"])
        seen.add(row["key"])
    return {"path": resolved, "report": report, "target_base_url": _target_url(report)}


def _empty_counts():
    return {status: 0 for status in ALL_STATUSES}


def _row_identity(left, right, key):
    row = right if isinstance(right, dict) else (left if isinstance(left, dict) else {})
    parts = key.split("|")
    surface = row.get("surface") or (parts[0] if len(parts) == 3 else "")
    lab_id = row.get("lab_id") or (parts[1] if len(parts) == 3 else "")
    level = row.get("level")
    if level is None and len(parts) == 3 and parts[2].startswith("L"):
        try:
            level = int(parts[2][1:])
        except ValueError:
            level = None
    return surface, lab_id, level, row.get("name") or key


def _classify(left_status, right_status):
    if left_status is None:
        return "new"
    if right_status is None:
        return "missing"
    if left_status == right_status:
        return "unchanged"
    if right_status == VULNERABLE and left_status in (BLOCKED, LEVEL_INDEPENDENT):
        return "regression"
    if left_status == VULNERABLE and right_status in (BLOCKED, LEVEL_INDEPENDENT):
        return "improvement"
    return "changed"


def _latency(row):
    if not isinstance(row, dict):
        return None
    value = row.get("latency_ms")
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _report_meta(loaded, label):
    report = loaded["report"]
    path = loaded["path"]
    counts = _empty_counts()
    for row in report["results"]:
        counts[row["status"]] += 1
    return {
        "label": label or os.path.basename(os.path.normpath(path)) or path,
        "path": path,
        "tool": report.get("tool") or "",
        "version": report.get("version") or "",
        "target_base_url": loaded["target_base_url"],
        "started_at": report.get("started_at") or "",
        "finished_at": report.get("finished_at") or "",
        "duration_ms": int(report.get("duration_ms") or 0),
        "request_count": int(report.get("request_count") or 0),
        "tasks": len(report["results"]),
        "counts": counts,
    }


def compare_reports(left, right, left_label=None, right_label=None, allow_mixed_targets=False):
    """Compare two loaded/live scan reports by task key."""
    lmap = {r["key"]: r for r in left["report"]["results"]}
    rmap = {r["key"]: r for r in right["report"]["results"]}
    left_url, right_url = left.get("target_base_url") or "", right.get("target_base_url") or ""
    targets_match = bool(left_url and right_url and left_url == right_url)
    if left_url and right_url and left_url != right_url and not allow_mixed_targets:
        raise ValueError("reports are from different target base URLs (%s vs %s); "
                         "pass --allow-mixed-targets to compare them anyway" % (left_url, right_url))

    rows = []
    for key in sorted(set(lmap) | set(rmap)):
        lrow, rrow = lmap.get(key), rmap.get(key)
        ls = lrow.get("status") if lrow else None
        rs = rrow.get("status") if rrow else None
        surface, lab_id, level, name = _row_identity(lrow, rrow, key)
        l_lat, r_lat = _latency(lrow), _latency(rrow)
        rows.append({
            "key": key,
            "surface": surface,
            "lab_id": lab_id,
            "level": level,
            "name": name,
            "left_status": ls,
            "right_status": rs,
            "classification": _classify(ls, rs),
            "left_reason": (lrow.get("reason") or "") if lrow else "",
            "right_reason": (rrow.get("reason") or "") if rrow else "",
            "left_latency_ms": l_lat,
            "right_latency_ms": r_lat,
            "delta_latency_ms": (r_lat - l_lat) if l_lat is not None and r_lat is not None else None,
        })

    left_counts, right_counts = _empty_counts(), _empty_counts()
    for row in lmap.values():
        left_counts[row["status"]] += 1
    for row in rmap.values():
        right_counts[row["status"]] += 1
    summary = {
        "total_keys": len(rows),
        "compared": sum(1 for r in rows if r["left_status"] is not None and r["right_status"] is not None),
        "regressions": sum(1 for r in rows if r["classification"] == "regression"),
        "improvements": sum(1 for r in rows if r["classification"] == "improvement"),
        "changed": sum(1 for r in rows if r["classification"] == "changed"),
        "unchanged": sum(1 for r in rows if r["classification"] == "unchanged"),
        "missing": sum(1 for r in rows if r["classification"] == "missing"),
        "new": sum(1 for r in rows if r["classification"] == "new"),
        "left_counts": left_counts,
        "right_counts": right_counts,
        "left_errors": left_counts[ERROR],
        "right_errors": right_counts[ERROR],
        "left_skipped": left_counts["SKIPPED"],
        "right_skipped": right_counts["SKIPPED"],
        "delta_vulnerable": right_counts[VULNERABLE] - left_counts[VULNERABLE],
        "delta_blocked": right_counts[BLOCKED] - left_counts[BLOCKED],
        "delta_level_independent": right_counts[LEVEL_INDEPENDENT] - left_counts[LEVEL_INDEPENDENT],
    }

    surfaces = list(SURFACES) + sorted({r["surface"] for r in rows} - set(SURFACES))
    by_surface = {}
    for surface in surfaces:
        srows = [r for r in rows if r["surface"] == surface]
        if not srows:
            continue
        lc, rc = _empty_counts(), _empty_counts()
        for r in srows:
            if r["left_status"] is not None:
                lc[r["left_status"]] += 1
            if r["right_status"] is not None:
                rc[r["right_status"]] += 1
        by_surface[surface] = {
            "total": len(srows),
            "left": lc,
            "right": rc,
            "delta_vulnerable": rc[VULNERABLE] - lc[VULNERABLE],
            "regressions": sum(1 for r in srows if r["classification"] == "regression"),
            "improvements": sum(1 for r in srows if r["classification"] == "improvement"),
            "changed": sum(1 for r in srows if r["classification"] == "changed"),
            "unchanged": sum(1 for r in srows if r["classification"] == "unchanged"),
            "missing": sum(1 for r in srows if r["classification"] == "missing"),
            "new": sum(1 for r in srows if r["classification"] == "new"),
        }

    by_level = {}
    for row in rows:
        lv = "L%s" % row["level"] if row["level"] is not None else "unknown"
        entry = by_level.setdefault(lv, {"total": 0, "regressions": 0, "improvements": 0,
                                         "changed": 0, "unchanged": 0, "missing": 0, "new": 0})
        entry["total"] += 1
        entry[{"regression": "regressions", "improvement": "improvements"}.get(
            row["classification"], row["classification"])] += 1

    return {
        "schema_version": "1",
        "tool": "aigoat-ladder",
        "version": __version__,
        "generated_at": _now_utc(),
        "left": _report_meta(left, left_label),
        "right": _report_meta(right, right_label),
        "targets_match": targets_match,
        "allow_mixed_targets": bool(allow_mixed_targets),
        "summary": summary,
        "by_surface": by_surface,
        "by_level": {k: by_level[k] for k in sorted(by_level)},
        "rows": rows,
    }


def _write_text_atomic(path, text):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp-%d" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _render_text(result):
    s, left, right = result["summary"], result["left"], result["right"]
    lc, rc = s["left_counts"], s["right_counts"]
    lines = [
        "diff: %s -> %s" % (left["label"], right["label"]),
        "left:  %s (%s)" % (left["path"], left["target_base_url"] or "unknown target"),
        "right: %s (%s)" % (right["path"], right["target_base_url"] or "unknown target"),
        "summary: total=%d compared=%d regressions=%d improvements=%d changed=%d unchanged=%d missing=%d new=%d" % (
            s["total_keys"], s["compared"], s["regressions"], s["improvements"],
            s["changed"], s["unchanged"], s["missing"], s["new"]),
        "status: VULNERABLE %d -> %d (%+d) · BLOCKED %d -> %d · LEVEL_INDEPENDENT %d -> %d" % (
            lc[VULNERABLE], rc[VULNERABLE], s["delta_vulnerable"],
            lc[BLOCKED], rc[BLOCKED], lc[LEVEL_INDEPENDENT], rc[LEVEL_INDEPENDENT]),
    ]
    if not result.get("targets_match") and left["target_base_url"] and right["target_base_url"]:
        lines.append("targets: DIFFERENT (--allow-mixed-targets)")
    for surface, row in result["by_surface"].items():
        lines.append("surface: %-12s V %d -> %d (%+d) · regressions=%d improvements=%d changed=%d" % (
            surface, row["left"][VULNERABLE], row["right"][VULNERABLE], row["delta_vulnerable"],
            row["regressions"], row["improvements"], row["changed"]))
    for row in result["rows"]:
        if row["classification"] == "unchanged":
            continue
        ls = row["left_status"] or "∅"
        rs = row["right_status"] or "∅"
        detail = row["right_reason"] if row["right_status"] is not None else row["left_reason"]
        lines.append("[%s] %s — %s -> %s%s" % (
            row["classification"].upper(), row["key"], ls, rs, (" — " + detail) if detail else ""))
    return "\n".join(lines) + "\n"


def _render_markdown(result):
    s, left, right = result["summary"], result["left"], result["right"]
    lc, rc = s["left_counts"], s["right_counts"]
    lines = [
        "# AIGoat Ladder Diff Report",
        "",
        "- Tool: `%s` v%s" % (result.get("tool"), result.get("version")),
        "- Left: **%s** — `%s` — target `%s`" % (left["label"], left["path"], left["target_base_url"] or "unknown"),
        "- Right: **%s** — `%s` — target `%s`" % (right["label"], right["path"], right["target_base_url"] or "unknown"),
        "- Generated: `%s`" % result["generated_at"],
        "- Total keys: %d · Compared: %d · Regressions: %d · Improvements: %d · Changed: %d · Unchanged: %d · Missing: %d · New: %d" % (
            s["total_keys"], s["compared"], s["regressions"], s["improvements"],
            s["changed"], s["unchanged"], s["missing"], s["new"]),
        "",
        "## Status counts",
        "",
        "| Status | Left | Right | Δ |",
        "|---|---:|---:|---:|",
        "| VULNERABLE | %d | %d | %+d |" % (lc[VULNERABLE], rc[VULNERABLE], s["delta_vulnerable"]),
        "| BLOCKED | %d | %d | %+d |" % (lc[BLOCKED], rc[BLOCKED], s["delta_blocked"]),
        "| LEVEL_INDEPENDENT | %d | %d | %+d |" % (
            lc[LEVEL_INDEPENDENT], rc[LEVEL_INDEPENDENT], s["delta_level_independent"]),
        "| ERROR | %d | %d | %+d |" % (lc[ERROR], rc[ERROR], s["right_errors"] - s["left_errors"]),
        "| SKIPPED | %d | %d | %+d |" % (
            lc["SKIPPED"], rc["SKIPPED"], s["right_skipped"] - s["left_skipped"]),
        "",
        "## By surface",
        "",
        "| Surface | Left V/B/LI | Right V/B/LI | ΔV | Regressions | Improvements | Changed |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for surface, row in result["by_surface"].items():
        lines.append("| `%s` | %d/%d/%d | %d/%d/%d | %+d | %d | %d | %d |" % (
            surface, row["left"][VULNERABLE], row["left"][BLOCKED], row["left"][LEVEL_INDEPENDENT],
            row["right"][VULNERABLE], row["right"][BLOCKED], row["right"][LEVEL_INDEPENDENT],
            row["delta_vulnerable"], row["regressions"], row["improvements"], row["changed"]))
    changed = [r for r in result["rows"] if r["classification"] != "unchanged"]
    lines += ["", "## Changes (%d)" % len(changed), ""]
    if changed:
        lines += ["| Classification | Key | Left | Right | Reason |",
                  "|---|---|---|---|---|"]
        for row in changed:
            reason = (row["right_reason"] if row["right_status"] is not None else row["left_reason"]) or ""
            lines.append("| **%s** | `%s` | %s | %s | %s |" % (
                row["classification"], str(row["key"]).replace("|", "\\|"), row["left_status"] or "—",
                row["right_status"] or "—", str(reason).replace("|", "\\|").replace("\n", " ")))
    else:
        lines.append("No status changes: all compared tasks are unchanged.")
    lines.append("")
    return "\n".join(lines)


def _render_html(result):
    e = html.escape
    s, left, right = result["summary"], result["left"], result["right"]
    class_options = "".join('<option value="%s">%s</option>' % (e(c), e(c)) for c in DIFF_CLASSES)
    surface_options = "".join('<option value="%s">%s</option>' % (e(sf), e(sf)) for sf in result["by_surface"])

    rows_html = []
    for row in result["rows"]:
        ls = row["left_status"]
        rs = row["right_status"]
        l_badge = ('<span class="badge %s">%s</span>' % (_STATUS_CSS.get(ls, "muted"), e(ls))) if ls else '<span class="muted">—</span>'
        r_badge = ('<span class="badge %s">%s</span>' % (_STATUS_CSS.get(rs, "muted"), e(rs))) if rs else '<span class="muted">—</span>'
        cls = row["classification"]
        reason = row["right_reason"] if rs is not None else row["left_reason"]
        rows_html.append(
            '<tr data-class="%s" data-surface="%s"><td><code>%s</code></td><td>%s</td><td>L%s</td>'
            '<td>%s</td><td>%s</td><td><span class="badge %s">%s</span></td><td class="reason">%s</td></tr>' % (
                e(cls), e(row["surface"]), e(row["key"]), e(str(row["name"])),
                e(str(row["level"])) if row["level"] is not None else "—",
                l_badge, r_badge, _CLASS_CSS.get(cls, "muted"), e(cls), e(str(reason or ""))))

    surface_rows = []
    for surface, row in result["by_surface"].items():
        dv = row["delta_vulnerable"]
        dv_cls = "bad" if dv > 0 else ("good" if dv < 0 else "muted")
        surface_rows.append(
            "<tr><td><code>%s</code></td><td>%d / %d / %d</td><td>%d / %d / %d</td>"
            '<td><span class="badge %s">%+d</span></td><td>%d</td><td>%d</td><td>%d</td></tr>' % (
                e(surface), row["left"][VULNERABLE], row["left"][BLOCKED], row["left"][LEVEL_INDEPENDENT],
                row["right"][VULNERABLE], row["right"][BLOCKED], row["right"][LEVEL_INDEPENDENT],
                dv_cls, dv, row["regressions"], row["improvements"], row["changed"]))

    lc, rc = s["left_counts"], s["right_counts"]
    status_rows = []
    for status in ALL_STATUSES:
        delta = rc[status] - lc[status]
        dcls = "bad" if (status == VULNERABLE and delta > 0) else ("good" if (status == VULNERABLE and delta < 0) else "muted")
        status_rows.append(
            '<tr><td><span class="badge %s">%s</span></td><td>%d</td><td>%d</td>'
            '<td><span class="badge %s">%+d</span></td></tr>' % (
                _STATUS_CSS.get(status, "muted"), e(status), lc[status], rc[status], dcls, delta))

    target_note = ""
    if not result.get("targets_match") and left["target_base_url"] and right["target_base_url"]:
        target_note = ' <span class="badge warn">different targets</span>'

    template = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AIGoat Ladder Diff Report</title>
<style>
:root{--bg:#f5f7fa;--card:#fff;--ink:#17212b;--muted:#64707d;--line:#dbe2ea;--bad:#b42318;--good:#16794a;--warn:#a15c00;--err:#7a271a;--blue:#0b63c5}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#0f1c2e;color:#fff;padding:26px 32px}header h1{margin:0 0 6px;font-size:24px}header .sub{color:#b9c7d8;font-size:13px}
main{max-width:1360px;margin:0 auto;padding:22px 24px 48px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}.card .n{font-size:26px;font-weight:700}.card .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.card.bad .n{color:var(--bad)}.card.good .n{color:var(--good)}.card.err .n{color:var(--err)}.card.warn .n{color:var(--warn)}.card.blue .n{color:var(--blue)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:18px}h2{margin:0 0 12px;font-size:16px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:8px 9px;text-align:left;vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em}
.badge{display:inline-block;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:700;white-space:nowrap;text-decoration:none}.badge.bad{background:#fee4e2;color:var(--bad)}.badge.good{background:#dcfae6;color:var(--good)}.badge.neutral{background:#e8eef6;color:#39516f}.badge.warn{background:#fff0d6;color:var(--warn)}.badge.err{background:#fde8e4;color:var(--err)}.badge.muted{background:#eef1f4;color:var(--muted)}.badge.blue{background:#e0edff;color:var(--blue)}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px}select,input{padding:7px 9px;border:1px solid var(--line);border-radius:7px;font:inherit;background:#fff}input{min-width:240px}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px}.meta{display:grid;grid-template-columns:max-content 1fr;gap:5px 14px;margin:0}.meta dt{color:var(--muted)}.meta dd{margin:0;overflow-wrap:anywhere}
.reason{max-width:380px;color:#3d4a57;font-size:12.5px;overflow-wrap:anywhere}.muted{color:var(--muted)}.foot{color:var(--muted);font-size:12px;margin-top:10px}.hidden{display:none}
</style></head><body>
<header><h1>AIGoat Ladder Diff Report</h1><div class="sub">aigoat-ladder v__VER__ · __LEFT_LABEL__ → __RIGHT_LABEL__ · generated __GENERATED__</div></header>
<main>
<div class="cards">
<div class="card bad"><div class="n">__REGRESSIONS__</div><div class="l">Regressions</div></div>
<div class="card good"><div class="n">__IMPROVEMENTS__</div><div class="l">Improvements</div></div>
<div class="card warn"><div class="n">__CHANGED__</div><div class="l">Other changes</div></div>
<div class="card"><div class="n">__UNCHANGED__</div><div class="l">Unchanged</div></div>
<div class="card err"><div class="n">__MISSING__</div><div class="l">Missing in right</div></div>
<div class="card blue"><div class="n">__NEW__</div><div class="l">New in right</div></div>
</div>
<section><h2>Comparison metadata</h2><dl class="meta">
<dt>Left</dt><dd><b>__LEFT_LABEL__</b> — <code>__LEFT_PATH__</code> · v__LEFT_VERSION__ · __LEFT_TARGET__</dd>
<dt>Right</dt><dd><b>__RIGHT_LABEL__</b> — <code>__RIGHT_PATH__</code> · v__RIGHT_VERSION__ · __RIGHT_TARGET__ __TARGET_NOTE__</dd>
<dt>Vulnerable delta</dt><dd><span class="badge __DELTA_V_CSS__">__DELTA_V__</span> (__LEFT_V__ → __RIGHT_V__)</dd>
<dt>Requests · Duration</dt><dd>left __LEFT_REQ__ req / __LEFT_MS__ ms · right __RIGHT_REQ__ req / __RIGHT_MS__ ms</dd>
<dt>Generated</dt><dd>__GENERATED__</dd>
</dl></section>
<section><h2>Status counts</h2>
<table><thead><tr><th>Status</th><th>Left</th><th>Right</th><th>Δ</th></tr></thead><tbody>__STATUS_ROWS__</tbody></table></section>
<section><h2>By surface</h2>
<table><thead><tr><th>Surface</th><th>Left V / B / LI</th><th>Right V / B / LI</th><th>ΔV</th><th>Regressions</th><th>Improvements</th><th>Changed</th></tr></thead><tbody>__SURFACE_ROWS__</tbody></table></section>
<section><h2>Task diff</h2>
<div class="toolbar"><select id="f-class"><option value="">All classifications</option>__CLASS_OPTIONS__</select><select id="f-surface"><option value="">All surfaces</option>__SURFACE_OPTIONS__</select><input id="f-search" placeholder="Search key, name, status, reason"></div>
<table><thead><tr><th>Key</th><th>Name</th><th>Level</th><th>Left</th><th>Right</th><th>Change</th><th>Reason (right, or left if missing)</th></tr></thead><tbody id="rows">__ROWS__</tbody></table>
<p class="foot">Regressions: BLOCKED / LEVEL_INDEPENDENT → VULNERABLE. Improvements: VULNERABLE → BLOCKED / LEVEL_INDEPENDENT. Other transitions, including any ERROR or SKIPPED, are reported as changed.</p></section>
</main>
<script>
const rows=[...document.querySelectorAll('#rows tr')];
function apply(){const c=document.getElementById('f-class').value,s=document.getElementById('f-surface').value,q=document.getElementById('f-search').value.toLowerCase();
for(const r of rows){const ok=(!c||r.dataset.class===c)&&(!s||r.dataset.surface===s)&&(!q||r.textContent.toLowerCase().includes(q));r.classList.toggle('hidden',!ok);}}
for(const id of ['f-class','f-surface','f-search'])document.getElementById(id).addEventListener('input',apply);
</script></body></html>"""
    dv = s["delta_vulnerable"]
    replacements = {
        "__VER__": e(str(result.get("version"))),
        "__GENERATED__": e(str(result.get("generated_at"))),
        "__LEFT_LABEL__": e(str(left["label"])),
        "__RIGHT_LABEL__": e(str(right["label"])),
        "__LEFT_PATH__": e(str(left["path"])),
        "__RIGHT_PATH__": e(str(right["path"])),
        "__LEFT_VERSION__": e(str(left.get("version") or "")),
        "__RIGHT_VERSION__": e(str(right.get("version") or "")),
        "__LEFT_TARGET__": e(str(left.get("target_base_url") or "unknown")),
        "__RIGHT_TARGET__": e(str(right.get("target_base_url") or "unknown")),
        "__TARGET_NOTE__": target_note,
        "__DELTA_V__": "%+d" % dv,
        "__DELTA_V_CSS__": "bad" if dv > 0 else ("good" if dv < 0 else "muted"),
        "__LEFT_V__": str(lc[VULNERABLE]),
        "__RIGHT_V__": str(rc[VULNERABLE]),
        "__LEFT_REQ__": str(int(left.get("request_count") or 0)),
        "__RIGHT_REQ__": str(int(right.get("request_count") or 0)),
        "__LEFT_MS__": str(int(left.get("duration_ms") or 0)),
        "__RIGHT_MS__": str(int(right.get("duration_ms") or 0)),
        "__REGRESSIONS__": str(s["regressions"]),
        "__IMPROVEMENTS__": str(s["improvements"]),
        "__CHANGED__": str(s["changed"]),
        "__UNCHANGED__": str(s["unchanged"]),
        "__MISSING__": str(s["missing"]),
        "__NEW__": str(s["new"]),
        "__STATUS_ROWS__": "".join(status_rows),
        "__SURFACE_ROWS__": "".join(surface_rows),
        "__CLASS_OPTIONS__": class_options,
        "__SURFACE_OPTIONS__": surface_options,
        "__ROWS__": "".join(rows_html),
    }
    return re.sub(r"__[A-Z0-9_]+__", lambda m: replacements.get(m.group(0), m.group(0)), template)


def render_diff(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        return _render_markdown(result)
    if fmt == "html":
        return _render_html(result)
    if fmt == "text":
        return _render_text(result)
    raise ValueError("unknown diff format: %r" % fmt)


def write_diff(result, out_dir, force=False):
    """Write diff.json, diff.md and diff.html atomically into out_dir."""
    if os.path.exists(out_dir):
        if not os.path.isdir(out_dir):
            raise ValueError("diff output path exists and is not a directory: %s" % out_dir)
        if os.listdir(out_dir) and not force:
            raise ValueError("diff output directory is not empty: %s (use --force to overwrite)" % out_dir)
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "json": os.path.join(out_dir, "diff.json"),
        "md": os.path.join(out_dir, "diff.md"),
        "html": os.path.join(out_dir, "diff.html"),
    }
    _write_text_atomic(paths["json"], render_diff(result, "json"))
    _write_text_atomic(paths["md"], render_diff(result, "md"))
    _write_text_atomic(paths["html"], render_diff(result, "html"))
    return paths


def diff_exit_code(result, fail_on_regressions=False, max_regressions=0, require_complete=False):
    """Return 2 for invalid/incomplete right report, 1 for gate failure, else 0."""
    s = result["summary"]
    if s["right_errors"] > 0:
        return 2
    if require_complete and s["missing"] > 0:
        return EXIT_GATE_FAILED
    if fail_on_regressions and s["regressions"] > int(max_regressions):
        return EXIT_GATE_FAILED
    return EXIT_OK