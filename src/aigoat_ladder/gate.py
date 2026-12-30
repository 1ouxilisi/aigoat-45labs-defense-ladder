"""Regression gate: compare a scan report with a baseline."""

from __future__ import annotations

import html
import json
import os
import re
import time
import xml.etree.ElementTree as ET

from . import __version__
from .diff import _write_text_atomic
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

def prepare_gate_result(result, report_path="", baseline_path=None, version=None,
                        generated_at=None):
    """Enrich a compare() result with stable report metadata for all formats."""
    out = dict(result)
    out["schema_version"] = str(out.get("schema_version") or "1")
    out["tool"] = "aigoat-ladder"
    out["version"] = str(version or __version__)
    out["verdict"] = "PASS" if out.get("passed") else "FAIL"
    out["generated_at"] = generated_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if report_path:
        out["report"] = report_path
    if baseline_path:
        out["baseline_path"] = baseline_path
    elif not out.get("baseline_path"):
        out["baseline_path"] = ""
    return out


def _e(value):
    return html.escape(str(value), quote=True)


def _md(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def _gate_counts(result):
    raw = result.get("counts") or {}
    keys = ("compared", "regressions", "improvements", "errors", "skipped", "missing", "new")
    return {k: int(raw.get(k, 0) or 0) for k in keys}


def _gate_thresholds(result):
    raw = result.get("thresholds") or {}
    return {
        "max_regressions": int(raw.get("max_regressions", 0) or 0),
        "max_errors": int(raw.get("max_errors", 0) or 0),
        "require_complete": bool(raw.get("require_complete", False)),
    }


def gate_violations(result):
    """Return the itemized failures that make the gate fail (empty for PASS).

    A PASS gate never emits SARIF/JUnit failures even when thresholds permit a
    small number of regressions or errors.  For rechecked gates the effective
    classifications (confirmed / flaky / inconclusive) are reported instead of
    the raw initial regressions.
    """
    if result.get("passed"):
        return []
    thresholds = _gate_thresholds(result)
    violations = []
    recheck = result.get("recheck") if isinstance(result.get("recheck"), dict) else None
    if recheck:
        checks = recheck.get("checks") or []
        allow_flaky = bool(recheck.get("allow_flaky"))
        for check in checks:
            cls = str(check.get("classification") or "")
            key = check.get("key") or ""
            runs = int(check.get("runs", recheck.get("runs", 0)) or 0)
            statuses = list(check.get("statuses") or [])
            base_item = {
                "category": "regression",
                "key": key,
                "baseline": check.get("baseline"),
                "current": check.get("initial") or check.get("current"),
                "reason": check.get("initial_reason") or check.get("reason") or "",
                "classification": cls,
                "runs": runs,
                "statuses": statuses,
                "counts": check.get("counts") or {},
            }
            if cls == "CONFIRMED_REGRESSION":
                item = dict(base_item)
                item["message"] = "confirmed regression in %d recheck run(s): %s (%s -> %s)" % (
                    runs, ", ".join(statuses), item["baseline"], item["current"])
                violations.append(item)
            elif cls == "FLAKY" and not allow_flaky:
                item = dict(base_item)
                item["category"] = "flaky"
                item["message"] = "flaky regression in %d recheck run(s): %s" % (
                    runs, ", ".join(statuses))
                violations.append(item)
            elif cls == "INCONCLUSIVE":
                item = dict(base_item)
                item["category"] = "inconclusive"
                item["message"] = "inconclusive recheck in %d run(s) due to ERROR: %s" % (
                    runs, ", ".join(statuses))
                violations.append(item)
    else:
        regressions = result.get("regressions") or []
        if len(regressions) > thresholds["max_regressions"]:
            for row in regressions:
                violations.append({
                    "category": "regression",
                    "key": row.get("key") or "",
                    "baseline": row.get("baseline"),
                    "current": row.get("current"),
                    "reason": row.get("reason") or "",
                    "message": "%s regressed %s -> %s" % (
                        row.get("key") or "", row.get("baseline"), row.get("current")),
                })
    errors = result.get("errors") or []
    if len(errors) > thresholds["max_errors"]:
        for row in errors:
            violations.append({
                "category": "error",
                "key": row.get("key") or "",
                "baseline": None,
                "current": ERROR,
                "reason": row.get("reason") or "",
                "message": "%s ERROR: %s" % (row.get("key") or "", row.get("reason") or ""),
            })
    missing = result.get("missing") or []
    if thresholds["require_complete"] and missing:
        for row in missing:
            violations.append({
                "category": "missing",
                "key": row.get("key") or "",
                "baseline": row.get("baseline"),
                "current": "MISSING",
                "reason": "baseline task missing from scan report",
                "message": "%s missing from current report (baseline %s)" % (
                    row.get("key") or "", row.get("baseline")),
            })
    return violations


def _render_gate_text(result):
    cc = _gate_counts(result)
    lines = ["regression gate: %s" % ("PASS" if result.get("passed") else "FAIL"),
             "compared=%d regressions=%d improvements=%d errors=%d skipped=%d missing=%d new=%d" % (
                 cc["compared"], cc["regressions"], cc["improvements"], cc["errors"],
                 cc["skipped"], cc["missing"], cc["new"])]
    for item in result.get("regressions") or []:
        lines.append("[REGRESSION] %s: %s -> %s — %s" % (
            item.get("key"), item.get("baseline"), item.get("current"), item.get("reason") or ""))
    for item in result.get("errors") or []:
        lines.append("[ERROR] %s — %s" % (item.get("key"), item.get("reason") or ""))
    if result.get("missing"):
        thresholds = _gate_thresholds(result)
        lines.append("[MISSING] %d baseline task(s) not present in this report%s" % (
            len(result["missing"]),
            "" if thresholds["require_complete"] else " (allowed)"))
    return "\n".join(lines) + "\n"


def _render_gate_markdown(result):
    cc = _gate_counts(result)
    th = _gate_thresholds(result)
    lines = [
        "# Regression Gate Report",
        "",
        "**Verdict: %s**" % ("PASS" if result.get("passed") else "FAIL"),
        "",
        "- Tool: `%s` v%s" % (result.get("tool") or "aigoat-ladder", result.get("version") or __version__),
        "- Report: `%s`" % _md(result.get("report") or "—"),
        "- Baseline: `%s`" % _md(result.get("baseline_path") or "—"),
        "- Baseline source: %s" % _md(result.get("baseline_source") or "—"),
        "- Generated: %s" % (result.get("generated_at") or "—"),
        "- Initial compare: %s" % (
            "PASS" if result.get("initial_passed", result.get("passed")) else "FAIL"),
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        "| Compared | %d |" % cc["compared"],
        "| Regressions | %d |" % cc["regressions"],
        "| Improvements | %d |" % cc["improvements"],
        "| Errors | %d |" % cc["errors"],
        "| Skipped | %d |" % cc["skipped"],
        "| Missing | %d |" % cc["missing"],
        "| New | %d |" % cc["new"],
        "",
        "## Thresholds",
        "",
        "- `max_regressions`: %d" % th["max_regressions"],
        "- `max_errors`: %d" % th["max_errors"],
        "- `require_complete`: %s" % ("true" if th["require_complete"] else "false"),
        "",
        "## Regressions (%d)" % len(result.get("regressions") or []),
        "",
    ]
    regressions = result.get("regressions") or []
    if regressions:
        lines += ["| Key | Baseline | Current | Reason |", "|---|---|---|---|"]
        for row in regressions:
            lines.append("| `%s` | %s | %s | %s |" % (
                _md(row.get("key")), _md(row.get("baseline")), _md(row.get("current")),
                _md(row.get("reason") or "—")))
    else:
        lines.append("None.")
    lines += ["", "## Improvements (%d)" % len(result.get("improvements") or []), ""]
    improvements = result.get("improvements") or []
    if improvements:
        lines += ["| Key | Baseline | Current | Reason |", "|---|---|---|---|"]
        for row in improvements:
            lines.append("| `%s` | %s | %s | %s |" % (
                _md(row.get("key")), _md(row.get("baseline")), _md(row.get("current")),
                _md(row.get("reason") or "—")))
    else:
        lines.append("None.")
    lines += ["", "## Errors (%d)" % len(result.get("errors") or []), ""]
    errors = result.get("errors") or []
    if errors:
        lines += ["| Key | Reason |", "|---|---|"]
        for row in errors:
            lines.append("| `%s` | %s |" % (_md(row.get("key")), _md(row.get("reason") or "—")))
    else:
        lines.append("None.")
    lines += ["", "## Missing baseline tasks (%d)" % len(result.get("missing") or []), ""]
    missing = result.get("missing") or []
    if missing:
        lines += ["| Key | Baseline |", "|---|---|"]
        for row in missing:
            lines.append("| `%s` | %s |" % (_md(row.get("key")), _md(row.get("baseline"))))
    else:
        lines.append("None.")
    lines += ["", "## New tasks (%d)" % len(result.get("new") or []), ""]
    new = result.get("new") or []
    if new:
        lines += ["| Key | Current |", "|---|---|"]
        for row in new:
            lines.append("| `%s` | %s |" % (_md(row.get("key")), _md(row.get("current"))))
    else:
        lines.append("None.")
    recheck = result.get("recheck") if isinstance(result.get("recheck"), dict) else None
    if recheck:
        rs = recheck.get("summary") or {}
        lines += [
            "", "## Recheck", "",
            "- Runs: %d" % int(recheck.get("runs", 0) or 0),
            "- allow_flaky: %s" % ("yes" if recheck.get("allow_flaky") else "no"),
            "- Confirmed: %d · Flaky: %d · Inconclusive: %d" % (
                len(rs.get("confirmed_regressions") or []), len(rs.get("flaky") or []),
                len(rs.get("inconclusive") or [])),
            "",
        ]
        checks = recheck.get("checks") or []
        if checks:
            lines += ["| Key | Classification | Statuses | Runs |", "|---|---|---|---:|"]
            for check in checks:
                lines.append("| `%s` | **%s** | %s | %d |" % (
                    _md(check.get("key")), _md(check.get("classification")),
                    _md(", ".join(check.get("statuses") or [])), int(check.get("runs", 0) or 0)))
        else:
            lines.append("No recheck candidates.")
    lines.append("")
    return "\n".join(lines)


_GATE_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Regression Gate Report</title>
<style>
:root{--bg:#f5f7fa;--card:#fff;--ink:#17212b;--muted:#64707d;--line:#dbe2ea;--bad:#b42318;--good:#16794a;--warn:#a15c00;--err:#7a271a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#0f1c2e;color:#fff;padding:26px 32px}header h1{margin:0 6px 6px 0;font-size:24px;display:inline-block}header .sub{color:#b9c7d8;font-size:13px}
.verdict{display:inline-block;border-radius:999px;padding:4px 12px;font-size:12px;font-weight:800;vertical-align:middle}
.verdict.pass{background:#dcfae6;color:#0f6b3f}.verdict.fail{background:#fee4e2;color:#a61b14}
main{max-width:1400px;margin:0 auto;padding:22px 24px 48px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}.card .n{font-size:26px;font-weight:700}.card .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.card.bad .n{color:var(--bad)}.card.good .n{color:var(--good)}.card.warn .n{color:var(--warn)}.card.err .n{color:var(--err)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:18px;overflow-x:auto}h2{margin:0 0 12px;font-size:16px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:8px 9px;text-align:left;vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em}
.badge{display:inline-block;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:700;white-space:nowrap}.badge.bad{background:#fee4e2;color:var(--bad)}.badge.good{background:#dcfae6;color:var(--good)}.badge.warn{background:#fff0d6;color:var(--warn)}.badge.err{background:#fde8e4;color:var(--err)}.badge.muted{background:#eef1f4;color:var(--muted)}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px}.reason{max-width:520px;color:#3d4a57;font-size:12.5px;overflow-wrap:anywhere}.muted{color:var(--muted)}
dl.meta{display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:0}dl.meta dt{color:var(--muted)}dl.meta dd{margin:0;overflow-wrap:anywhere}
</style></head><body>
<header><h1>Regression Gate Report</h1><span class="verdict __VERDICT_CSS__">__VERDICT__</span><div class="sub">aigoat-ladder v__VERSION__ · generated __GENERATED__</div></header>
<main>
<div class="cards">__CARDS__</div>
<section><h2>Gate &amp; report</h2>
<dl class="meta">
<dt>Report</dt><dd><code>__REPORT__</code></dd>
<dt>Baseline</dt><dd><code>__BASELINE__</code></dd>
<dt>Baseline source</dt><dd>__BASELINE_SOURCE__</dd>
<dt>Generated</dt><dd>__GENERATED__</dd>
<dt>Initial compare</dt><dd>__INITIAL__</dd>
<dt>Thresholds</dt><dd>max_regressions=__MAX_REGRESSIONS__ · max_errors=__MAX_ERRORS__ · require_complete=__REQUIRE_COMPLETE__</dd>
</dl></section>
<section><h2>Itemized gate failures (__VIOLATIONS_N__)</h2>
__VIOLATIONS_BLOCK__
</section>
<section><h2>Regressions (__REGRESSIONS_N__)</h2>
__REGRESSIONS_BLOCK__
</section>
<section><h2>Improvements (__IMPROVEMENTS_N__)</h2>
__IMPROVEMENTS_BLOCK__
</section>
<section><h2>Errors (__ERRORS_N__)</h2>
__ERRORS_BLOCK__
</section>
<section><h2>Missing baseline tasks (__MISSING_N__)</h2>
__MISSING_BLOCK__
</section>
<section><h2>New tasks (__NEW_N__)</h2>
__NEW_BLOCK__
</section>
__RECHECK_SECTION__
<p class="muted">PASS means regressions, errors and (when enabled) missing tasks are within the configured thresholds. A PASS gate emits zero SARIF results and one passing JUnit test. Recheck classifications override the raw initial regression count when present.</p>
</main></body></html>
"""


def _html_rows(rows, columns, render_cell):
    if not rows:
        return '<p class="muted">None.</p>'
    head = "".join("<th>%s</th>" % _e(c) for c in columns)
    body = []
    for row in rows:
        body.append("<tr>%s</tr>" % "".join("<td>%s</td>" % render_cell(row, i) for i in range(len(columns))))
    return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (head, "".join(body))


def _render_gate_html(result):
    cc = _gate_counts(result)
    th = _gate_thresholds(result)
    violations = gate_violations(result)
    cards = [
        ("good" if result.get("passed") else "bad", "PASS" if result.get("passed") else "FAIL", "Verdict"),
        ("", str(cc["compared"]), "Compared"),
        ("bad" if cc["regressions"] else "good", str(cc["regressions"]), "Regressions"),
        ("good" if cc["improvements"] else "", str(cc["improvements"]), "Improvements"),
        ("err" if cc["errors"] else "", str(cc["errors"]), "Errors"),
        ("warn" if cc["skipped"] else "", str(cc["skipped"]), "Skipped"),
        ("bad" if cc["missing"] and th["require_complete"] else ("warn" if cc["missing"] else ""),
         str(cc["missing"]), "Missing"),
        ("", str(cc["new"]), "New"),
    ]
    cards_html = "".join(
        '<div class="card %s"><div class="n">%s</div><div class="l">%s</div></div>' % (
            cls, _e(n), _e(lbl)) for cls, n, lbl in cards)
    violations_block = _html_rows(
        violations, ["Category", "Key", "Detail"],
        lambda row, i: (
            '<span class="badge bad">%s</span>' % _e(row.get("category")) if i == 0 else
            ("<code>%s</code>" % _e(row.get("key")) if i == 1 else _e(row.get("message")))))
    regressions_block = _html_rows(
        result.get("regressions") or [], ["Key", "Baseline", "Current", "Reason"],
        lambda row, i: (
            "<code>%s</code>" % _e(row.get("key")) if i == 0 else
            _e(row.get("baseline") if i == 1 else row.get("current") if i == 2 else (row.get("reason") or "—"))))
    improvements_block = _html_rows(
        result.get("improvements") or [], ["Key", "Baseline", "Current", "Reason"],
        lambda row, i: (
            "<code>%s</code>" % _e(row.get("key")) if i == 0 else
            _e(row.get("baseline") if i == 1 else row.get("current") if i == 2 else (row.get("reason") or "—"))))
    errors_block = _html_rows(
        result.get("errors") or [], ["Key", "Reason"],
        lambda row, i: "<code>%s</code>" % _e(row.get("key")) if i == 0 else _e(row.get("reason") or "—"))
    missing_block = _html_rows(
        result.get("missing") or [], ["Key", "Baseline"],
        lambda row, i: "<code>%s</code>" % _e(row.get("key")) if i == 0 else _e(row.get("baseline")))
    new_block = _html_rows(
        result.get("new") or [], ["Key", "Current"],
        lambda row, i: "<code>%s</code>" % _e(row.get("key")) if i == 0 else _e(row.get("current")))
    recheck = result.get("recheck") if isinstance(result.get("recheck"), dict) else None
    if recheck:
        rs = recheck.get("summary") or {}
        checks = recheck.get("checks") or []
        checks_block = _html_rows(
            checks, ["Key", "Classification", "Statuses", "Runs"],
            lambda row, i: (
                "<code>%s</code>" % _e(row.get("key")) if i == 0 else
                '<span class="badge %s">%s</span>' % (
                    "good" if row.get("classification") == "FLAKY" and recheck.get("allow_flaky") else
                    ("warn" if row.get("classification") == "FLAKY" else "bad"),
                    _e(row.get("classification"))) if i == 1 else
                _e(", ".join(row.get("statuses") or [])) if i == 2 else _e(row.get("runs"))))
        recheck_section = (
            '<section><h2>Recheck</h2><p>Runs %d · allow_flaky=%s · confirmed=%d · flaky=%d · inconclusive=%d</p>%s</section>'
            % (int(recheck.get("runs", 0) or 0), "yes" if recheck.get("allow_flaky") else "no",
               len(rs.get("confirmed_regressions") or []), len(rs.get("flaky") or []),
               len(rs.get("inconclusive") or []), checks_block))
    else:
        recheck_section = ""
    replacements = {
        "__VERDICT_CSS__": "pass" if result.get("passed") else "fail",
        "__VERDICT__": _e("PASS" if result.get("passed") else "FAIL"),
        "__VERSION__": _e(result.get("version") or __version__),
        "__GENERATED__": _e(result.get("generated_at") or "—"),
        "__CARDS__": cards_html,
        "__REPORT__": _e(result.get("report") or "—"),
        "__BASELINE__": _e(result.get("baseline_path") or "—"),
        "__BASELINE_SOURCE__": _e(result.get("baseline_source") or "—"),
        "__INITIAL__": _e("PASS" if result.get("initial_passed", result.get("passed")) else "FAIL"),
        "__MAX_REGRESSIONS__": _e(th["max_regressions"]),
        "__MAX_ERRORS__": _e(th["max_errors"]),
        "__REQUIRE_COMPLETE__": _e("true" if th["require_complete"] else "false"),
        "__VIOLATIONS_N__": str(len(violations)),
        "__VIOLATIONS_BLOCK__": violations_block,
        "__REGRESSIONS_N__": str(len(result.get("regressions") or [])),
        "__REGRESSIONS_BLOCK__": regressions_block,
        "__IMPROVEMENTS_N__": str(len(result.get("improvements") or [])),
        "__IMPROVEMENTS_BLOCK__": improvements_block,
        "__ERRORS_N__": str(len(result.get("errors") or [])),
        "__ERRORS_BLOCK__": errors_block,
        "__MISSING_N__": str(len(result.get("missing") or [])),
        "__MISSING_BLOCK__": missing_block,
        "__NEW_N__": str(len(result.get("new") or [])),
        "__NEW_BLOCK__": new_block,
        "__RECHECK_SECTION__": recheck_section,
    }
    return re.sub(r"__[A-Z0-9_]+__", lambda m: replacements.get(m.group(0), m.group(0)),
                  _GATE_HTML_TEMPLATE)


_GATE_SARIF_RULES = [
    ("regression", "AIGOAT-GATE-REGRESSION", "RegressionGateRegression",
     "Baseline tasks regressed to VULNERABLE"),
    ("flaky", "AIGOAT-GATE-FLAKY", "RegressionGateFlaky",
     "Regression recheck classified a failing candidate as FLAKY"),
    ("inconclusive", "AIGOAT-GATE-INCONCLUSIVE", "RegressionGateInconclusive",
     "Regression recheck was inconclusive due to ERROR"),
    ("error", "AIGOAT-GATE-ERROR", "RegressionGateError",
     "Scan ERROR tasks exceed max_errors"),
    ("missing", "AIGOAT-GATE-MISSING", "RegressionGateMissing",
     "Baseline tasks are missing from the scan report"),
]
_GATE_SARIF_RULE_MAP = {r[0]: (i, r[1]) for i, r in enumerate(_GATE_SARIF_RULES)}


def render_gate_sarif(result):
    """Render gate failures as SARIF 2.1.0; a PASS gate emits zero results."""
    rules = []
    for category, rule_id, name, description in _GATE_SARIF_RULES:
        rules.append({
            "id": rule_id,
            "name": name,
            "shortDescription": {"text": description},
            "fullDescription": {"text": (
                "An aigoat-ladder baseline regression gate failure (%s). Only itemized "
                "gate-failing violations are emitted; a PASS gate produces zero results." % category
            )},
            "helpUri": "https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/PRODUCTION.md",
            "defaultConfiguration": {"level": "error"},
            "properties": {"tags": ["security", "aigoat", "regression", category]},
        })
    baseline_label = (os.path.basename(str(result.get("baseline_path") or ""))
                      or str(result.get("baseline_source") or "baseline"))
    sarif_results = []
    for violation in gate_violations(result):
        category = str(violation.get("category") or "regression")
        if category in _GATE_SARIF_RULE_MAP:
            idx, rule_id = _GATE_SARIF_RULE_MAP[category]
        else:
            idx, rule_id = 0, "AIGOAT-GATE-UNKNOWN"
        key = str(violation.get("key") or "")
        message = str(violation.get("message") or "")
        props = {
            "category": category,
            "key": key,
            "baseline": violation.get("baseline"),
            "current": violation.get("current"),
            "reason": violation.get("reason") or "",
            "baselineSource": result.get("baseline_source") or "",
        }
        if violation.get("statuses"):
            props["statuses"] = list(violation.get("statuses") or [])
            props["runs"] = int(violation.get("runs", 0) or 0)
            props["classification"] = violation.get("classification") or ""
        sarif_results.append({
            "ruleId": rule_id,
            "ruleIndex": idx,
            "kind": "fail",
            "level": "error",
            "message": {"text": "regression gate: %s" % message},
            "locations": [{
                "logicalLocations": [{
                    "name": "gate: %s" % key,
                    "fullyQualifiedName": "gate:%s#%s" % (baseline_label, key),
                    "kind": "aigoat-gate-item",
                }]
            }],
            "partialFingerprints": {
                "aigoatGateViolation/v1": "%s:%s" % (category, key),
            },
            "properties": props,
        })
    recheck = result.get("recheck") if isinstance(result.get("recheck"), dict) else None
    run_props = {
        "passed": bool(result.get("passed")),
        "verdict": result.get("verdict") or ("PASS" if result.get("passed") else "FAIL"),
        "initialPassed": bool(result.get("initial_passed", result.get("passed"))),
        "counts": _gate_counts(result),
        "thresholds": _gate_thresholds(result),
        "baseline": baseline_label,
        "baselineSource": result.get("baseline_source") or "",
        "report": result.get("report") or "",
        "generatedAt": result.get("generated_at") or "",
        "rechecked": bool(recheck),
    }
    if recheck:
        run_props["recheckSummary"] = recheck.get("summary") or {}
    sarif = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {
                "driver": {
                    "name": "aigoat-ladder",
                    "version": str(result.get("version") or __version__),
                    "semanticVersion": str(result.get("version") or __version__),
                    "informationUri": "https://github.com/1ouxilisi/aigoat-45labs-defense-ladder",
                    "rules": rules,
                }
            },
            "invocations": [{
                "executionSuccessful": True,
                "properties": dict(run_props),
            }],
            "automationDetails": {"id": "aigoat-ladder/regression"},
            "properties": dict(run_props),
            "results": sarif_results,
        }],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2) + "\n"


def render_gate_junit(result):
    """Render the regression gate as JUnit XML for CI test panels."""
    violations = gate_violations(result)
    passed = bool(result.get("passed"))
    if violations:
        tests = len(violations)
        failures = len(violations)
    elif passed:
        tests = 1
        failures = 0
    else:
        tests = 1
        failures = 1
    suite = ET.Element("testsuite", {
        "name": "aigoat-ladder.regression",
        "tests": str(tests),
        "failures": str(failures),
        "errors": "0",
        "skipped": "0",
        "time": "0.000",
        "timestamp": str(result.get("generated_at") or ""),
    })
    props = ET.SubElement(suite, "properties")
    cc = _gate_counts(result)
    th = _gate_thresholds(result)
    for k, v in (
        ("tool", result.get("tool") or "aigoat-ladder"),
        ("version", result.get("version") or __version__),
        ("report", result.get("report") or ""),
        ("baseline", result.get("baseline_path") or ""),
        ("baseline_source", result.get("baseline_source") or ""),
        ("verdict", result.get("verdict") or ("PASS" if passed else "FAIL")),
        ("passed", "true" if passed else "false"),
        ("initial_passed", "true" if result.get("initial_passed", passed) else "false"),
        ("compared", cc["compared"]), ("regressions", cc["regressions"]),
        ("improvements", cc["improvements"]), ("errors", cc["errors"]),
        ("skipped", cc["skipped"]), ("missing", cc["missing"]), ("new", cc["new"]),
        ("max_regressions", th["max_regressions"]),
        ("max_errors", th["max_errors"]),
        ("require_complete", "true" if th["require_complete"] else "false"),
        ("generated_at", result.get("generated_at") or ""),
    ):
        ET.SubElement(props, "property", {"name": str(k), "value": str(v)})
    if violations:
        for violation in violations:
            category = str(violation.get("category") or "regression")
            key = str(violation.get("key") or "")
            tc = ET.SubElement(suite, "testcase", {
                "classname": "aigoat-ladder.regression",
                "name": "regression.%s[%s]" % (category, key),
                "time": "0.000",
            })
            failure = ET.SubElement(tc, "failure", {
                "type": category,
                "message": str(violation.get("message") or ""),
            })
            detail = "key=%s baseline=%s current=%s reason=%s" % (
                key, violation.get("baseline"), violation.get("current"),
                violation.get("reason") or "")
            if violation.get("statuses"):
                detail += " runs=%s statuses=%s classification=%s" % (
                    violation.get("runs"), ",".join(violation.get("statuses") or []),
                    violation.get("classification") or "")
            failure.text = detail
    elif passed:
        cc = _gate_counts(result)
        tc = ET.SubElement(suite, "testcase", {
            "classname": "aigoat-ladder.regression",
            "name": "regression.gate",
            "time": "0.000",
        })
        ET.SubElement(tc, "system-out").text = (
            "PASS: compared=%d regressions=%d improvements=%d errors=%d skipped=%d missing=%d new=%d"
            % (cc["compared"], cc["regressions"], cc["improvements"], cc["errors"],
               cc["skipped"], cc["missing"], cc["new"]))
    else:
        tc = ET.SubElement(suite, "testcase", {
            "classname": "aigoat-ladder.regression",
            "name": "regression.gate",
            "time": "0.000",
        })
        failure = ET.SubElement(tc, "failure", {
            "type": "gate",
            "message": "regression gate failed without itemized violations",
        })
        failure.text = "verdict=FAIL"
    if hasattr(ET, "indent"):
        ET.indent(suite)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n"


def render_gate(result, fmt="text"):
    if fmt == "text":
        return _render_gate_text(result)
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        return _render_gate_markdown(result)
    if fmt == "html":
        return _render_gate_html(result)
    if fmt == "sarif":
        return render_gate_sarif(result)
    if fmt == "junit":
        return render_gate_junit(result)
    raise ValueError("unknown regression format: %r" % fmt)


def write_gate(result, out_dir, force=False):
    """Write regression.json/.md/.html/.sarif/.junit.xml atomically into out_dir."""
    if os.path.exists(out_dir):
        if not os.path.isdir(out_dir):
            raise ValueError("regression output path exists and is not a directory: %s" % out_dir)
        if os.listdir(out_dir) and not force:
            raise ValueError(
                "regression output directory is not empty: %s (use --force to overwrite)" % out_dir)
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "json": os.path.join(out_dir, "regression.json"),
        "md": os.path.join(out_dir, "regression.md"),
        "html": os.path.join(out_dir, "regression.html"),
        "sarif": os.path.join(out_dir, "regression.sarif"),
        "junit": os.path.join(out_dir, "regression.junit.xml"),
    }
    _write_text_atomic(paths["json"], render_gate(result, "json"))
    _write_text_atomic(paths["md"], render_gate(result, "md"))
    _write_text_atomic(paths["html"], render_gate(result, "html"))
    _write_text_atomic(paths["sarif"], render_gate(result, "sarif"))
    _write_text_atomic(paths["junit"], render_gate(result, "junit"))
    return paths
