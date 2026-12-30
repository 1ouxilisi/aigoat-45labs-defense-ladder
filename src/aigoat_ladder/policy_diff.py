"""Policy drift audit for ``aigoat-ladder`` acceptance policies.

``policy-diff`` compares two version-1 acceptance policy files (normally an
older reviewed snapshot and a candidate change) and classifies governance
drift: waivers added / removed / edited, caps tightened / loosened, required
surfaces and tasks added / removed, plus metadata-only edits.
"""

from __future__ import annotations

import copy
import html
import json
import os
import re
import time
import xml.etree.ElementTree as ET

from . import __version__
from .diff import _write_text_atomic
from .models import EXIT_GATE_FAILED, EXIT_OK
from .policy import load_policy

_BASE_CAPS = [
    "max_unallowed_vulnerable",
    "max_vulnerable",
    "max_vulnerable_l1",
    "max_vulnerable_l2",
    "max_errors",
    "max_skipped",
    "max_missing",
    "max_unknown",
]

_VERDICT_CSS = {
    "UNCHANGED": "good",
    "METADATA_ONLY": "neutral",
    "TIGHTENED": "good",
    "LOOSENED": "warn",
    "MIXED": "warn",
    "CHANGED": "neutral",
}
_DIRECTION_CSS = {
    "looser": "warn",
    "tighter": "good",
    "neutral": "neutral",
    "mixed": "warn",
    "none": "muted",
}
_ACTION_CSS = {"added": "warn", "removed": "good", "changed": "neutral"}


def _now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _e(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def _md(value):
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def _fmt_value(value):
    return "unbounded" if value is None else str(value)


def _side(loaded, label=None):
    policy = loaded["policy"]
    return {
        "label": (label or policy["name"]).strip() or policy["name"],
        "name": policy["name"],
        "description": policy["description"],
        "path": loaded["path"],
        "sha256": loaded["sha256"],
    }


def _cap_direction(left, right):
    if left is None and right is not None:
        return "tighter"
    if left is not None and right is None:
        return "looser"
    return "tighter" if right < left else "looser"


def _expiry_direction(left, right):
    if not left and right:
        return "tighter"
    if left and not right:
        return "looser"
    return "tighter" if right < left else "looser"


def _waiver_direction(changes):
    directions = {c["direction"] for c in changes}
    if "looser" in directions and "tighter" in directions:
        return "mixed"
    if "looser" in directions:
        return "looser"
    if "tighter" in directions:
        return "tighter"
    return "neutral"


def _count_directions(items):
    looser = tighter = 0
    for item in items:
        d = item.get("direction")
        if d == "looser":
            looser += 1
        elif d == "tighter":
            tighter += 1
        elif d == "mixed":
            looser += 1
            tighter += 1
    return looser, tighter


def _waiver_detail(waiver):
    bits = []
    if waiver.get("owner"):
        bits.append("owner=%s" % waiver["owner"])
    if waiver.get("expires"):
        bits.append("expires=%s" % waiver["expires"])
    if waiver.get("reason"):
        bits.append("reason=%s" % waiver["reason"])
    return "; ".join(bits) if bits else "(no audit metadata)"


def _compare_waivers(left, right):
    lmap = {w["pattern"]: w for w in left["allow_vulnerable"]}
    rmap = {w["pattern"]: w for w in right["allow_vulnerable"]}
    added, removed, changed, unchanged = [], [], [], []
    for pattern in sorted(set(lmap) | set(rmap)):
        lw, rw = lmap.get(pattern), rmap.get(pattern)
        if lw is None:
            item = dict(rw)
            item["summary"] = _waiver_detail(rw)
            added.append(item)
        elif rw is None:
            item = dict(lw)
            item["summary"] = _waiver_detail(lw)
            removed.append(item)
        else:
            changes = []
            for field in ("expires", "owner", "reason"):
                lv, rv = lw.get(field, ""), rw.get(field, "")
                if lv == rv:
                    continue
                if field == "expires":
                    direction = _expiry_direction(lv, rv)
                else:
                    direction = "neutral"
                changes.append({
                    "field": field, "left": lv, "right": rv, "direction": direction,
                })
            if changes:
                changed.append({
                    "pattern": pattern,
                    "changed_fields": [c["field"] for c in changes],
                    "changes": changes,
                    "left": dict(lw),
                    "right": dict(rw),
                    "direction": _waiver_direction(changes),
                })
            else:
                unchanged.append(pattern)
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged_patterns": unchanged,
    }


def _compare_caps(left, right):
    changes = []
    for field in _BASE_CAPS:
        lv, rv = left.get(field), right.get(field)
        if lv == rv:
            continue
        if lv is None:
            classification = "added"
        elif rv is None:
            classification = "removed"
        else:
            classification = "changed"
        changes.append({
            "field": field, "scope": "policy", "left": lv, "right": rv,
            "change": classification, "direction": _cap_direction(lv, rv),
        })
    lsurf = left.get("max_vulnerable_by_surface") or {}
    rsurf = right.get("max_vulnerable_by_surface") or {}
    for surface in sorted(set(lsurf) | set(rsurf)):
        lv, rv = lsurf.get(surface), rsurf.get(surface)
        if lv == rv:
            continue
        if lv is None:
            classification = "added"
        elif rv is None:
            classification = "removed"
        else:
            classification = "changed"
        changes.append({
            "field": "max_vulnerable_by_surface.%s" % surface,
            "scope": "surface:%s" % surface, "left": lv, "right": rv,
            "change": classification, "direction": _cap_direction(lv, rv),
        })
    return changes


def _compare_requirements(left, right):
    changes = []
    for field in ("required_surfaces", "required_tasks"):
        lset, rset = set(left.get(field) or []), set(right.get(field) or [])
        for value in sorted(lset | rset):
            if value in lset and value in rset:
                continue
            if value in rset:
                changes.append({
                    "kind": field, "value": value, "change": "added", "direction": "tighter",
                })
            else:
                changes.append({
                    "kind": field, "value": value, "change": "removed", "direction": "looser",
                })
    return changes


def _compare_policies(left_loaded, right_loaded, left_label=None, right_label=None):
    lp, rp = left_loaded["policy"], right_loaded["policy"]
    waivers = _compare_waivers(lp, rp)
    caps = _compare_caps(lp, rp)
    reqs = _compare_requirements(lp, rp)
    metadata = {
        field: {"left": lp.get(field, ""), "right": rp.get(field, ""),
                "changed": lp.get(field, "") != rp.get(field, "")}
        for field in ("name", "description")
    }
    metadata_changed = any(v["changed"] for v in metadata.values())
    total_changes = (len(waivers["added"]) + len(waivers["removed"]) +
                     len(waivers["changed"]) + len(caps) + len(reqs))
    looser = len(waivers["added"])
    tighter = len(waivers["removed"])
    l2, t2 = _count_directions(waivers["changed"])
    looser += l2
    tighter += t2
    l3, t3 = _count_directions(caps)
    looser += l3
    tighter += t3
    l4, t4 = _count_directions(reqs)
    looser += l4
    tighter += t4
    drift = total_changes > 0
    if drift:
        if looser and tighter:
            direction, verdict = "mixed", "MIXED"
        elif looser:
            direction, verdict = "looser", "LOOSENED"
        elif tighter:
            direction, verdict = "tighter", "TIGHTENED"
        else:
            direction, verdict = "neutral", "CHANGED"
    elif metadata_changed:
        direction, verdict = "none", "METADATA_ONLY"
    else:
        direction, verdict = "none", "UNCHANGED"
    summary = {
        "verdict": verdict,
        "drift": drift,
        "direction": direction,
        "total_changes": total_changes,
        "looser_changes": looser,
        "tighter_changes": tighter,
        "waivers_added": len(waivers["added"]),
        "waivers_removed": len(waivers["removed"]),
        "waivers_changed": len(waivers["changed"]),
        "waivers_unchanged": len(waivers["unchanged_patterns"]),
        "cap_changes": len(caps),
        "requirement_changes": len(reqs),
        "metadata_changed": metadata_changed,
    }
    return {
        "tool": "aigoat-ladder",
        "version": __version__,
        "generated_at": _now_utc(),
        "left": _side(left_loaded, left_label),
        "right": _side(right_loaded, right_label),
        "summary": summary,
        "metadata": metadata,
        "waivers": waivers,
        "cap_changes": caps,
        "requirement_changes": reqs,
    }


def compare_policy_files(left_path, right_path, left_label=None, right_label=None):
    """Load two policy files, validate both, and return a drift report dict."""
    left = load_policy(left_path)
    right = load_policy(right_path)
    return _compare_policies(left, right, left_label=left_label, right_label=right_label)


_POLICY_DIFF_SARIF_RULES = [
    ("waiver_added", "AIGOAT-POLICY-DIFF-WAIVER-ADDED", "PolicyDiffWaiverAdded",
     "A waiver was added to the acceptance policy"),
    ("waiver_removed", "AIGOAT-POLICY-DIFF-WAIVER-REMOVED", "PolicyDiffWaiverRemoved",
     "A waiver was removed from the acceptance policy"),
    ("waiver_changed", "AIGOAT-POLICY-DIFF-WAIVER-CHANGED", "PolicyDiffWaiverChanged",
     "An existing waiver was changed"),
    ("cap_changed", "AIGOAT-POLICY-DIFF-CAP-CHANGED", "PolicyDiffCapChanged",
     "An acceptance threshold cap was changed"),
    ("requirement_changed", "AIGOAT-POLICY-DIFF-REQUIREMENT-CHANGED", "PolicyDiffRequirementChanged",
     "An acceptance requirement was added or removed"),
]
_POLICY_DIFF_SARIF_RULE_MAP = {r[0]: (i, r[1]) for i, r in enumerate(_POLICY_DIFF_SARIF_RULES)}


def _policy_diff_mode(fail_on_drift, fail_on_looser):
    if fail_on_drift and fail_on_looser:
        return "drift+looser"
    if fail_on_drift:
        return "drift"
    if fail_on_looser:
        return "looser"
    return "report-only"


def policy_diff_violations(result, fail_on_drift=None, fail_on_looser=None):
    """Return itemized policy-diff gate violations for the enabled gate mode.

    With ``--fail-on-drift`` every waiver/cap/requirement change is a violation.
    With ``--fail-on-looser`` only changes whose direction is looser (or mixed)
    are violations. With neither flag the report is informational and yields no
    gate violations.
    """
    gate = result.get("gate") if isinstance(result.get("gate"), dict) else {}
    if fail_on_drift is None:
        fail_on_drift = bool(gate.get("fail_on_drift"))
    if fail_on_looser is None:
        fail_on_looser = bool(gate.get("fail_on_looser"))
    items = []
    waivers = result.get("waivers") or {}
    for waiver in waivers.get("added") or []:
        pattern = str(waiver.get("pattern") or "")
        summary = waiver.get("summary") or _waiver_detail(waiver)
        items.append({
            "category": "waiver_added",
            "key": "waiver:%s" % pattern,
            "direction": "looser",
            "message": "waiver added: %s — %s" % (pattern, summary),
            "detailText": "pattern=%s owner=%s expires=%s reason=%s" % (
                pattern, waiver.get("owner") or "", waiver.get("expires") or "",
                waiver.get("reason") or ""),
            "properties": {
                "pattern": pattern,
                "summary": summary,
                "owner": waiver.get("owner") or "",
                "expires": waiver.get("expires") or "",
                "reason": waiver.get("reason") or "",
            },
        })
    for waiver in waivers.get("removed") or []:
        pattern = str(waiver.get("pattern") or "")
        summary = waiver.get("summary") or _waiver_detail(waiver)
        items.append({
            "category": "waiver_removed",
            "key": "waiver:%s" % pattern,
            "direction": "tighter",
            "message": "waiver removed: %s — %s" % (pattern, summary),
            "detailText": "pattern=%s owner=%s expires=%s reason=%s" % (
                pattern, waiver.get("owner") or "", waiver.get("expires") or "",
                waiver.get("reason") or ""),
            "properties": {
                "pattern": pattern,
                "summary": summary,
                "owner": waiver.get("owner") or "",
                "expires": waiver.get("expires") or "",
                "reason": waiver.get("reason") or "",
            },
        })
    for waiver in waivers.get("changed") or []:
        pattern = str(waiver.get("pattern") or "")
        bits = ["%s %s -> %s (%s)" % (
            c["field"], c["left"] or "(empty)", c["right"] or "(empty)", c["direction"])
            for c in waiver.get("changes") or []]
        detail_text = "; ".join(bits)
        direction = str(waiver.get("direction") or "neutral")
        items.append({
            "category": "waiver_changed",
            "key": "waiver:%s" % pattern,
            "direction": direction,
            "message": "waiver changed: %s [%s] — %s" % (pattern, direction, detail_text),
            "detailText": "pattern=%s changes=%s" % (pattern, detail_text),
            "properties": {
                "pattern": pattern,
                "changedFields": list(waiver.get("changed_fields") or []),
                "changes": [dict(c) for c in waiver.get("changes") or []],
            },
        })
    for cap in result.get("cap_changes") or []:
        field = str(cap.get("field") or "")
        direction = str(cap.get("direction") or "neutral")
        detail_text = "field=%s scope=%s left=%s right=%s change=%s direction=%s" % (
            field, cap.get("scope") or "", _fmt_value(cap.get("left")),
            _fmt_value(cap.get("right")), cap.get("change") or "", direction)
        items.append({
            "category": "cap_changed",
            "key": "cap:%s" % field,
            "direction": direction,
            "message": "cap %s: %s -> %s (%s, %s)" % (
                field, _fmt_value(cap.get("left")), _fmt_value(cap.get("right")),
                cap.get("change") or "", direction),
            "detailText": detail_text,
            "properties": {
                "field": field,
                "scope": cap.get("scope") or "",
                "left": cap.get("left"),
                "right": cap.get("right"),
                "change": cap.get("change") or "",
                "direction": direction,
            },
        })
    for req in result.get("requirement_changes") or []:
        kind = str(req.get("kind") or "")
        value = str(req.get("value") or "")
        direction = str(req.get("direction") or "neutral")
        detail_text = "kind=%s value=%s change=%s direction=%s" % (
            kind, value, req.get("change") or "", direction)
        items.append({
            "category": "requirement_changed",
            "key": "requirement:%s:%s" % (kind, value),
            "direction": direction,
            "message": "requirement %s: %s %s" % (
                kind, req.get("change") or "", value),
            "detailText": detail_text,
            "properties": {
                "kind": kind,
                "value": value,
                "change": req.get("change") or "",
                "direction": direction,
            },
        })
    if fail_on_drift:
        return items
    if fail_on_looser:
        return [item for item in items if item["direction"] in ("looser", "mixed")]
    return []


def prepare_policy_diff_result(result, fail_on_drift=False, fail_on_looser=False):
    """Attach schema_version and the CI gate classification to a drift report copy."""
    prepared = copy.deepcopy(result)
    prepared["schema_version"] = "1"
    summary = prepared.get("summary") or {}
    prepared["gate"] = {
        "schema_version": "1",
        "tool": "aigoat-ladder",
        "version": prepared.get("version") or __version__,
        "mode": _policy_diff_mode(bool(fail_on_drift), bool(fail_on_looser)),
        "required": bool(fail_on_drift or fail_on_looser),
        "fail_on_drift": bool(fail_on_drift),
        "fail_on_looser": bool(fail_on_looser),
        "report_verdict": summary.get("verdict") or "",
        "drift": bool(summary.get("drift")),
        "direction": summary.get("direction") or "none",
        "generated_at": prepared.get("generated_at") or "",
        "passed": True,
        "verdict": "PASS",
        "violations": 0,
    }
    violations = policy_diff_violations(prepared)
    prepared["gate"]["violations"] = len(violations)
    prepared["gate"]["passed"] = len(violations) == 0
    prepared["gate"]["verdict"] = "PASS" if prepared["gate"]["passed"] else "FAIL"
    return prepared


def _policy_diff_gate_info(result):
    gate = result.get("gate") if isinstance(result.get("gate"), dict) else {}
    mode = str(gate.get("mode") or "report-only")
    passed = bool(gate.get("passed", True))
    verdict = str(gate.get("verdict") or ("PASS" if passed else "FAIL"))
    return gate, mode, passed, verdict


def render_policy_diff_sarif(result):
    """Render policy-diff gate violations as SARIF 2.1.0."""
    violations = policy_diff_violations(result)
    gate, mode, passed, verdict = _policy_diff_gate_info(result)
    rules = []
    for category, rule_id, name, description in _POLICY_DIFF_SARIF_RULES:
        rules.append({
            "id": rule_id,
            "name": name,
            "shortDescription": {"text": description},
            "fullDescription": {"text": (
                "An aigoat-ladder policy drift gate failure (%s). Only itemized "
                "gate-failing changes are emitted; a PASS gate produces zero results." % category
            )},
            "helpUri": "https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/PRODUCTION.md",
            "defaultConfiguration": {"level": "error"},
            "properties": {"tags": ["security", "aigoat", "policy-diff", category]},
        })
    left = result.get("left") or {}
    right = result.get("right") or {}
    summary = result.get("summary") or {}
    sarif_results = []
    for violation in violations:
        category = str(violation.get("category") or "cap_changed")
        if category in _POLICY_DIFF_SARIF_RULE_MAP:
            idx, rule_id = _POLICY_DIFF_SARIF_RULE_MAP[category]
        else:
            idx, rule_id = 0, "AIGOAT-POLICY-DIFF-UNKNOWN"
        key = str(violation.get("key") or "")
        props = {
            "category": category,
            "key": key,
            "direction": violation.get("direction") or "neutral",
            "gateMode": mode,
            "leftName": left.get("name") or "",
            "rightName": right.get("name") or "",
            "leftSha256": left.get("sha256") or "",
            "rightSha256": right.get("sha256") or "",
        }
        props.update(violation.get("properties") or {})
        sarif_results.append({
            "ruleId": rule_id,
            "ruleIndex": idx,
            "kind": "fail",
            "level": "error",
            "message": {"text": "policy-diff: %s" % (violation.get("message") or "")},
            "locations": [{
                "logicalLocations": [{
                    "name": "policy-diff: %s" % key,
                    "fullyQualifiedName": "policy-diff:%s->%s#%s" % (
                        left.get("name") or "", right.get("name") or "", key),
                    "kind": "aigoat-policy-diff-item",
                }]
            }],
            "partialFingerprints": {
                "aigoatPolicyDiffViolation/v1": "%s:%s" % (category, key),
            },
            "properties": props,
        })
    common_props = {
        "passed": passed,
        "verdict": verdict,
        "gateMode": mode,
        "reportVerdict": summary.get("verdict") or "",
        "drift": bool(summary.get("drift")),
        "direction": summary.get("direction") or "none",
        "leftName": left.get("name") or "",
        "leftSha256": left.get("sha256") or "",
        "rightName": right.get("name") or "",
        "rightSha256": right.get("sha256") or "",
        "summary": copy.deepcopy(summary),
        "generatedAt": result.get("generated_at") or "",
    }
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
                "properties": dict(common_props),
            }],
            "automationDetails": {"id": "aigoat-ladder/policy-diff"},
            "properties": dict(common_props),
            "results": sarif_results,
        }],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2) + "\n"


def render_policy_diff_junit(result):
    """Render policy-diff gate violations as JUnit XML for CI test panels."""
    violations = policy_diff_violations(result)
    gate, mode, passed, verdict = _policy_diff_gate_info(result)
    summary = result.get("summary") or {}
    left = result.get("left") or {}
    right = result.get("right") or {}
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
        "name": "aigoat-ladder.policy-diff",
        "tests": str(tests),
        "failures": str(failures),
        "errors": "0",
        "skipped": "0",
        "time": "0.000",
        "timestamp": str(result.get("generated_at") or ""),
    })
    props = ET.SubElement(suite, "properties")
    for k, v in (
        ("tool", result.get("tool") or "aigoat-ladder"),
        ("version", result.get("version") or __version__),
        ("schema_version", result.get("schema_version") or "1"),
        ("left_name", left.get("name") or ""),
        ("left_sha256", left.get("sha256") or ""),
        ("right_name", right.get("name") or ""),
        ("right_sha256", right.get("sha256") or ""),
        ("verdict", verdict),
        ("report_verdict", summary.get("verdict") or ""),
        ("gate_mode", mode),
        ("passed", "true" if passed else "false"),
        ("fail_on_drift", "true" if gate.get("fail_on_drift") else "false"),
        ("fail_on_looser", "true" if gate.get("fail_on_looser") else "false"),
        ("drift", "true" if summary.get("drift") else "false"),
        ("direction", summary.get("direction") or "none"),
        ("total_changes", summary.get("total_changes", 0)),
        ("looser_changes", summary.get("looser_changes", 0)),
        ("tighter_changes", summary.get("tighter_changes", 0)),
        ("waivers_added", summary.get("waivers_added", 0)),
        ("waivers_removed", summary.get("waivers_removed", 0)),
        ("waivers_changed", summary.get("waivers_changed", 0)),
        ("cap_changes", summary.get("cap_changes", 0)),
        ("requirement_changes", summary.get("requirement_changes", 0)),
        ("metadata_changed", "true" if summary.get("metadata_changed") else "false"),
        ("generated_at", result.get("generated_at") or ""),
    ):
        ET.SubElement(props, "property", {"name": str(k), "value": str(v)})
    if violations:
        for violation in violations:
            category = str(violation.get("category") or "cap_changed")
            key = str(violation.get("key") or "")
            tc = ET.SubElement(suite, "testcase", {
                "classname": "aigoat-ladder.policy-diff",
                "name": "policy-diff.%s[%s]" % (category, key),
                "time": "0.000",
            })
            failure = ET.SubElement(tc, "failure", {
                "type": category,
                "message": str(violation.get("message") or ""),
            })
            failure.text = "key=%s direction=%s left=%s right=%s gate_mode=%s; %s" % (
                key, violation.get("direction") or "neutral",
                left.get("name") or "", right.get("name") or "", mode,
                violation.get("detailText") or "")
    elif passed:
        tc = ET.SubElement(suite, "testcase", {
            "classname": "aigoat-ladder.policy-diff",
            "name": "policy-diff.gate",
            "time": "0.000",
        })
        ET.SubElement(tc, "system-out").text = (
            "PASS: verdict=%s gate_mode=%s changes=%d looser=%d tighter=%d "
            "waivers=+%d/-%d/~%d caps=%d requirements=%d" % (
                summary.get("verdict") or "", mode,
                int(summary.get("total_changes", 0) or 0),
                int(summary.get("looser_changes", 0) or 0),
                int(summary.get("tighter_changes", 0) or 0),
                int(summary.get("waivers_added", 0) or 0),
                int(summary.get("waivers_removed", 0) or 0),
                int(summary.get("waivers_changed", 0) or 0),
                int(summary.get("cap_changes", 0) or 0),
                int(summary.get("requirement_changes", 0) or 0)))
    else:
        tc = ET.SubElement(suite, "testcase", {
            "classname": "aigoat-ladder.policy-diff",
            "name": "policy-diff.gate",
            "time": "0.000",
        })
        failure = ET.SubElement(tc, "failure", {
            "type": "gate",
            "message": "policy-diff gate failed without itemized violations",
        })
        failure.text = "verdict=%s" % verdict
    if hasattr(ET, "indent"):
        ET.indent(suite)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n"


def _render_text(result):
    s = result["summary"]
    left, right = result["left"], result["right"]
    lines = [
        "policy-diff: %s -> %s" % (left["label"], right["label"]),
        "verdict: %s (drift=%s, direction=%s)" % (
            s["verdict"], "yes" if s["drift"] else "no", s["direction"]),
        "summary: changes=%d (looser=%d tighter=%d) · waivers +%d/-%d/~%d (=%d) · caps=%d · requirements=%d · metadata=%s" % (
            s["total_changes"], s["looser_changes"], s["tighter_changes"],
            s["waivers_added"], s["waivers_removed"], s["waivers_changed"],
            s["waivers_unchanged"], s["cap_changes"], s["requirement_changes"],
            "changed" if s["metadata_changed"] else "unchanged"),
        "policies: left=%s sha256=%s | right=%s sha256=%s" % (
            left["name"], left["sha256"], right["name"], right["sha256"]),
    ]
    if s["metadata_changed"]:
        for field in ("name", "description"):
            m = result["metadata"][field]
            if m["changed"]:
                lines.append("metadata: %s %r -> %r" % (field, m["left"], m["right"]))
    if result["waivers"]["added"]:
        lines.append("waivers added:")
        for w in result["waivers"]["added"]:
            lines.append("  [ADDED] %s — %s" % (w["pattern"], w["summary"]))
    if result["waivers"]["removed"]:
        lines.append("waivers removed:")
        for w in result["waivers"]["removed"]:
            lines.append("  [REMOVED] %s — %s" % (w["pattern"], w["summary"]))
    if result["waivers"]["changed"]:
        lines.append("waivers changed:")
        for w in result["waivers"]["changed"]:
            bits = ["%s %s -> %s (%s)" % (
                c["field"], c["left"] or "(empty)", c["right"] or "(empty)", c["direction"])
                for c in w["changes"]]
            lines.append("  [CHANGED] %s [%s] — %s" % (
                w["pattern"], w["direction"], "; ".join(bits)))
    if result["cap_changes"]:
        lines.append("cap changes:")
        for c in result["cap_changes"]:
            lines.append("  [%s] %s %s -> %s (%s)" % (
                c["direction"].upper(), c["field"], _fmt_value(c["left"]),
                _fmt_value(c["right"]), c["change"]))
    if result["requirement_changes"]:
        lines.append("requirement changes:")
        for r in result["requirement_changes"]:
            lines.append("  [%s] %s %s %s" % (
                r["direction"].upper(), r["kind"], r["change"], r["value"]))
    if not s["drift"]:
        lines.append("no governance drift (waivers, caps and requirements unchanged)")
    return "\n".join(lines) + "\n"


def _render_markdown(result):
    s = result["summary"]
    left, right = result["left"], result["right"]
    out = [
        "# Policy Drift Report (aigoat-ladder v%s)" % result["version"],
        "",
        "**Verdict:** `%s` · **Drift:** %s · **Direction:** `%s`" % (
            s["verdict"], "yes" if s["drift"] else "no", s["direction"]),
        "",
        "Generated: %s" % result["generated_at"],
        "",
        "## Policies",
        "",
        "| Side | Label | Name | SHA256 | Path |",
        "| --- | --- | --- | --- | --- |",
        "| Left | %s | %s | `%s` | `%s` |" % (
            _md(left["label"]), _md(left["name"]), _md(left["sha256"]), _md(left["path"])),
        "| Right | %s | %s | `%s` | `%s` |" % (
            _md(right["label"]), _md(right["name"]), _md(right["sha256"]), _md(right["path"])),
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        "| Verdict | **%s** |" % s["verdict"],
        "| Governance changes | %d |" % s["total_changes"],
        "| Looser / tighter changes | %d / %d |" % (s["looser_changes"], s["tighter_changes"]),
        "| Waivers added / removed / changed | %d / %d / %d |" % (
            s["waivers_added"], s["waivers_removed"], s["waivers_changed"]),
        "| Waivers unchanged | %d |" % s["waivers_unchanged"],
        "| Cap changes | %d |" % s["cap_changes"],
        "| Requirement changes | %d |" % s["requirement_changes"],
        "| Metadata changed | %s |" % ("yes" if s["metadata_changed"] else "no"),
        "",
        "## Waiver changes",
        "",
    ]
    if result["waivers"]["added"]:
        out += [
            "### Added (looser)",
            "",
            "| Pattern | Owner | Reason | Expires |",
            "| --- | --- | --- | --- |",
        ]
        for w in result["waivers"]["added"]:
            out.append("| `%s` | %s | %s | %s |" % (
                _md(w["pattern"]), _md(w.get("owner") or "—"),
                _md(w.get("reason") or "—"), _md(w.get("expires") or "—")))
        out.append("")
    if result["waivers"]["removed"]:
        out += [
            "### Removed (tighter)",
            "",
            "| Pattern | Owner | Reason | Expires |",
            "| --- | --- | --- | --- |",
        ]
        for w in result["waivers"]["removed"]:
            out.append("| `%s` | %s | %s | %s |" % (
                _md(w["pattern"]), _md(w.get("owner") or "—"),
                _md(w.get("reason") or "—"), _md(w.get("expires") or "—")))
        out.append("")
    if result["waivers"]["changed"]:
        out += [
            "### Changed",
            "",
            "| Pattern | Direction | Field changes |",
            "| --- | --- | --- |",
        ]
        for w in result["waivers"]["changed"]:
            detail = "<br>".join(
                "%s: `%s` → `%s` (%s)" % (
                    c["field"], _md(c["left"] or "(empty)"), _md(c["right"] or "(empty)"),
                    c["direction"]) for c in w["changes"])
            out.append("| `%s` | %s | %s |" % (
                _md(w["pattern"]), w["direction"], detail))
        out.append("")
    if not (result["waivers"]["added"] or result["waivers"]["removed"] or result["waivers"]["changed"]):
        out += ["No waiver changes.", ""]
    out += [
        "## Cap changes",
        "",
    ]
    if result["cap_changes"]:
        out += [
            "| Field | Scope | Left | Right | Change | Direction |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for c in result["cap_changes"]:
            out.append("| `%s` | %s | %s | %s | %s | %s |" % (
                _md(c["field"]), _md(c["scope"]), _md(_fmt_value(c["left"])),
                _md(_fmt_value(c["right"])), c["change"], c["direction"]))
        out.append("")
    else:
        out += ["No cap changes.", ""]
    out += [
        "## Requirement changes",
        "",
    ]
    if result["requirement_changes"]:
        out += [
            "| Kind | Value | Change | Direction |",
            "| --- | --- | --- | --- |",
        ]
        for r in result["requirement_changes"]:
            out.append("| %s | `%s` | %s | %s |" % (
                r["kind"], _md(r["value"]), r["change"], r["direction"]))
        out.append("")
    else:
        out += ["No requirement changes.", ""]
    return "\n".join(out)


def _render_html(result):
    s = result["summary"]
    left, right = result["left"], result["right"]
    verdict_css = _VERDICT_CSS.get(s["verdict"], "neutral")

    def waiver_side(w):
        if not w:
            return "—"
        parts = []
        for field in ("owner", "reason", "expires"):
            value = w.get(field) or "—"
            parts.append("<span class=\"muted\">%s</span> %s" % (field, _e(value)))
        return "<br>".join(parts)

    waiver_rows = []
    for w in result["waivers"]["added"]:
        waiver_rows.append(
            '<tr data-action="added" data-direction="looser"><td><span class="badge warn">ADDED</span></td>'
            '<td><code>%s</code></td><td><span class="badge warn">looser</span></td><td>—</td>'
            '<td>—</td><td>%s</td></tr>' % (_e(w["pattern"]), waiver_side(w)))
    for w in result["waivers"]["removed"]:
        waiver_rows.append(
            '<tr data-action="removed" data-direction="tighter"><td><span class="badge good">REMOVED</span></td>'
            '<td><code>%s</code></td><td><span class="badge good">tighter</span></td><td>—</td>'
            '<td>%s</td><td>—</td></tr>' % (_e(w["pattern"]), waiver_side(w)))
    for w in result["waivers"]["changed"]:
        fields = ", ".join(w["changed_fields"])
        detail = []
        for c in w["changes"]:
            detail.append("%s: <code>%s</code> → <code>%s</code> <span class=\"badge %s\">%s</span>" % (
                _e(c["field"]), _e(c["left"] or "(empty)"), _e(c["right"] or "(empty)"),
                _DIRECTION_CSS.get(c["direction"], "neutral"), _e(c["direction"])))
        waiver_rows.append(
            '<tr data-action="changed" data-direction="%s"><td><span class="badge neutral">CHANGED</span></td>'
            '<td><code>%s</code></td><td><span class="badge %s">%s</span></td>'
            '<td>%s</td><td>%s</td><td>%s</td></tr>' % (
                _e(w["direction"]), _e(w["pattern"]),
                _DIRECTION_CSS.get(w["direction"], "neutral"), _e(w["direction"]),
                _e(fields), waiver_side(w["left"]), waiver_side(w["right"])))
    waiver_body = "".join(waiver_rows) or (
        '<tr><td colspan="6" class="muted">No waiver changes.</td></tr>')

    cap_rows = []
    for c in result["cap_changes"]:
        cap_rows.append(
            '<tr data-direction="%s"><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td>'
            '<td><span class="badge neutral">%s</span></td>'
            '<td><span class="badge %s">%s</span></td></tr>' % (
                _e(c["direction"]), _e(c["field"]), _e(c["scope"]),
                _e(_fmt_value(c["left"])), _e(_fmt_value(c["right"])), _e(c["change"]),
                _DIRECTION_CSS.get(c["direction"], "neutral"), _e(c["direction"])))
    cap_body = "".join(cap_rows) or (
        '<tr><td colspan="6" class="muted">No cap changes.</td></tr>')

    req_rows = []
    for r in result["requirement_changes"]:
        req_rows.append(
            '<tr data-direction="%s"><td>%s</td><td><code>%s</code></td>'
            '<td><span class="badge neutral">%s</span></td>'
            '<td><span class="badge %s">%s</span></td></tr>' % (
                _e(r["direction"]), _e(r["kind"]), _e(r["value"]), _e(r["change"]),
                _DIRECTION_CSS.get(r["direction"], "neutral"), _e(r["direction"])))
    req_body = "".join(req_rows) or (
        '<tr><td colspan="4" class="muted">No requirement changes.</td></tr>')

    metadata_rows = []
    for field in ("name", "description"):
        m = result["metadata"][field]
        badge = '<span class="badge warn">changed</span>' if m["changed"] else (
            '<span class="badge muted">unchanged</span>')
        metadata_rows.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            _e(field), _e(m["left"]), _e(m["right"]), badge))

    template = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AIGoat Policy Drift Report</title>
<style>
:root{--bg:#f5f7fa;--card:#fff;--ink:#17212b;--muted:#64707d;--line:#dbe2ea;--bad:#b42318;--good:#16794a;--warn:#a15c00;--err:#7a271a;--blue:#0b63c5}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#0f1c2e;color:#fff;padding:26px 32px}header h1{margin:0 0 6px;font-size:24px}header .sub{color:#b9c7d8;font-size:13px}
main{max-width:1360px;margin:0 auto;padding:22px 24px 48px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}.card .n{font-size:24px;font-weight:700}.card .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.card.bad .n{color:var(--bad)}.card.good .n{color:var(--good)}.card.err .n{color:var(--err)}.card.warn .n{color:var(--warn)}.card.neutral .n{color:#39516f}.card.blue .n{color:var(--blue)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:18px}h2{margin:0 0 12px;font-size:16px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:8px 9px;text-align:left;vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em}
.badge{display:inline-block;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:700;white-space:nowrap}.badge.bad{background:#fee4e2;color:var(--bad)}.badge.good{background:#dcfae6;color:var(--good)}.badge.neutral{background:#e8eef6;color:#39516f}.badge.warn{background:#fff0d6;color:var(--warn)}.badge.err{background:#fde8e4;color:var(--err)}.badge.muted{background:#eef1f4;color:var(--muted)}.badge.blue{background:#e0edff;color:var(--blue)}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px}select,input{padding:7px 9px;border:1px solid var(--line);border-radius:7px;font:inherit;background:#fff}input{min-width:240px}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px;overflow-wrap:anywhere}.meta{display:grid;grid-template-columns:max-content 1fr;gap:5px 14px;margin:0}.meta dt{color:var(--muted)}.meta dd{margin:0;overflow-wrap:anywhere}
.muted{color:var(--muted)}.foot{color:var(--muted);font-size:12px;margin-top:10px}.hidden{display:none}
</style></head><body>
<header><h1>AIGoat Policy Drift Report</h1><div class="sub">aigoat-ladder v__VER__ · __LEFT_LABEL__ → __RIGHT_LABEL__ · generated __GENERATED__</div></header>
<main>
<div class="cards">
<div class="card __VERDICT_CSS__"><div class="n">__VERDICT__</div><div class="l">Verdict</div></div>
<div class="card warn"><div class="n">__LOOSER__</div><div class="l">Looser changes</div></div>
<div class="card good"><div class="n">__TIGHTER__</div><div class="l">Tighter changes</div></div>
<div class="card"><div class="n">__TOTAL__</div><div class="l">Governance changes</div></div>
<div class="card"><div class="n">__WAIVER_DELTA__</div><div class="l">Waivers + / - / ~</div></div>
<div class="card"><div class="n">__CAPS__</div><div class="l">Cap changes</div></div>
</div>
<section><h2>Policy metadata</h2><dl class="meta">
<dt>Left</dt><dd><b>__LEFT_LABEL__</b> — <code>__LEFT_PATH__</code></dd>
<dt>Left name · sha256</dt><dd>__LEFT_NAME__ · <code>__LEFT_SHA__</code></dd>
<dt>Right</dt><dd><b>__RIGHT_LABEL__</b> — <code>__RIGHT_PATH__</code></dd>
<dt>Right name · sha256</dt><dd>__RIGHT_NAME__ · <code>__RIGHT_SHA__</code></dd>
<dt>Direction</dt><dd><span class="badge __DIRECTION_CSS__">__DIRECTION__</span> · drift __DRIFT__ · metadata __METADATA_FLAG__</dd>
<dt>Generated</dt><dd>__GENERATED__</dd>
</dl></section>
<section><h2>Document metadata</h2>
<table><thead><tr><th>Field</th><th>Left</th><th>Right</th><th>Status</th></tr></thead><tbody>__METADATA_ROWS__</tbody></table></section>
<section><h2>Waiver changes</h2>
<div class="toolbar"><select id="f-action"><option value="">All actions</option><option value="added">Added</option><option value="removed">Removed</option><option value="changed">Changed</option></select><select id="f-direction"><option value="">All directions</option><option value="looser">Looser</option><option value="tighter">Tighter</option><option value="neutral">Neutral</option></select><input id="f-search" placeholder="Search pattern, owner, reason, expires"></div>
<table><thead><tr><th>Action</th><th>Pattern</th><th>Direction</th><th>Changed fields</th><th>Left</th><th>Right</th></tr></thead><tbody id="waiver-rows">__WAIVER_ROWS__</tbody></table></section>
<section><h2>Cap changes</h2>
<table><thead><tr><th>Field</th><th>Scope</th><th>Left</th><th>Right</th><th>Change</th><th>Direction</th></tr></thead><tbody>__CAP_ROWS__</tbody></table></section>
<section><h2>Requirement changes</h2>
<table><thead><tr><th>Kind</th><th>Value</th><th>Change</th><th>Direction</th></tr></thead><tbody>__REQ_ROWS__</tbody></table></section>
<p class="foot">Direction semantics: adding a waiver, extending its expiry, raising a cap, or removing a required item is <b>looser</b>; removing/shortening a waiver, lowering or adding a cap, or adding a required item is <b>tighter</b>. Owner/reason edits are <b>neutral</b>. Metadata (name/description) changes alone do not count as governance drift.</p>
</main>
<script>
const rows=[...document.querySelectorAll('#waiver-rows tr[data-action]')];
function apply(){const a=document.getElementById('f-action').value,d=document.getElementById('f-direction').value,q=document.getElementById('f-search').value.toLowerCase();
for(const r of rows){const ok=(!a||r.dataset.action===a)&&(!d||r.dataset.direction===d)&&(!q||r.textContent.toLowerCase().includes(q));r.classList.toggle('hidden',!ok);}}
for(const id of ['f-action','f-direction','f-search'])document.getElementById(id).addEventListener('input',apply);
</script></body></html>"""
    replacements = {
        "__VER__": _e(str(result.get("version"))),
        "__GENERATED__": _e(str(result.get("generated_at"))),
        "__LEFT_LABEL__": _e(left["label"]),
        "__RIGHT_LABEL__": _e(right["label"]),
        "__LEFT_PATH__": _e(left["path"]),
        "__RIGHT_PATH__": _e(right["path"]),
        "__LEFT_NAME__": _e(left["name"]),
        "__RIGHT_NAME__": _e(right["name"]),
        "__LEFT_SHA__": _e(left["sha256"]),
        "__RIGHT_SHA__": _e(right["sha256"]),
        "__VERDICT__": _e(s["verdict"]),
        "__VERDICT_CSS__": verdict_css,
        "__LOOSER__": str(s["looser_changes"]),
        "__TIGHTER__": str(s["tighter_changes"]),
        "__TOTAL__": str(s["total_changes"]),
        "__WAIVER_DELTA__": "%d / %d / %d" % (
            s["waivers_added"], s["waivers_removed"], s["waivers_changed"]),
        "__CAPS__": str(s["cap_changes"]),
        "__DIRECTION__": _e(s["direction"]),
        "__DIRECTION_CSS__": _DIRECTION_CSS.get(s["direction"], "muted"),
        "__DRIFT__": "yes" if s["drift"] else "no",
        "__METADATA_FLAG__": "changed" if s["metadata_changed"] else "unchanged",
        "__METADATA_ROWS__": "".join(metadata_rows),
        "__WAIVER_ROWS__": waiver_body,
        "__CAP_ROWS__": cap_body,
        "__REQ_ROWS__": req_body,
    }
    return re.sub(r"__[A-Z0-9_]+__", lambda m: replacements.get(m.group(0), m.group(0)), template)


def render_policy_diff(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        return _render_markdown(result)
    if fmt == "html":
        return _render_html(result)
    if fmt == "text":
        return _render_text(result)
    if fmt == "sarif":
        return render_policy_diff_sarif(result)
    if fmt == "junit":
        return render_policy_diff_junit(result)
    raise ValueError("unknown policy-diff format: %r" % fmt)


def write_policy_diff(result, out_dir, force=False):
    """Write policy-diff.json/.md/.html/.sarif/.junit.xml atomically into out_dir."""
    if os.path.exists(out_dir):
        if not os.path.isdir(out_dir):
            raise ValueError("policy-diff output path exists and is not a directory: %s" % out_dir)
        if os.listdir(out_dir) and not force:
            raise ValueError(
                "policy-diff output directory is not empty: %s (use --force to overwrite)" % out_dir)
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "json": os.path.join(out_dir, "policy-diff.json"),
        "md": os.path.join(out_dir, "policy-diff.md"),
        "html": os.path.join(out_dir, "policy-diff.html"),
        "sarif": os.path.join(out_dir, "policy-diff.sarif"),
        "junit": os.path.join(out_dir, "policy-diff.junit.xml"),
    }
    _write_text_atomic(paths["json"], render_policy_diff(result, "json"))
    _write_text_atomic(paths["md"], render_policy_diff(result, "md"))
    _write_text_atomic(paths["html"], render_policy_diff(result, "html"))
    _write_text_atomic(paths["sarif"], render_policy_diff(result, "sarif"))
    _write_text_atomic(paths["junit"], render_policy_diff(result, "junit"))
    return paths


def policy_diff_exit_code(result, fail_on_drift=False, fail_on_looser=False):
    """Return 1 when the requested drift gates fail, else 0."""
    s = result["summary"]
    if fail_on_looser and s["looser_changes"] > 0:
        return EXIT_GATE_FAILED
    if fail_on_drift and s["drift"]:
        return EXIT_GATE_FAILED
    return EXIT_OK