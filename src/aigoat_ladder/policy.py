"""Declarative acceptance policy gate for ``aigoat-ladder`` scan reports.

``regression`` compares against a baseline; ``policy`` evaluates a single live
scan report against an explicit, reviewable JSON acceptance policy: accepted
findings (allow_vulnerable globs), caps by total / level / surface, ERROR /
SKIPPED / missing / unknown task limits, and required task patterns.
"""

from __future__ import annotations

import datetime
import fnmatch
import hashlib
import html
import json
import os
import re
import time
import xml.etree.ElementTree as ET

from . import __version__
from .catalog import CASES
from .diff import _write_text_atomic
from .models import (ALL_STATUSES, BLOCKED, DONE_STATUSES, ERROR, EXIT_GATE_FAILED, EXIT_OK,
                     LEVEL_INDEPENDENT, SKIPPED, SURFACES, VULNERABLE)

POLICY_SCHEMA_VERSION = 1

_ALLOWED_WAIVER_FIELDS = {"pattern", "reason", "owner", "expires"}

_ALLOWED_FIELDS = {
    "version", "name", "description", "allow_vulnerable", "max_unallowed_vulnerable",
    "max_vulnerable", "max_vulnerable_l1", "max_vulnerable_l2",
    "max_vulnerable_by_surface", "max_errors", "max_skipped", "max_missing",
    "max_unknown", "required_surfaces", "required_tasks",
}

STATUS_LABELS = {
    VULNERABLE: "VULN", BLOCKED: "BLOCK", LEVEL_INDEPENDENT: "IND", ERROR: "ERR", SKIPPED: "SKIP",
}
_STATUS_CSS = {
    VULNERABLE: "bad", BLOCKED: "good", LEVEL_INDEPENDENT: "neutral", ERROR: "err", SKIPPED: "muted",
}


def _now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _e(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def _md(value):
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def _int_option(raw, field, default=None, allow_none=True):
    if raw is None:
        if allow_none:
            return None
        raise ValueError("policy field %r must be a non-negative integer" % field)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError("policy field %r must be a non-negative integer" % field)
    if raw < 0:
        raise ValueError("policy field %r must be >= 0" % field)
    return raw


def _string_list(raw, field):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("policy field %r must be a list of strings" % field)
    out = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("policy field %r must contain non-empty strings" % field)
        value = item.strip()
        if value in out:
            raise ValueError("policy field %r contains duplicate entry %r" % (field, value))
        out.append(value)
    return out


def _date_string(raw, field):
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("policy field %r must be a YYYY-MM-DD date string" % field)
    value = raw.strip()
    if not value:
        return ""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("policy field %r must be a YYYY-MM-DD date, got %r" % (field, value))
    try:
        datetime.datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ValueError("policy field %r is not a valid calendar date: %r" % (field, value))
    return value


def _waiver_list(raw):
    """Normalize allow_vulnerable entries (legacy strings or audit objects)."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("policy field 'allow_vulnerable' must be a list of strings or waiver objects")
    out = []
    seen = set()
    for idx, item in enumerate(raw):
        if isinstance(item, str):
            pattern = item.strip()
            if not pattern:
                raise ValueError("policy field 'allow_vulnerable' must contain non-empty strings or waiver objects")
            entry = {"pattern": pattern, "reason": "", "owner": "", "expires": ""}
        elif isinstance(item, dict):
            unknown = sorted(set(item.keys()) - _ALLOWED_WAIVER_FIELDS)
            if unknown:
                raise ValueError(
                    "unknown allow_vulnerable field(s) in entry %d: %s" % (idx, ", ".join(unknown)))
            pattern = item.get("pattern")
            if not isinstance(pattern, str) or not pattern.strip():
                raise ValueError(
                    "policy field 'allow_vulnerable[%d].pattern' must be a non-empty string" % idx)
            pattern = pattern.strip()
            reason = item.get("reason", "")
            owner = item.get("owner", "")
            if not isinstance(reason, str):
                raise ValueError("policy field 'allow_vulnerable[%d].reason' must be a string" % idx)
            if not isinstance(owner, str):
                raise ValueError("policy field 'allow_vulnerable[%d].owner' must be a string" % idx)
            expires = _date_string(item.get("expires", ""), "allow_vulnerable[%d].expires" % idx)
            entry = {
                "pattern": pattern, "reason": reason.strip(), "owner": owner.strip(),
                "expires": expires,
            }
        else:
            raise ValueError("policy field 'allow_vulnerable' must be a list of strings or waiver objects")
        if entry["pattern"] in seen:
            raise ValueError("policy field 'allow_vulnerable' contains duplicate entry %r" % entry["pattern"])
        seen.add(entry["pattern"])
        out.append(entry)
    return out


def _waiver_expired(waiver, today):
    if not waiver.get("expires"):
        return False
    expires = tuple(int(part) for part in waiver["expires"].split("-"))
    return expires < today


def _waiver_label(waiver):
    bits = [waiver["pattern"]]
    meta = []
    if waiver.get("owner"):
        meta.append("owner=%s" % waiver["owner"])
    if waiver.get("reason"):
        meta.append("reason=%s" % waiver["reason"])
    if waiver.get("expires"):
        meta.append("expires=%s" % waiver["expires"])
    if meta:
        bits.append("(%s)" % "; ".join(meta))
    return " ".join(bits)


def validate_policy(raw):
    """Validate a raw policy dict and return a normalized copy."""
    if not isinstance(raw, dict):
        raise ValueError("policy must be a JSON object")
    unknown = sorted(set(raw.keys()) - _ALLOWED_FIELDS)
    if unknown:
        raise ValueError("unknown policy field(s): %s" % ", ".join(unknown))
    version = raw.get("version", POLICY_SCHEMA_VERSION)
    if isinstance(version, bool) or version != POLICY_SCHEMA_VERSION:
        raise ValueError("unsupported policy version %r (expected %d)" % (version, POLICY_SCHEMA_VERSION))
    name = raw.get("name", "policy")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("policy field 'name' must be a non-empty string")
    description = raw.get("description", "")
    if not isinstance(description, str):
        raise ValueError("policy field 'description' must be a string")
    allow_vulnerable = _waiver_list(raw.get("allow_vulnerable"))
    required_surfaces = _string_list(raw.get("required_surfaces"), "required_surfaces")
    if not required_surfaces and "required_surfaces" not in raw:
        required_surfaces = list(SURFACES)
    if not required_surfaces:
        raise ValueError("policy field 'required_surfaces' must not be empty")
    bad_surfaces = [s for s in required_surfaces if s not in SURFACES]
    if bad_surfaces:
        raise ValueError("policy field 'required_surfaces' has unknown surface(s): %s" % ", ".join(bad_surfaces))
    required_tasks = _string_list(raw.get("required_tasks"), "required_tasks")
    by_surface_raw = raw.get("max_vulnerable_by_surface")
    if by_surface_raw is None:
        by_surface_raw = {}
    if not isinstance(by_surface_raw, dict):
        raise ValueError("policy field 'max_vulnerable_by_surface' must be an object")
    by_surface = {}
    for surface, limit in sorted(by_surface_raw.items()):
        if surface not in SURFACES:
            raise ValueError("policy field 'max_vulnerable_by_surface' has unknown surface %r" % surface)
        by_surface[surface] = _int_option(limit, "max_vulnerable_by_surface.%s" % surface, allow_none=False)
    return {
        "version": POLICY_SCHEMA_VERSION,
        "name": name.strip(),
        "description": description,
        "allow_vulnerable": allow_vulnerable,
        "max_unallowed_vulnerable": _int_option(
            raw.get("max_unallowed_vulnerable", 0), "max_unallowed_vulnerable", allow_none=False),
        "max_vulnerable": _int_option(raw.get("max_vulnerable"), "max_vulnerable"),
        "max_vulnerable_l1": _int_option(raw.get("max_vulnerable_l1"), "max_vulnerable_l1"),
        "max_vulnerable_l2": _int_option(raw.get("max_vulnerable_l2"), "max_vulnerable_l2"),
        "max_vulnerable_by_surface": by_surface,
        "max_errors": _int_option(raw.get("max_errors", 0), "max_errors", allow_none=False),
        "max_skipped": _int_option(raw.get("max_skipped", 0), "max_skipped", allow_none=False),
        "max_missing": _int_option(raw.get("max_missing", 0), "max_missing", allow_none=False),
        "max_unknown": _int_option(raw.get("max_unknown", 0), "max_unknown", allow_none=False),
        "required_surfaces": required_surfaces,
        "required_tasks": required_tasks,
    }


def load_policy(path):
    """Load a JSON policy file, returning normalized policy plus source metadata."""
    path = os.fspath(path)
    if not os.path.isfile(path):
        raise ValueError("policy file not found: %s" % path)
    try:
        with open(path, "rb") as f:
            raw_bytes = f.read()
    except OSError as exc:
        raise ValueError("cannot read policy file %s: %s" % (path, exc))
    try:
        raw = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("invalid JSON in policy file %s: %s" % (path, exc))
    return {
        "path": os.path.realpath(path),
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "policy": validate_policy(raw),
    }


def _resolve_scan_path(path):
    path = os.fspath(path)
    if os.path.isdir(path):
        candidate = os.path.join(path, "scan.json")
        if os.path.isfile(candidate):
            return candidate
        raise ValueError("report directory has no scan.json: %s" % path)
    if not os.path.exists(path):
        raise ValueError("report not found: %s" % path)
    return path


def _load_scan_report(path):
    resolved = _resolve_scan_path(path)
    try:
        with open(resolved, "r", encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, ValueError) as exc:
        raise ValueError("cannot read scan report %s: %s" % (resolved, exc))
    if not isinstance(report, dict) or not isinstance(report.get("results"), list):
        raise ValueError("scan report must contain a 'results' array: %s" % resolved)
    if report.get("dry_run"):
        raise ValueError("policy cannot evaluate a dry-run report: %s" % resolved)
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
    return {"path": os.path.realpath(resolved), "report": report}


def catalog_keys(surfaces=None):
    wanted = set(surfaces) if surfaces else None
    keys = []
    for case in CASES:
        if wanted is not None and case.surface not in wanted:
            continue
        for level in case.levels:
            keys.append("%s|%s|L%d" % (case.surface, case.lab_id, int(level)))
    return keys


CATALOG_KEYS = frozenset(catalog_keys())


def _row_meta(row):
    key = str(row.get("key"))
    parts = key.split("|")
    surface = row.get("surface") or (parts[0] if len(parts) == 3 else "")
    lab_id = row.get("lab_id") or (parts[1] if len(parts) == 3 else "")
    level = row.get("level")
    if level is None and len(parts) == 3 and parts[2].startswith("L"):
        try:
            level = int(parts[2][1:])
        except ValueError:
            level = None
    level_token = "L%d" % int(level) if isinstance(level, (int, float)) and not isinstance(level, bool) else (
        parts[2] if len(parts) == 3 else "")
    return {
        "key": key,
        "name": str(row.get("name") or key),
        "surface": str(surface),
        "lab_id": str(lab_id),
        "level": level_token,
        "status": row.get("status"),
        "reason": str(row.get("reason") or ""),
    }


def _waiver_detail(item):
    parts = []
    if item.get("waiver_owner"):
        parts.append("owner %s" % item["waiver_owner"])
    if item.get("waiver_expires"):
        parts.append("expires %s" % item["waiver_expires"])
    if item.get("waiver_reason"):
        parts.append("reason %s" % item["waiver_reason"])
    return "; ".join(parts)


def _violation(rule, actual, limit, message, scope="", tasks=None):
    return {
        "rule": rule,
        "scope": scope,
        "actual": actual,
        "limit": limit,
        "message": message,
        "tasks": list(tasks or []),
    }


def _target_url(report):
    target = report.get("target")
    if isinstance(target, dict):
        return str(target.get("base_url") or "")
    return str(target or "")


def evaluate_policy(report_path, policy_path):
    """Evaluate a live scan report against a JSON policy file."""
    loaded_policy = load_policy(policy_path)
    policy = loaded_policy["policy"]
    loaded_report = _load_scan_report(report_path)
    report = loaded_report["report"]
    rows = [_row_meta(row) for row in report["results"]]
    by_key = {row["key"]: row for row in rows}

    expected_keys = catalog_keys(policy["required_surfaces"])
    expected_set = set(expected_keys)
    present_set = set(by_key)
    missing = sorted(expected_set - present_set)
    unknown = sorted(present_set - CATALOG_KEYS)

    counts = {status: 0 for status in ALL_STATUSES}
    for row in rows:
        counts[row["status"]] += 1

    today = time.gmtime()[:3]
    waivers = policy["allow_vulnerable"]
    expired_waivers = [
        dict(w) for w in waivers if _waiver_expired(w, today)
    ]
    expired_patterns = {w["pattern"] for w in expired_waivers}
    vulnerable_tasks = []
    for row in rows:
        if row["status"] != VULNERABLE:
            continue
        matched = None
        expired_match = None
        for waiver in waivers:
            if not fnmatch.fnmatchcase(row["key"], waiver["pattern"]):
                continue
            if waiver["pattern"] in expired_patterns:
                if expired_match is None:
                    expired_match = waiver
                continue
            matched = waiver
            break
        item = dict(row)
        item["accepted"] = matched is not None
        item["matched_pattern"] = matched["pattern"] if matched else None
        item["waiver_reason"] = matched["reason"] if matched else ""
        item["waiver_owner"] = matched["owner"] if matched else ""
        item["waiver_expires"] = matched["expires"] if matched else ""
        item["expired_pattern"] = expired_match["pattern"] if expired_match else None
        item["expired_expires"] = expired_match["expires"] if expired_match else None
        vulnerable_tasks.append(item)
    accepted = [t for t in vulnerable_tasks if t["accepted"]]
    unallowed = [t for t in vulnerable_tasks if not t["accepted"]]

    by_level = {}
    for level in ("L1", "L2"):
        items = [t for t in vulnerable_tasks if t["level"] == level]
        by_level[level] = {
            "vulnerable": len(items),
            "accepted": sum(1 for t in items if t["accepted"]),
            "unallowed": sum(1 for t in items if not t["accepted"]),
        }

    by_surface = {}
    for surface in SURFACES:
        surface_rows = [r for r in rows if r["surface"] == surface]
        surface_vulns = [t for t in vulnerable_tasks if t["surface"] == surface]
        expected_here = [k for k in expected_keys if k.split("|", 1)[0] == surface]
        surface_counts = {status: 0 for status in ALL_STATUSES}
        for row in surface_rows:
            if row["status"] in surface_counts:
                surface_counts[row["status"]] += 1
        by_surface[surface] = {
            "expected": len(expected_here),
            "tasks": len(surface_rows),
            "missing": sum(1 for k in expected_here if k not in present_set),
            "vulnerable": len(surface_vulns),
            "accepted": sum(1 for t in surface_vulns if t["accepted"]),
            "unallowed": sum(1 for t in surface_vulns if not t["accepted"]),
            "blocked": surface_counts[BLOCKED],
            "level_independent": surface_counts[LEVEL_INDEPENDENT],
            "errors": surface_counts[ERROR],
            "skipped": surface_counts[SKIPPED],
        }

    violations = []
    limit = policy["max_unallowed_vulnerable"]
    if len(unallowed) > limit:
        violations.append(_violation(
            "max_unallowed_vulnerable", len(unallowed), limit,
            "unaccepted VULNERABLE findings %d exceed allowed %d" % (len(unallowed), limit),
            tasks=[t["key"] for t in unallowed]))
    if expired_waivers:
        shown_expired = expired_waivers[:3]
        detail = ", ".join("%s (expires %s)" % (w["pattern"], w["expires"]) for w in shown_expired)
        if len(expired_waivers) > len(shown_expired):
            detail += " (+%d more)" % (len(expired_waivers) - len(shown_expired))
        violations.append(_violation(
            "expired_waiver", len(expired_waivers), 0,
            "expired policy waivers: %s" % detail,
            tasks=[w["pattern"] for w in expired_waivers]))
    if policy["max_vulnerable"] is not None and len(vulnerable_tasks) > policy["max_vulnerable"]:
        violations.append(_violation(
            "max_vulnerable", len(vulnerable_tasks), policy["max_vulnerable"],
            "total VULNERABLE %d exceeds allowed %d" % (len(vulnerable_tasks), policy["max_vulnerable"]),
            tasks=[t["key"] for t in vulnerable_tasks]))
    for level, key in (("L1", "max_vulnerable_l1"), ("L2", "max_vulnerable_l2")):
        if policy[key] is not None and by_level[level]["vulnerable"] > policy[key]:
            violations.append(_violation(
                key, by_level[level]["vulnerable"], policy[key],
                "%s VULNERABLE %d exceeds allowed %d" % (
                    level, by_level[level]["vulnerable"], policy[key]),
                scope=level,
                tasks=[t["key"] for t in vulnerable_tasks if t["level"] == level]))
    for surface, surface_limit in sorted(policy["max_vulnerable_by_surface"].items()):
        actual = by_surface[surface]["vulnerable"]
        if actual > surface_limit:
            violations.append(_violation(
                "max_vulnerable_by_surface", actual, surface_limit,
                "%s VULNERABLE %d exceeds allowed %d" % (surface, actual, surface_limit),
                scope=surface,
                tasks=[t["key"] for t in vulnerable_tasks if t["surface"] == surface]))
    if counts[ERROR] > policy["max_errors"]:
        violations.append(_violation(
            "max_errors", counts[ERROR], policy["max_errors"],
            "ERROR tasks %d exceed allowed %d" % (counts[ERROR], policy["max_errors"]),
            tasks=[r["key"] for r in rows if r["status"] == ERROR]))
    if counts[SKIPPED] > policy["max_skipped"]:
        violations.append(_violation(
            "max_skipped", counts[SKIPPED], policy["max_skipped"],
            "SKIPPED tasks %d exceed allowed %d" % (counts[SKIPPED], policy["max_skipped"]),
            tasks=[r["key"] for r in rows if r["status"] == SKIPPED]))
    if len(missing) > policy["max_missing"]:
        violations.append(_violation(
            "max_missing", len(missing), policy["max_missing"],
            "missing expected tasks %d exceed allowed %d" % (len(missing), policy["max_missing"]),
            tasks=missing))
    if len(unknown) > policy["max_unknown"]:
        violations.append(_violation(
            "max_unknown", len(unknown), policy["max_unknown"],
            "unknown task keys %d exceed allowed %d" % (len(unknown), policy["max_unknown"]),
            tasks=unknown))

    completed_keys = {r["key"] for r in rows if r["status"] in DONE_STATUSES}
    required_results = []
    unmatched_required = []
    for pattern in policy["required_tasks"]:
        matched = sorted(k for k in present_set if fnmatch.fnmatchcase(k, pattern))
        completed = sorted(k for k in completed_keys if fnmatch.fnmatchcase(k, pattern))
        required_results.append({
            "pattern": pattern, "present": len(matched), "completed": len(completed),
        })
        if not completed:
            unmatched_required.append(pattern)
    if unmatched_required:
        violations.append(_violation(
            "required_tasks", len(unmatched_required), 0,
            "required task patterns not completed: %s" % ", ".join(unmatched_required),
            tasks=unmatched_required))

    passed = not violations
    summary = {
        "tasks": len(rows),
        "expected_tasks": len(expected_keys),
        "missing": len(missing),
        "unknown": len(unknown),
        "vulnerable": len(vulnerable_tasks),
        "accepted_vulnerable": len(accepted),
        "unallowed_vulnerable": len(unallowed),
        "waivers": len(waivers),
        "expired_waivers": len(expired_waivers),
        "blocked": counts[BLOCKED],
        "level_independent": counts[LEVEL_INDEPENDENT],
        "errors": counts[ERROR],
        "skipped": counts[SKIPPED],
        "violations": len(violations),
    }
    return {
        "schema_version": POLICY_SCHEMA_VERSION,
        "tool": "aigoat-ladder",
        "version": __version__,
        "generated_at": _now_utc(),
        "name": policy["name"],
        "description": policy["description"],
        "passed": passed,
        "verdict": "PASS" if passed else "FAIL",
        "policy_path": loaded_policy["path"],
        "policy_sha256": loaded_policy["sha256"],
        "policy": policy,
        "report": {
            "path": loaded_report["path"],
            "tool": report.get("tool") or "",
            "version": report.get("version") or "",
            "target_base_url": _target_url(report),
            "started_at": report.get("started_at") or "",
            "finished_at": report.get("finished_at") or "",
            "duration_ms": int(report.get("duration_ms") or 0),
            "request_count": int(report.get("request_count") or 0),
        },
        "summary": summary,
        "counts": counts,
        "by_level": by_level,
        "by_surface": by_surface,
        "violations": violations,
        "expired_waivers": expired_waivers,
        "accepted": [{k: t[k] for k in (
            "key", "name", "surface", "level", "matched_pattern", "reason",
            "waiver_reason", "waiver_owner", "waiver_expires")}
            for t in accepted],
        "vulnerable_tasks": [{k: t[k] for k in (
            "key", "name", "surface", "level", "accepted", "matched_pattern", "reason",
            "waiver_reason", "waiver_owner", "waiver_expires",
            "expired_pattern", "expired_expires")}
            for t in vulnerable_tasks],
        "missing_tasks": missing,
        "unknown_tasks": unknown,
        "required_tasks": required_results,
    }


def policy_exit_code(result):
    return EXIT_OK if result.get("passed") else EXIT_GATE_FAILED


def _render_text(result):
    s = result["summary"]
    lines = [
        "policy: %s -> %s" % (result["name"], result["verdict"]),
        "summary: %dv/%db/%dli/%de/%ds · accepted=%d unallowed=%d · missing=%d unknown=%d · violations=%d" % (
            s["vulnerable"], s["blocked"], s["level_independent"], s["errors"], s["skipped"],
            s["accepted_vulnerable"], s["unallowed_vulnerable"], s["missing"], s["unknown"],
            s["violations"]),
    ]
    if result["violations"]:
        lines.append("violations:")
        for v in result["violations"]:
            scope = " [%s]" % v["scope"] if v["scope"] else ""
            lines.append("  - %s%s: actual=%s limit=%s — %s" % (
                v["rule"], scope, v["actual"], v["limit"], v["message"]))
    else:
        lines.append("violations: none")
    if result["accepted"]:
        lines.append("accepted findings:")
        for t in result["accepted"]:
            detail = _waiver_detail(t)
            lines.append("  [ACCEPTED] %s — %s (pattern %s%s)" % (
                t["key"], t["name"], t["matched_pattern"],
                "; %s" % detail if detail else ""))
    if result["vulnerable_tasks"]:
        unallowed = [t for t in result["vulnerable_tasks"] if not t["accepted"]]
        if unallowed:
            lines.append("unaccepted findings:")
            for t in unallowed:
                suffix = ""
                if t.get("expired_pattern"):
                    suffix = " (expired waiver %s expires %s)" % (
                        t["expired_pattern"], t.get("expired_expires") or "—")
                lines.append("  [UNACCEPTED] %s — %s%s" % (t["key"], t["name"], suffix))
    return "\n".join(lines) + "\n"


def _render_markdown(result):
    s = result["summary"]
    lines = [
        "# Policy gate: %s" % _md(result["name"]),
        "",
        "**Verdict: %s**" % result["verdict"],
        "",
        "- Policy: `%s` (SHA256 `%s`)" % (_md(result["policy_path"]), result["policy_sha256"]),
        "- Report: `%s`" % _md(result["report"]["path"]),
        "- Target: `%s`" % _md(result["report"]["target_base_url"] or "—"),
        "- Generated: %s" % result["generated_at"],
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---|",
        "| Tasks in report | %d / %d expected |" % (s["tasks"], s["expected_tasks"]),
        "| VULNERABLE | %d |" % s["vulnerable"],
        "| Accepted VULNERABLE | %d |" % s["accepted_vulnerable"],
        "| Unaccepted VULNERABLE | %d |" % s["unallowed_vulnerable"],
        "| BLOCKED / LEVEL_INDEPENDENT | %d / %d |" % (s["blocked"], s["level_independent"]),
        "| ERROR / SKIPPED | %d / %d |" % (s["errors"], s["skipped"]),
        "| Missing / unknown | %d / %d |" % (s["missing"], s["unknown"]),
        "| Waivers / expired | %d / %d |" % (s.get("waivers", 0), s.get("expired_waivers", 0)),
        "| Violations | %d |" % s["violations"],
        "",
        "## Violations (%d)" % len(result["violations"]),
        "",
    ]
    if result["violations"]:
        lines += ["| Rule | Scope | Actual | Limit | Message |", "|---|---|---|---|---|"]
        for v in result["violations"]:
            lines.append("| `%s` | %s | %s | %s | %s |" % (
                v["rule"], _md(v["scope"] or "—"), v["actual"], v["limit"], _md(v["message"])))
    else:
        lines.append("None.")
    lines += ["", "## Vulnerable findings (%d)" % len(result["vulnerable_tasks"]), ""]
    if result["vulnerable_tasks"]:
        lines += ["| Key | Name | Level | Policy | Matched pattern | Waiver | Reason |",
                  "|---|---|---|---|---|---|---|"]
        for t in result["vulnerable_tasks"]:
            if t["accepted"]:
                waiver = _md(_waiver_detail(t) or "—")
            elif t.get("expired_pattern"):
                waiver = "**expired** `%s` (expires %s)" % (
                    _md(t["expired_pattern"]), _md(t.get("expired_expires") or "—"))
            else:
                waiver = "—"
            lines.append("| `%s` | %s | %s | %s | %s | %s | %s |" % (
                t["key"], _md(t["name"]), t["level"],
                "accepted" if t["accepted"] else "**unaccepted**",
                ("`%s`" % t["matched_pattern"]) if t["matched_pattern"] else "—",
                waiver, _md(t["reason"])))
    else:
        lines.append("None.")
    lines += ["", "## By surface", "",
              "| Surface | Tasks / Expected | Missing | V | Accepted | Unaccepted | E | S |",
              "|---|---|---|---|---|---|---|---|"]
    for surface in SURFACES:
        row = result["by_surface"][surface]
        lines.append("| `%s` | %d / %d | %d | %d | %d | %d | %d | %d |" % (
            surface, row["tasks"], row["expected"], row["missing"], row["vulnerable"],
            row["accepted"], row["unallowed"], row["errors"], row["skipped"]))
    lines.append("")
    return "\n".join(lines)


_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Policy Gate Report</title>
<style>
:root{--bg:#f5f7fa;--card:#fff;--ink:#17212b;--muted:#64707d;--line:#dbe2ea;--bad:#b42318;--good:#16794a;--warn:#a15c00;--err:#7a271a;--blue:#0b63c5}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#0f1c2e;color:#fff;padding:26px 32px}header h1{margin:0 6px 6px 0;font-size:24px;display:inline-block}header .sub{color:#b9c7d8;font-size:13px}
.verdict{display:inline-block;border-radius:999px;padding:4px 12px;font-size:12px;font-weight:800;vertical-align:middle}
.verdict.pass{background:#dcfae6;color:#0f6b3f}.verdict.fail{background:#fee4e2;color:#a61b14}
main{max-width:1400px;margin:0 auto;padding:22px 24px 48px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}.card .n{font-size:26px;font-weight:700}.card .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.card.bad .n{color:var(--bad)}.card.good .n{color:var(--good)}.card.err .n{color:var(--err)}.card.warn .n{color:var(--warn)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:18px;overflow-x:auto}h2{margin:0 0 12px;font-size:16px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:8px 9px;text-align:left;vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em}
.badge{display:inline-block;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:700;white-space:nowrap}.badge.bad{background:#fee4e2;color:var(--bad)}.badge.good{background:#dcfae6;color:var(--good)}.badge.warn{background:#fff0d6;color:var(--warn)}.badge.err{background:#fde8e4;color:var(--err)}.badge.muted{background:#eef1f4;color:var(--muted)}.badge.neutral{background:#e8eef6;color:#39516f}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px}select,input{padding:7px 9px;border:1px solid var(--line);border-radius:7px;font:inherit;background:#fff}input{min-width:240px}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px}.reason{max-width:420px;color:#3d4a57;font-size:12.5px;overflow-wrap:anywhere}.muted{color:var(--muted)}.hidden{display:none}.tasks{font-size:12px;overflow-wrap:anywhere;min-width:260px}
dl.meta{display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:0}dl.meta dt{color:var(--muted)}
</style></head><body>
<header><h1>Policy Gate Report</h1><span class="verdict __VERDICT_CSS__">__VERDICT__</span><div class="sub">aigoat-ladder v__VERSION__ · __NAME__ · generated __GENERATED__</div></header>
<main>
<div class="cards">__CARDS__</div>
<section><h2>Policy &amp; report</h2>
<dl class="meta">
<dt>Policy</dt><dd><b>__NAME__</b> · <code>__POLICY_PATH__</code></dd>
<dt>Policy SHA256</dt><dd><code>__POLICY_SHA__</code></dd>
<dt>Description</dt><dd>__DESCRIPTION__</dd>
<dt>Report</dt><dd><code>__REPORT_PATH__</code></dd>
<dt>Target</dt><dd><code>__TARGET__</code> · started __STARTED__</dd>
<dt>Generated</dt><dd>__GENERATED__</dd>
</dl></section>
<section><h2>Violations (__VIOLATIONS_N__)</h2>
__VIOLATIONS_BLOCK__
</section>
<section><h2>Configured rules</h2>
<table><thead><tr><th>Rule</th><th>Value</th></tr></thead><tbody>__RULE_ROWS__</tbody></table></section>
<section><h2>By surface</h2>
<table><thead><tr><th>Surface</th><th>Tasks / Expected</th><th>Missing</th><th>V</th><th>Accepted</th><th>Unaccepted</th><th>E</th><th>S</th></tr></thead><tbody>__SURFACE_ROWS__</tbody></table></section>
<section><h2>Vulnerable findings (__FINDINGS_N__)</h2>
<div class="toolbar"><select id="f-view"><option value="">All findings</option><option value="unaccepted">Unaccepted</option><option value="accepted">Accepted</option><option value="violation">Violations only</option></select><select id="f-surface"><option value="">All surfaces</option>__SURFACE_OPTIONS__</select><input id="f-search" placeholder="Search key, name, reason"></div>
<table id="findings"><thead><tr><th>Key</th><th>Name</th><th>Surface</th><th>Level</th><th>Policy</th><th>Matched pattern</th><th>Waiver</th><th>Reason</th></tr></thead><tbody>__FINDING_ROWS__</tbody></table>
<p class="muted">VULNERABLE findings not matched by an active <code>allow_vulnerable</code> entry are unaccepted and counted toward <code>max_unallowed_vulnerable</code>. Waivers past their <code>expires</code> date (UTC) no longer accept findings and produce an <code>expired_waiver</code> violation. ERROR / SKIPPED / missing / unknown tasks are never treated as defended.</p></section>
</main>
<script>
const rows=[...document.querySelectorAll('#findings tbody tr')];
function apply(){const v=document.getElementById('f-view').value,s=document.getElementById('f-surface').value,q=document.getElementById('f-search').value.toLowerCase();
for(const r of rows){const tags=r.dataset.tags.split(' ');const ok=(!v||tags.includes(v))&&(!s||r.dataset.surface===s)&&(!q||r.textContent.toLowerCase().includes(q));r.classList.toggle('hidden',!ok);}}
for(const id of ['f-view','f-surface','f-search'])document.getElementById(id).addEventListener('input',apply);
</script></body></html>
"""


def _render_html(result):
    s = result["summary"]
    cards = [
        ("bad" if not result["passed"] else "good", result["verdict"], "Verdict"),
        ("bad" if s["unallowed_vulnerable"] else "", str(s["unallowed_vulnerable"]), "Unaccepted VULNERABLE"),
        ("warn", str(s["accepted_vulnerable"]), "Accepted VULNERABLE"),
        ("err" if s["errors"] else "", str(s["errors"]), "ERROR"),
        ("warn", str(s["skipped"]), "SKIPPED"),
        ("err" if s["missing"] else "", str(s["missing"]), "Missing expected"),
        ("err" if s.get("expired_waivers") else "", str(s.get("expired_waivers", 0)), "Expired waivers"),
    ]
    cards_html = "".join(
        '<div class="card %s"><div class="n">%s</div><div class="l">%s</div></div>' % (
            cls, _e(n), _e(lbl)) for cls, n, lbl in cards)

    if result["violations"]:
        vrows = []
        for v in result["violations"]:
            tasks = v.get("tasks") or []
            shown = "<br>".join("<code>%s</code>" % _e(t) for t in tasks[:12])
            if len(tasks) > 12:
                shown += '<div class="muted">+%d more</div>' % (len(tasks) - 12)
            vrows.append(
                '<tr><td><code>%s</code></td><td>%s</td><td><b>%s</b></td><td>%s</td>'
                '<td>%s</td><td class="tasks">%s</td></tr>' % (
                    _e(v["rule"]), _e(v["scope"] or "—"), _e(v["actual"]), _e(v["limit"]),
                    _e(v["message"]), shown or "—"))
        violations_block = (
            '<table><thead><tr><th>Rule</th><th>Scope</th><th>Actual</th><th>Limit</th>'
            '<th>Message</th><th>Tasks / patterns</th></tr></thead><tbody>%s</tbody></table>'
            % "".join(vrows))
    else:
        violations_block = '<p><span class="badge good">PASS</span> No policy violations.</p>'

    p = result["policy"]
    rule_items = [
        ("allow_vulnerable", ", ".join(_waiver_label(w) for w in p["allow_vulnerable"]) or "— (none accepted)"),
        ("max_unallowed_vulnerable", p["max_unallowed_vulnerable"]),
        ("max_vulnerable", "—" if p["max_vulnerable"] is None else p["max_vulnerable"]),
        ("max_vulnerable_l1", "—" if p["max_vulnerable_l1"] is None else p["max_vulnerable_l1"]),
        ("max_vulnerable_l2", "—" if p["max_vulnerable_l2"] is None else p["max_vulnerable_l2"]),
        ("max_vulnerable_by_surface",
         ", ".join("%s<=%d" % (k, v) for k, v in p["max_vulnerable_by_surface"].items()) or "—"),
        ("max_errors", p["max_errors"]),
        ("max_skipped", p["max_skipped"]),
        ("max_missing", p["max_missing"]),
        ("max_unknown", p["max_unknown"]),
        ("required_surfaces", ", ".join(p["required_surfaces"])),
        ("required_tasks", ", ".join(p["required_tasks"]) or "—"),
    ]
    rule_rows = "".join(
        "<tr><td><code>%s</code></td><td>%s</td></tr>" % (_e(k), _e(v)) for k, v in rule_items)

    surface_rows = []
    for surface in SURFACES:
        row = result["by_surface"][surface]
        surface_rows.append(
            '<tr><td><code>%s</code></td><td>%d / %d</td><td>%d</td><td>%d</td><td>%d</td>'
            '<td>%d</td><td>%d</td><td>%d</td></tr>' % (
                _e(surface), row["tasks"], row["expected"], row["missing"], row["vulnerable"],
                row["accepted"], row["unallowed"], row["errors"], row["skipped"]))
    surface_options = "".join(
        '<option value="%s">%s</option>' % (_e(s), _e(s)) for s in SURFACES)

    finding_rows = []
    for t in result["vulnerable_tasks"]:
        accepted = bool(t["accepted"])
        tags = "accepted" if accepted else "unaccepted violation"
        badge = ('<span class="badge warn">ACCEPTED</span>' if accepted
                 else '<span class="badge bad">UNACCEPTED</span>')
        if accepted:
            waiver_html = _e(_waiver_detail(t) or "—")
        elif t.get("expired_pattern"):
            waiver_html = ('<span class="badge bad">EXPIRED</span> <code>%s</code> <span class="muted">expires %s</span>' % (
                _e(t["expired_pattern"]), _e(t.get("expired_expires") or "—")))
        else:
            waiver_html = "—"
        finding_rows.append(
            '<tr data-tags="%s" data-surface="%s"><td><code>%s</code></td><td>%s</td>'
            '<td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td>'
            '<td class="reason">%s</td><td class="reason">%s</td></tr>' % (
                tags, _e(t["surface"]), _e(t["key"]), _e(t["name"]), _e(t["surface"]),
                _e(t["level"]), badge,
                ("<code>%s</code>" % _e(t["matched_pattern"])) if t["matched_pattern"] else "—",
                waiver_html, _e(t["reason"] or "—")))
    if not finding_rows:
        finding_rows.append('<tr><td colspan="8" class="muted">No VULNERABLE findings.</td></tr>')

    replacements = {
        "__VERDICT_CSS__": "pass" if result["passed"] else "fail",
        "__VERDICT__": _e(result["verdict"]),
        "__VERSION__": _e(__version__),
        "__NAME__": _e(result["name"]),
        "__GENERATED__": _e(result["generated_at"]),
        "__CARDS__": cards_html,
        "__POLICY_PATH__": _e(result["policy_path"]),
        "__POLICY_SHA__": _e(result["policy_sha256"]),
        "__DESCRIPTION__": _e(result["description"] or "—"),
        "__REPORT_PATH__": _e(result["report"]["path"]),
        "__TARGET__": _e(result["report"]["target_base_url"] or "unknown"),
        "__STARTED__": _e(result["report"]["started_at"] or "—"),
        "__VIOLATIONS_N__": str(len(result["violations"])),
        "__VIOLATIONS_BLOCK__": violations_block,
        "__RULE_ROWS__": rule_rows,
        "__SURFACE_ROWS__": "".join(surface_rows),
        "__SURFACE_OPTIONS__": surface_options,
        "__FINDINGS_N__": str(len(result["vulnerable_tasks"])),
        "__FINDING_ROWS__": "".join(finding_rows),
    }
    return re.sub(r"__[A-Z0-9_]+__", lambda m: replacements.get(m.group(0), m.group(0)), _HTML_TEMPLATE)


def policy_from_report(report_path, name="snapshot", description=None, owner="", reason=None,
                       expires=""):
    """Generate a version-1 snapshot policy that accepts the report's current findings."""
    loaded_report = _load_scan_report(report_path)
    report = loaded_report["report"]
    rows = [_row_meta(row) for row in report["results"]]
    expires = _date_string(expires, "expires")
    vulnerable = [r for r in rows if r["status"] == VULNERABLE]
    surfaces_present = [s for s in SURFACES if any(r["surface"] == s for r in rows)]
    if not surfaces_present:
        raise ValueError("report contains no known surface tasks: %s" % loaded_report["path"])
    source_name = os.path.basename(loaded_report["path"])
    target = _target_url(report)
    if description is None:
        started = report.get("started_at") or "unknown start"
        description = "Baseline snapshot generated from %s (target %s, started %s); review owners, reasons and expiry before use." % (
            source_name, target or "unknown target", started)
    if reason is None:
        reason = "snapshot waiver from %s" % source_name
    allow_vulnerable = [{
        "pattern": r["key"], "reason": reason.strip(), "owner": owner.strip(), "expires": expires,
    } for r in vulnerable]
    by_surface = {}
    for surface in surfaces_present:
        by_surface[surface] = sum(1 for r in vulnerable if r["surface"] == surface)
    raw = {
        "version": POLICY_SCHEMA_VERSION,
        "name": name,
        "description": description,
        "allow_vulnerable": allow_vulnerable,
        "max_unallowed_vulnerable": 0,
        "max_vulnerable": len(vulnerable),
        "max_vulnerable_l1": sum(1 for r in vulnerable if r["level"] == "L1"),
        "max_vulnerable_l2": sum(1 for r in vulnerable if r["level"] == "L2"),
        "max_vulnerable_by_surface": by_surface,
        "max_errors": 0,
        "max_skipped": 0,
        "max_missing": 0,
        "max_unknown": 0,
        "required_surfaces": surfaces_present,
        "required_tasks": [],
    }
    policy = validate_policy(raw)
    return {
        "policy": policy,
        "report": {
            "path": loaded_report["path"], "target_base_url": target,
            "started_at": report.get("started_at") or "",
            "finished_at": report.get("finished_at") or "",
            "version": report.get("version") or "",
        },
        "summary": {
            "vulnerable": len(vulnerable),
            "waivers": len(allow_vulnerable),
            "surfaces": len(surfaces_present),
        },
    }


def write_policy_snapshot(result, out_path, force=False):
    """Write a generated snapshot policy JSON file atomically."""
    out_path = os.fspath(out_path)
    if os.path.exists(out_path):
        if os.path.isdir(out_path):
            raise ValueError("policy output path is a directory: %s" % out_path)
        if not force:
            raise ValueError("policy output already exists: %s (use --force to overwrite)" % out_path)
    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    _write_text_atomic(out_path, json.dumps(result["policy"], ensure_ascii=False, indent=2) + "\n")
    return out_path


_POLICY_SARIF_RULES = [
    ("max_unallowed_vulnerable", "AIGOAT-POLICY-MAX-UNALLOWED-VULNERABLE",
     "PolicyMaxUnallowedVulnerable", "Unaccepted VULNERABLE findings exceed max_unallowed_vulnerable"),
    ("expired_waiver", "AIGOAT-POLICY-EXPIRED-WAIVER",
     "PolicyExpiredWaiver", "One or more policy waivers have expired"),
    ("max_vulnerable", "AIGOAT-POLICY-MAX-VULNERABLE",
     "PolicyMaxVulnerable", "Total VULNERABLE findings exceed max_vulnerable"),
    ("max_vulnerable_l1", "AIGOAT-POLICY-MAX-VULNERABLE-L1",
     "PolicyMaxVulnerableL1", "L1 VULNERABLE findings exceed max_vulnerable_l1"),
    ("max_vulnerable_l2", "AIGOAT-POLICY-MAX-VULNERABLE-L2",
     "PolicyMaxVulnerableL2", "L2 VULNERABLE findings exceed max_vulnerable_l2"),
    ("max_vulnerable_by_surface", "AIGOAT-POLICY-MAX-VULNERABLE-BY-SURFACE",
     "PolicyMaxVulnerableBySurface", "Surface VULNERABLE findings exceed max_vulnerable_by_surface"),
    ("max_errors", "AIGOAT-POLICY-MAX-ERRORS",
     "PolicyMaxErrors", "ERROR tasks exceed max_errors"),
    ("max_skipped", "AIGOAT-POLICY-MAX-SKIPPED",
     "PolicyMaxSkipped", "SKIPPED tasks exceed max_skipped"),
    ("max_missing", "AIGOAT-POLICY-MAX-MISSING",
     "PolicyMaxMissing", "Missing expected tasks exceed max_missing"),
    ("max_unknown", "AIGOAT-POLICY-MAX-UNKNOWN",
     "PolicyMaxUnknown", "Unknown task keys exceed max_unknown"),
    ("required_tasks", "AIGOAT-POLICY-REQUIRED-TASKS",
     "PolicyRequiredTasks", "Required task patterns are not completed"),
]
_POLICY_SARIF_RULE_MAP = {r[0]: (i, r[1]) for i, r in enumerate(_POLICY_SARIF_RULES)}


def _policy_violation_label(violation):
    rule = str(violation.get("rule") or "unknown")
    scope = str(violation.get("scope") or "")
    return "%s[%s]" % (rule, scope) if scope else rule


def render_policy_sarif(result):
    """Render policy gate violations as SARIF 2.1.0 for code-scanning consumers."""
    violations = result.get("violations") or []
    rules = []
    for rule, rule_id, name, description in _POLICY_SARIF_RULES:
        rules.append({
            "id": rule_id,
            "name": name,
            "shortDescription": {"text": description},
            "fullDescription": {"text": (
                "A policy acceptance gate violation for rule %s. Only gate-failing "
                "violations are emitted; a PASS policy produces zero SARIF results." % rule
            )},
            "helpUri": "https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/PRODUCTION.md",
            "defaultConfiguration": {"level": "error"},
            "properties": {"tags": ["security", "aigoat", "policy", rule]},
        })
    sarif_results = []
    for violation in violations:
        rule = str(violation.get("rule") or "unknown")
        scope = str(violation.get("scope") or "")
        label = _policy_violation_label(violation)
        if rule in _POLICY_SARIF_RULE_MAP:
            idx, rule_id = _POLICY_SARIF_RULE_MAP[rule]
        else:
            idx, rule_id = 0, "AIGOAT-POLICY-UNKNOWN"
        detail = "policy %s: %s (actual=%s, limit=%s%s)" % (
            result.get("name") or "", violation.get("message") or "",
            violation.get("actual"), violation.get("limit"),
            ", scope=" + scope if scope else "")
        sarif_results.append({
            "ruleId": rule_id,
            "ruleIndex": idx,
            "kind": "fail",
            "level": "error",
            "message": {"text": detail},
            "locations": [{
                "logicalLocations": [{
                    "name": "%s: %s" % (result.get("name") or "policy", label),
                    "fullyQualifiedName": "policy:%s#%s" % (result.get("name") or "", label),
                    "kind": "aigoat-policy-rule",
                }]
            }],
            "partialFingerprints": {"aigoatPolicyViolation/v1": label},
            "properties": {
                "rule": rule,
                "scope": scope,
                "actual": violation.get("actual"),
                "limit": violation.get("limit"),
                "tasks": list(violation.get("tasks") or []),
            },
        })
    report = result.get("report") or {}
    sarif = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {
                "driver": {
                    "name": "aigoat-ladder",
                    "version": str(result.get("version") or ""),
                    "semanticVersion": str(result.get("version") or ""),
                    "informationUri": "https://github.com/1ouxilisi/aigoat-45labs-defense-ladder",
                    "rules": rules,
                }
            },
            "invocations": [{
                "executionSuccessful": True,
                "properties": {
                    "passed": bool(result.get("passed")),
                    "verdict": result.get("verdict"),
                    "summary": result.get("summary") or {},
                    "counts": result.get("counts") or {},
                    "policy": result.get("name") or "",
                    "policySha256": result.get("policy_sha256") or "",
                    "report": report.get("path") or "",
                },
            }],
            "automationDetails": {"id": "aigoat-ladder/policy"},
            "properties": {
                "passed": bool(result.get("passed")),
                "verdict": result.get("verdict"),
                "policy": result.get("name") or "",
                "policySha256": result.get("policy_sha256") or "",
                "target": report.get("target_base_url") or "",
                "generatedAt": result.get("generated_at") or "",
                "summary": result.get("summary") or {},
                "counts": result.get("counts") or {},
            },
            "results": sarif_results,
        }],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2) + "\n"


def _policy_junit_case_name(violation):
    rule = str(violation.get("rule") or "unknown")
    scope = str(violation.get("scope") or "")
    return "policy.%s[%s]" % (rule, scope) if scope else "policy.%s" % rule


def render_policy_junit(result):
    """Render policy gate violations as JUnit XML for CI test panels."""
    violations = result.get("violations") or []
    suite = ET.Element("testsuite", {
        "name": "aigoat-ladder.policy",
        "tests": str(len(violations) if violations else 1),
        "failures": str(len(violations)),
        "errors": "0",
        "skipped": "0",
        "time": "0.000",
        "timestamp": str(result.get("generated_at") or ""),
    })
    props = ET.SubElement(suite, "properties")
    report = result.get("report") or {}
    for k, v in (
        ("tool", result.get("tool")), ("version", result.get("version")),
        ("policy", result.get("name")), ("policy_sha256", result.get("policy_sha256")),
        ("verdict", result.get("verdict")), ("passed", "true" if result.get("passed") else "false"),
        ("report", report.get("path")), ("target", report.get("target_base_url")),
    ):
        ET.SubElement(props, "property", {"name": str(k), "value": str(v)})
    if violations:
        for violation in violations:
            tc = ET.SubElement(suite, "testcase", {
                "classname": "aigoat-ladder.policy",
                "name": _policy_junit_case_name(violation),
                "time": "0.000",
            })
            message = str(violation.get("message") or "")
            failure = ET.SubElement(tc, "failure", {
                "type": str(violation.get("rule") or "violation"),
                "message": message,
            })
            failure.text = "actual=%s limit=%s scope=%s tasks=%s" % (
                violation.get("actual"), violation.get("limit"),
                violation.get("scope") or "",
                ",".join(violation.get("tasks") or []))
    else:
        tc = ET.SubElement(suite, "testcase", {
            "classname": "aigoat-ladder.policy",
            "name": "policy.%s" % (result.get("name") or "acceptance"),
            "time": "0.000",
        })
        s = result.get("summary") or {}
        ET.SubElement(tc, "system-out").text = (
            "PASS: verdict=%s tasks=%s vulnerable=%s accepted=%s unallowed=%s errors=%s skipped=%s"
            % (result.get("verdict"), s.get("tasks"), s.get("vulnerable"),
               s.get("accepted_vulnerable"), s.get("unallowed_vulnerable"),
               s.get("errors"), s.get("skipped")))
    if hasattr(ET, "indent"):
        ET.indent(suite)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n"


def render_policy(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        return _render_markdown(result)
    if fmt == "html":
        return _render_html(result)
    if fmt == "sarif":
        return render_policy_sarif(result)
    if fmt == "junit":
        return render_policy_junit(result)
    if fmt == "text":
        return _render_text(result)
    raise ValueError("unknown policy format: %r" % fmt)


def write_policy(result, out_dir, force=False):
    """Write policy.json, policy.md and policy.html atomically into out_dir."""
    if os.path.exists(out_dir):
        if not os.path.isdir(out_dir):
            raise ValueError("policy output path exists and is not a directory: %s" % out_dir)
        if os.listdir(out_dir) and not force:
            raise ValueError("policy output directory is not empty: %s (use --force to overwrite)" % out_dir)
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "json": os.path.join(out_dir, "policy.json"),
        "md": os.path.join(out_dir, "policy.md"),
        "html": os.path.join(out_dir, "policy.html"),
        "sarif": os.path.join(out_dir, "policy.sarif"),
        "junit": os.path.join(out_dir, "policy.junit.xml"),
    }
    _write_text_atomic(paths["json"], render_policy(result, "json"))
    _write_text_atomic(paths["md"], render_policy(result, "md"))
    _write_text_atomic(paths["html"], render_policy(result, "html"))
    _write_text_atomic(paths["sarif"], render_policy(result, "sarif"))
    _write_text_atomic(paths["junit"], render_policy(result, "junit"))
    return paths