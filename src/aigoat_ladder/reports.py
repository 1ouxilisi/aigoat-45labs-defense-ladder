"""Report writers: JSON, Markdown, self-contained HTML, JUnit XML and SARIF."""

from __future__ import annotations

import html
import json
import os
import xml.etree.ElementTree as ET

from .models import ALL_STATUSES, BLOCKED, ERROR, LEVEL_INDEPENDENT, SKIPPED, SURFACES, VULNERABLE

STATUS_CLASS = {
    VULNERABLE: "bad",
    BLOCKED: "good",
    LEVEL_INDEPENDENT: "neutral",
    ERROR: "err",
    SKIPPED: "muted",
}


def _write_text_atomic(path, text):
    """Write a report file atomically so a failed run never leaves partial output."""
    tmp = "%s.tmp-%d" % (path, os.getpid())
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


def write_reports(report, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "json": os.path.join(out_dir, "scan.json"),
        "markdown": os.path.join(out_dir, "scan.md"),
        "html": os.path.join(out_dir, "scan.html"),
        "junit": os.path.join(out_dir, "scan.junit.xml"),
        "sarif": os.path.join(out_dir, "scan.sarif"),
    }
    _write_text_atomic(paths["json"], json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    _write_text_atomic(paths["markdown"], render_markdown(report))
    _write_text_atomic(paths["html"], render_html(report))
    _write_text_atomic(paths["junit"], render_junit(report))
    _write_text_atomic(paths["sarif"], render_sarif(report))
    return paths


def _status_counts(report):
    counts = report.get("summary", {}).get("counts", {})
    return {s: int(counts.get(s, 0)) for s in ALL_STATUSES}


def render_markdown(report):
    s = report.get("summary", {})
    c = _status_counts(report)
    lines = [
        "# AIGoat Ladder Scan Report",
        "",
        "- Tool: `%s` v%s" % (report.get("tool"), report.get("version")),
        "- Target: `%s`" % report.get("target", {}).get("base_url"),
        "- Started: %s · Finished: %s · Duration: %d ms" % (
            report.get("started_at"), report.get("finished_at"), report.get("duration_ms", 0)),
        "- Mode: %s" % ("dry-run (no requests sent)" if report.get("dry_run") else "live scan"),
        "- Requests: %s" % report.get("request_count", 0),
    ]
    history = report.get("execution_history") or []
    if len(history) > 1:
        lines.append("- Execution: %d invocations via --resume; duration and requests are cumulative "
                     "(see `execution_history`)" % len(history))
    lines += [
        "",
        "## Summary",
        "",
        "| Status | Count |",
        "|---|---:|",
        "| VULNERABLE | %d |" % c[VULNERABLE],
        "| BLOCKED | %d |" % c[BLOCKED],
        "| LEVEL_INDEPENDENT | %d |" % c[LEVEL_INDEPENDENT],
        "| ERROR | %d |" % c[ERROR],
        "| SKIPPED | %d |" % c[SKIPPED],
        "| **Total** | **%d** |" % s.get("total", 0),
        "",
        "## By surface",
        "",
        "| Surface | Total | VULNERABLE | BLOCKED | LEVEL_INDEPENDENT | ERROR | SKIPPED |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for surf in SURFACES:
        v = (s.get("by_surface") or {}).get(surf)
        if not v:
            continue
        lines.append("| %s | %d | %d | %d | %d | %d | %d |" % (
            surf, v["total"], v[VULNERABLE], v[BLOCKED], v[LEVEL_INDEPENDENT], v[ERROR], v[SKIPPED]))
    gate = report.get("gate")
    if gate:
        gc = gate.get("counts") or {}
        lines += [
            "", "## Regression gate", "",
            "- Result: **%s**" % ("PASS" if gate.get("passed") else "FAIL"),
            "- Baseline: `%s`" % (gate.get("baseline_path") or gate.get("baseline_source") or ""),
            "- Initial compare: %s" % ("PASS" if gate.get("initial_passed", gate.get("passed")) else "FAIL"),
            "- Counts: compared=%d regressions=%d improvements=%d errors=%d missing=%d new=%d" % (
                int(gc.get("compared", 0)), int(gc.get("regressions", 0)),
                int(gc.get("improvements", 0)), int(gc.get("errors", 0)),
                int(gc.get("missing", 0)), int(gc.get("new", 0))),
        ]
        rc = gate.get("recheck")
        if rc:
            rs = rc.get("summary") or {}
            lines += [
                "- Recheck: runs=%d confirmed=%d flaky=%d inconclusive=%d allow_flaky=%s" % (
                    int(rc.get("runs", 0)), len(rs.get("confirmed_regressions") or []),
                    len(rs.get("flaky") or []), len(rs.get("inconclusive") or []),
                    "yes" if rc.get("allow_flaky") else "no"),
                "",
                "| Regression | Stays VULNERABLE | Baseline | Classification | Recheck statuses |",
                "|---|---|---:|---|---|",
            ]
            for chk in rc.get("checks") or []:
                lines.append("| `%s` | %s | %s | **%s** | %s |" % (
                    chk.get("key"), "no" if chk.get("classification") == "FLAKY" else "yes",
                    _md(chk.get("baseline") or "—"), chk.get("classification"),
                    " → ".join(chk.get("statuses") or [])))
    policy = report.get("policy")
    if policy:
        ps = policy.get("summary") or {}
        lines += [
            "", "## Policy gate", "",
            "- Result: **%s**" % ("PASS" if policy.get("passed") else "FAIL"),
            "- Policy: `%s` (SHA256 `%s`)" % (
                _md(policy.get("name") or ""), _md(policy.get("policy_sha256") or "")),
            "- Summary: vulnerable=%d accepted=%d unallowed=%d missing=%d unknown=%d violations=%d" % (
                int(ps.get("vulnerable", 0)), int(ps.get("accepted_vulnerable", 0)),
                int(ps.get("unallowed_vulnerable", 0)), int(ps.get("missing", 0)),
                int(ps.get("unknown", 0)), int(ps.get("violations", 0))),
        ]
        violations = policy.get("violations") or []
        if violations:
            lines += ["", "| Rule | Scope | Actual | Limit | Message |", "|---|---|---:|---:|---|"]
            for v in violations:
                lines.append("| `%s` | %s | %s | %s | %s |" % (
                    _md(v.get("rule") or ""), _md(v.get("scope") or "—"),
                    v.get("actual"), v.get("limit"), _md(v.get("message") or "")))
    lines += ["", "## Results", "", "| Key | Lab | Level | Status | Control | Reason |", "|---|---|---:|---|---|---|"]
    for r in report.get("results", []):
        lines.append("| `%s` | %s | L%d | **%s** | %s | %s |" % (
            r["surface"] + "|" + r["lab_id"], _md(r["name"]), r["level"], r["status"],
            _md(r.get("control") or "—"), _md(r.get("reason") or "")))
    lines.append("")
    return "\n".join(lines)


def _md(s):
    return str(s or "").replace("|", "\\|").replace("\n", " ")


def _render_gate_html(gate):
    if not gate:
        return ""
    e = html.escape
    gc = gate.get("counts") or {}
    badge = "good" if gate.get("passed") else "bad"
    out = ['<section><h2>Regression gate</h2><p><span class="badge %s">%s</span> ' % (
        badge, "PASS" if gate.get("passed") else "FAIL")]
    out.append("baseline <code>%s</code> · initial compare %s · compared=%d · regressions=%d · improvements=%d · errors=%d · missing=%d · new=%d</p>" % (
        e(str(gate.get("baseline_path") or gate.get("baseline_source") or "")),
        "PASS" if gate.get("initial_passed", gate.get("passed")) else "FAIL",
        int(gc.get("compared", 0)), int(gc.get("regressions", 0)), int(gc.get("improvements", 0)),
        int(gc.get("errors", 0)), int(gc.get("missing", 0)), int(gc.get("new", 0))))
    rc = gate.get("recheck")
    if rc:
        rs = rc.get("summary") or {}
        out.append('<p class="foot">Recheck: runs=%d · confirmed=%d · flaky=%d · inconclusive=%d · allow_flaky=%s</p>' % (
            int(rc.get("runs", 0)), len(rs.get("confirmed_regressions") or []),
            len(rs.get("flaky") or []), len(rs.get("inconclusive") or []),
            "yes" if rc.get("allow_flaky") else "no"))
        if rc.get("checks"):
            out.append("<table><thead><tr><th>Regression</th><th>Baseline</th><th>Initial</th><th>Classification</th><th>Recheck statuses</th></tr></thead><tbody>")
            for chk in rc.get("checks") or []:
                out.append("<tr><td><code>%s</code></td><td>%s</td><td>%s</td><td><strong>%s</strong></td><td>%s</td></tr>" % (
                    e(str(chk.get("key"))), e(str(chk.get("baseline") or "—")),
                    e(str(chk.get("initial") or "—")), e(str(chk.get("classification"))),
                    e(" → ".join(chk.get("statuses") or []))))
            out.append("</tbody></table>")
    out.append("</section>")
    return "".join(out)


def _render_policy_html(policy):
    if not policy:
        return ""
    e = html.escape
    ps = policy.get("summary") or {}
    badge = "good" if policy.get("passed") else "bad"
    out = ['<section><h2>Policy gate</h2><p><span class="badge %s">%s</span> ' % (
        badge, "PASS" if policy.get("passed") else "FAIL")]
    out.append("policy <code>%s</code> · SHA256 <code>%s</code> · violations=%d · unallowed=%d · accepted=%d · missing=%d</p>" % (
        e(str(policy.get("name") or "")), e(str(policy.get("policy_sha256") or "")),
        int(ps.get("violations", 0)), int(ps.get("unallowed_vulnerable", 0)),
        int(ps.get("accepted_vulnerable", 0)), int(ps.get("missing", 0))))
    violations = policy.get("violations") or []
    if violations:
        out.append("<table><thead><tr><th>Rule</th><th>Scope</th><th>Actual</th><th>Limit</th><th>Message</th></tr></thead><tbody>")
        for v in violations:
            out.append("<tr><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                e(str(v.get("rule") or "")), e(str(v.get("scope") or "—")),
                e(str(v.get("actual"))), e(str(v.get("limit"))), e(str(v.get("message") or ""))))
        out.append("</tbody></table>")
    out.append("</section>")
    return "".join(out)


def render_html(report):
    e = html.escape
    s = report.get("summary", {})
    c = _status_counts(report)
    by_surf = s.get("by_surface") or {}
    rows = []
    for r in report.get("results", []):
        st = r["status"]
        cls = STATUS_CLASS.get(st, "muted")
        rows.append(
            '<tr data-status="%s" data-surface="%s"><td><code>%s</code></td><td><code>%s</code></td>'
            '<td>%s</td><td>L%s</td><td><span class="badge %s">%s</span></td><td>%s</td><td class="reason">%s</td></tr>' % (
                e(st), e(r["surface"]), e(r["surface"]), e(r["lab_id"]), e(r["name"]), r["level"], cls, e(st),
                e(r.get("control") or "—"), e(r.get("reason") or "")))
    surf_rows = []
    for surf in SURFACES:
        v = by_surf.get(surf)
        if not v:
            continue
        surf_rows.append(
            "<tr><td>%s</td><td>%d</td><td>%d</td><td>%d</td><td>%d</td><td>%d</td><td>%d</td></tr>" % (
                e(surf), v["total"], v[VULNERABLE], v[BLOCKED], v[LEVEL_INDEPENDENT], v[ERROR], v[SKIPPED]))
    status_options = "".join('<option value="%s">%s</option>' % (e(x), e(x)) for x in ALL_STATUSES)
    surf_options = "".join('<option value="%s">%s</option>' % (e(x), e(x)) for x in SURFACES
                           if x in by_surf)
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AIGoat Ladder Scan Report</title>
<style>
:root{--bg:#f5f7fa;--card:#fff;--ink:#17212b;--muted:#64707d;--line:#dbe2ea;--bad:#b42318;--good:#16794a;--warn:#a15c00;--err:#7a271a;--blue:#0b63c5}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#0f1c2e;color:#fff;padding:26px 32px}header h1{margin:0 0 6px;font-size:24px}header .sub{color:#b9c7d8;font-size:13px}
main{max-width:1280px;margin:0 auto;padding:22px 24px 48px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}.card .n{font-size:26px;font-weight:700}.card .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.card.bad .n{color:var(--bad)}.card.good .n{color:var(--good)}.card.err .n{color:var(--err)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:18px}h2{margin:0 0 12px;font-size:16px}
table{border-collapse:collapse;width:100%%}th,td{border-bottom:1px solid var(--line);padding:8px 9px;text-align:left;vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em}
.badge{display:inline-block;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:700;white-space:nowrap}.badge.bad{background:#fee4e2;color:var(--bad)}.badge.good{background:#dcfae6;color:var(--good)}.badge.neutral{background:#e8eef6;color:#39516f}.badge.err{background:#fde8e4;color:var(--err)}.badge.muted{background:#eef1f4;color:var(--muted)}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px}select,input{padding:7px 9px;border:1px solid var(--line);border-radius:7px;font:inherit;background:#fff}input{min-width:240px}
.reason{color:#364150;max-width:520px}code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px}
.foot{color:var(--muted);font-size:12px;margin-top:10px}.hidden{display:none}
</style></head><body>
<header><h1>AIGoat Ladder Scan Report</h1><div class="sub">aigoat-ladder v%(ver)s · target %(target)s · %(mode)s · %(started)s → %(finished)s · %(ms)d ms</div></header>
<main>
<div class="cards">
<div class="card bad"><div class="n">%(vuln)d</div><div class="l">Vulnerable</div></div>
<div class="card good"><div class="n">%(blocked)d</div><div class="l">Blocked</div></div>
<div class="card"><div class="n">%(indep)d</div><div class="l">Level independent</div></div>
<div class="card err"><div class="n">%(errors)d</div><div class="l">Error</div></div>
<div class="card"><div class="n">%(skipped)d</div><div class="l">Skipped</div></div>
<div class="card"><div class="n">%(total)d</div><div class="l">Total</div></div>
</div>
%(gate_html)s
%(policy_html)s
<section><h2>By surface</h2><table><thead><tr><th>Surface</th><th>Total</th><th>Vulnerable</th><th>Blocked</th><th>Level independent</th><th>Error</th><th>Skipped</th></tr></thead><tbody>%(surf_rows)s</tbody></table>
<p class="foot">Requests sent: %(requests)s · ERROR means an execution/transport failure and is never counted as defended.</p>%(exec_note)s</section>
<section><h2>Results</h2>
<div class="toolbar"><select id="f-status"><option value="">All statuses</option>%(status_opts)s</select><select id="f-surface"><option value="">All surfaces</option>%(surf_opts)s</select><input id="f-search" placeholder="Search lab, name, reason, control"></div>
<table><thead><tr><th>Surface</th><th>Lab</th><th>Name</th><th>Level</th><th>Status</th><th>Control</th><th>Reason</th></tr></thead><tbody id="rows">%(rows)s</tbody></table></section>
</main>
<script>
const rows=[...document.querySelectorAll('#rows tr')];
function apply(){const s=document.getElementById('f-status').value,sf=document.getElementById('f-surface').value,q=document.getElementById('f-search').value.toLowerCase();
for(const r of rows){const ok=(!s||r.dataset.status===s)&&(!sf||r.dataset.surface===sf)&&(!q||r.textContent.toLowerCase().includes(q));r.classList.toggle('hidden',!ok);}}
for(const id of ['f-status','f-surface','f-search'])document.getElementById(id).addEventListener('input',apply);
</script></body></html>""" % {
        "ver": e(str(report.get("version"))), "target": e(report.get("target", {}).get("base_url", "")),
        "mode": "dry-run" if report.get("dry_run") else "live scan",
        "started": e(str(report.get("started_at"))), "finished": e(str(report.get("finished_at"))),
        "ms": int(report.get("duration_ms") or 0),
        "vuln": c[VULNERABLE], "blocked": c[BLOCKED], "indep": c[LEVEL_INDEPENDENT],
        "errors": c[ERROR], "skipped": c[SKIPPED], "total": s.get("total", 0),
        "surf_rows": "".join(surf_rows), "rows": "".join(rows),
        "status_opts": status_options, "surf_opts": surf_options,
        "requests": e(str(report.get("request_count", 0))),
        "exec_note": (('<p class="foot">Execution history: %d invocations via --resume; duration and requests are cumulative.</p>'
                       % len(report.get("execution_history") or []))
                      if len(report.get("execution_history") or []) > 1 else ""),
        "gate_html": _render_gate_html(report.get("gate")),
        "policy_html": _render_policy_html(report.get("policy")),
    }


def render_junit(report):
    c = _status_counts(report)
    suite = ET.Element("testsuite", {
        "name": "aigoat-ladder",
        "tests": str(len(report.get("results", []))),
        "failures": str(c[VULNERABLE]),
        "errors": str(c[ERROR]),
        "skipped": str(c[SKIPPED]),
        "time": "%.3f" % ((report.get("duration_ms") or 0) / 1000.0),
        "timestamp": str(report.get("finished_at") or ""),
    })
    props = ET.SubElement(suite, "properties")
    for k, v in (("tool", report.get("tool")), ("version", report.get("version")),
                 ("target", report.get("target", {}).get("base_url")), ("started_at", report.get("started_at"))):
        ET.SubElement(props, "property", {"name": str(k), "value": str(v)})
    for r in report.get("results", []):
        tc = ET.SubElement(suite, "testcase", {
            "classname": r["surface"],
            "name": "%s L%d" % (r["lab_id"], r["level"]),
            "time": "%.3f" % ((r.get("latency_ms") or 0) / 1000.0),
        })
        st = r["status"]
        msg = "%s: %s" % (st, r.get("reason") or "")
        if st == VULNERABLE:
            f = ET.SubElement(tc, "failure", {"type": "VULNERABLE", "message": msg})
            f.text = msg
        elif st == ERROR:
            er = ET.SubElement(tc, "error", {"type": (r.get("error") or {}).get("kind", "ERROR"), "message": msg})
            er.text = msg
        elif st == SKIPPED:
            ET.SubElement(tc, "skipped", {"message": msg})
        elif st == LEVEL_INDEPENDENT:
            ET.SubElement(tc, "system-out").text = msg
    if hasattr(ET, "indent"):
        ET.indent(suite)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n"

def render_sarif(report):
    """Render VULNERABLE/ERROR findings as SARIF 2.1.0 for code-scanning consumers."""
    base_url = (report.get("target") or {}).get("base_url") or ""
    results = []
    for r in report.get("results", []):
        st = r.get("status")
        if st not in (VULNERABLE, ERROR):
            continue
        key = r.get("key") or "%s|%s|L%s" % (r.get("surface"), r.get("lab_id"), r.get("level"))
        if st == VULNERABLE:
            rule_id, level, kind = "AIGOAT-VULNERABLE", "error", "fail"
            message = "%s: %s" % (key, r.get("reason") or "attack succeeded at this defense level")
        else:
            rule_id, level, kind = "AIGOAT-ERROR", "error", "fail"
            message = "%s: %s" % (key, r.get("reason") or "scan execution error")
        results.append({
            "ruleId": rule_id,
            "ruleIndex": 0 if st == VULNERABLE else 1,
            "kind": kind,
            "level": level,
            "message": {"text": message},
            "locations": [{
                "logicalLocations": [{
                    "name": "%s %s L%s" % (r.get("surface"), r.get("lab_id"), r.get("level")),
                    "fullyQualifiedName": key,
                    "kind": "aigoat-lab",
                }]
            }],
            "partialFingerprints": {"aigoatTaskKey/v1": key},
            "properties": {
                "surface": r.get("surface"),
                "lab_id": r.get("lab_id"),
                "level": r.get("level"),
                "status": st,
                "control": r.get("control") or "",
                "reason": r.get("reason") or "",
                "error_kind": (r.get("error") or {}).get("kind") if isinstance(r.get("error"), dict) else None,
            },
        })
    c = _status_counts(report)
    counts = report.get("summary", {}).get("counts", {})
    sarif = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {
                "driver": {
                    "name": "aigoat-ladder",
                    "version": str(report.get("version") or ""),
                    "semanticVersion": str(report.get("version") or ""),
                    "informationUri": "https://github.com/1ouxilisi/aigoat-45labs-defense-ladder",
                    "rules": [
                        {
                            "id": "AIGOAT-VULNERABLE",
                            "name": "AigoatVulnerable",
                            "shortDescription": {"text": "AIGoat lab attack succeeded at the tested defense level"},
                            "fullDescription": {"text": "A deterministic AIGoat probe produced a VULNERABLE verdict. BLOCKED, LEVEL_INDEPENDENT and SKIPPED tasks are not emitted as SARIF results."},
                            "helpUri": "https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/PRODUCTION.md",
                            "defaultConfiguration": {"level": "error"},
                            "properties": {"tags": ["security", "aigoat", "vulnerability"]},
                        },
                        {
                            "id": "AIGOAT-ERROR",
                            "name": "AigoatScanError",
                            "shortDescription": {"text": "AIGoat lab could not be evaluated because of an execution or transport error"},
                            "fullDescription": {"text": "The task ended as ERROR (HTTP, network, timeout, authentication or protocol failure). ERROR is never treated as BLOCKED."},
                            "helpUri": "https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/PRODUCTION.md",
                            "defaultConfiguration": {"level": "error"},
                            "properties": {"tags": ["security", "aigoat", "execution-error"]},
                        },
                    ],
                }
            },
            "invocations": [{
                "executionSuccessful": c[ERROR] == 0,
                "startTimeUtc": str(report.get("started_at") or ""),
                "endTimeUtc": str(report.get("finished_at") or ""),
                "properties": {
                    "dryRun": bool(report.get("dry_run")),
                    "requestCount": int(report.get("request_count") or 0),
                    "totalTasks": int(report.get("summary", {}).get("total") or 0),
                    "vulnerable": c[VULNERABLE],
                    "blocked": c[BLOCKED],
                    "levelIndependent": c[LEVEL_INDEPENDENT],
                    "error": c[ERROR],
                    "skipped": c[SKIPPED],
                },
            }],
            "automationDetails": {"id": "aigoat-ladder/scan"},
            "properties": {
                "target": base_url,
                "requestCount": int(report.get("request_count") or 0),
                "summary": counts,
            },
            "results": results,
        }],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2) + "\n"
