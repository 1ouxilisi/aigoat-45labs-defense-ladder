"""Offline semantic audit for verified evidence bundles.

``verify-bundle`` proves that a ZIP has not changed since it was built.  This
module goes one step further: it reads the already-verified payload and checks
that the report, summary counters, checkpoint, SARIF/JUnit renderings, policy
snapshot and baseline gate inside the bundle agree with each other.

The audit never executes lab code and never calls a target.  Results are
structured JSON with explicit PASS/FAIL checks and can be rendered as text,
Markdown or a self-contained HTML page.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile

from . import __version__
from .bundle import verify_bundle
from .gate import gate_violations
from .models import ALL_STATUSES, BLOCKED, ERROR, EXIT_GATE_FAILED, EXIT_OK, LEVEL_INDEPENDENT, SKIPPED, SURFACES, VULNERABLE
from .policy import validate_policy
from .runner import summarize

MAX_MEMBER_BYTES = 32 * 1024 * 1024


def _now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _e(value):
    return html.escape(str(value), quote=True)


def _md(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def _write_text_atomic(path, text):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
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


def _add_check(checks, check_id, title, problems, ok_message):
    unique = []
    for item in problems:
        if item not in unique:
            unique.append(item)
    if unique:
        message = unique[0] if len(unique) == 1 else "%s (+%d more)" % (unique[0], len(unique) - 1)
    else:
        message = ok_message
    checks.append({
        "id": check_id,
        "title": title,
        "status": "FAIL" if unique else "PASS",
        "message": message,
        "details": unique,
    })


def _read_bytes(zf, name):
    info = zf.getinfo(name)
    if info.file_size > MAX_MEMBER_BYTES:
        raise ValueError("member %s is too large (%d bytes)" % (name, info.file_size))
    return zf.read(name)


def _read_json_member(zf, name):
    raw = _read_bytes(zf, name)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("invalid JSON in %s: %s" % (name, exc))


def _read_xml_member(zf, name):
    raw = _read_bytes(zf, name)
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError("invalid XML in %s: %s" % (name, exc))


def _validate_scan_sarif(zf, prefix, version, expected_results):
    problems = []
    name = prefix + ".sarif"
    try:
        sarif = _read_json_member(zf, name)
    except ValueError as exc:
        return [str(exc)]
    if not isinstance(sarif, dict):
        return ["%s is not a JSON object" % name]
    if sarif.get("version") != "2.1.0":
        problems.append("%s version is %r, expected '2.1.0'" % (name, sarif.get("version")))
    runs = sarif.get("runs")
    if not isinstance(runs, list) or len(runs) != 1:
        problems.append("%s must contain exactly one run" % name)
        return problems
    run = runs[0] if isinstance(runs[0], dict) else {}
    driver = ((run.get("tool") or {}).get("driver") or {}) if isinstance(run.get("tool"), dict) else {}
    if not isinstance(driver, dict):
        driver = {}
    if driver.get("name") != "aigoat-ladder":
        problems.append("%s driver name is %r, expected 'aigoat-ladder'" % (name, driver.get("name")))
    if driver.get("version") != version:
        problems.append("%s driver version %r differs from scan version %r" % (
            name, driver.get("version"), version))
    results = run.get("results")
    if not isinstance(results, list):
        problems.append("%s has no results array" % name)
    elif len(results) != expected_results:
        problems.append("%s results=%d, expected %d (VULNERABLE+ERROR)" % (
            name, len(results), expected_results))
    return problems


def _validate_junit(zf, name, suite_name, expected, problems):
    """Validate a JUnit XML file against expected tests/failures/errors/skipped."""
    try:
        root = _read_xml_member(zf, name)
    except ValueError as exc:
        problems.append(str(exc))
        return
    if root.tag != "testsuite":
        problems.append("%s root element is %r, expected 'testsuite'" % (name, root.tag))
        return
    if root.attrib.get("name") != suite_name:
        problems.append("%s testsuite name is %r, expected %r" % (
            name, root.attrib.get("name"), suite_name))
    for key in ("tests", "failures", "errors", "skipped"):
        want = expected[key]
        got_raw = root.attrib.get(key)
        try:
            got = int(got_raw)
        except (TypeError, ValueError):
            problems.append("%s has non-integer %s=%r" % (name, key, got_raw))
            continue
        if got != want:
            problems.append("%s %s=%d, expected %d" % (name, key, got, want))


def _brief_scan(scan, base_url):
    summary = scan.get("summary") if isinstance(scan.get("summary"), dict) else {}
    counts = summary.get("counts") if isinstance(summary.get("counts"), dict) else {}
    return {
        "version": scan.get("version"),
        "target": base_url,
        "tasks": summary.get("total"),
        "counts": {key: counts.get(key, 0) for key in ALL_STATUSES},
    }


def audit_evidence_bundle(bundle_path, expected_sha256=None):
    """Verify and semantically audit one evidence bundle.

    Raises ``ValueError`` for a missing bundle or malformed ``expected_sha256``.
    A bundle that fails cryptographic verification is returned as a structured
    FAIL result (exit code 1) so the failure is captured in reports.
    """
    bundle_path = os.fspath(bundle_path)
    if not os.path.isfile(bundle_path):
        raise ValueError("bundle file not found: %s" % bundle_path)
    verify_result = verify_bundle(bundle_path, expected_sha256=expected_sha256)
    result = {
        "tool": "aigoat-ladder",
        "version": __version__,
        "audit_format": 1,
        "generated_at": _now_utc(),
        "bundle": verify_result.get("bundle") or os.path.realpath(bundle_path),
        "bundle_bytes": os.path.getsize(bundle_path),
        "sha256": verify_result.get("sha256"),
        "expected_sha256": verify_result.get("expected_sha256"),
        "bundle_format": verify_result.get("bundle_format"),
        "bundle_version": verify_result.get("bundle_version"),
        "file_count": verify_result.get("file_count"),
        "total_bytes": verify_result.get("total_bytes"),
        "verdict": "FAIL",
        "passed": False,
        "summary": {"checks": 0, "passed": 0, "failed": 0},
        "scan": {},
        "checks": [],
    }
    checks = []

    verified = bool(verify_result.get("ok"))
    _add_check(
        checks, "bundle_integrity", "Bundle cryptographic integrity",
        [] if verified else (verify_result.get("errors") or ["bundle verification failed"]),
        "archive SHA256, manifest, SHA256SUMS and every payload entry verified")

    def finalize():
        passed = sum(1 for c in checks if c["status"] == "PASS")
        failed = len(checks) - passed
        result["checks"] = checks
        result["summary"] = {"checks": len(checks), "passed": passed, "failed": failed}
        result["passed"] = failed == 0
        result["verdict"] = "PASS" if failed == 0 else "FAIL"
        return result

    if not verified:
        return finalize()

    with zipfile.ZipFile(result["bundle"], "r") as zf:
        names = set(zf.namelist())

        # 2. Structural scan report checks.
        scan_problems = []
        scan = None
        if "scan/scan.json" not in names:
            scan_problems.append("scan/scan.json is missing from the bundle")
        else:
            try:
                scan = _read_json_member(zf, "scan/scan.json")
            except ValueError as exc:
                scan_problems.append(str(exc))
            if not isinstance(scan, dict):
                scan_problems.append("scan/scan.json must contain a JSON object")
                scan = None
        if scan is not None:
            if scan.get("tool") != "aigoat-ladder":
                scan_problems.append("scan.json tool is %r, expected 'aigoat-ladder'" % scan.get("tool"))
            if str(scan.get("schema_version")) != "1":
                scan_problems.append("scan.json schema_version is %r, expected 1" % scan.get("schema_version"))
            if not isinstance(scan.get("version"), str) or not scan.get("version"):
                scan_problems.append("scan.json version is missing")
            if scan.get("dry_run"):
                scan_problems.append("scan.json is a dry-run report; evidence bundles must be live scans")
            if not isinstance(scan.get("results"), list) or not scan.get("results"):
                scan_problems.append("scan.json results must be a non-empty array")
            if not isinstance(scan.get("summary"), dict):
                scan_problems.append("scan.json summary must be an object")
            target = scan.get("target") if isinstance(scan.get("target"), dict) else {}
            if not isinstance(target.get("base_url"), str) or not target.get("base_url"):
                scan_problems.append("scan.json target.base_url is missing")
        base_url = ((scan or {}).get("target") or {}).get("base_url") if isinstance(scan, dict) else None
        _add_check(
            checks, "scan_report", "Scan report structure and tool version", scan_problems,
            "tool=aigoat-ladder schema=1 scan_version=%s bundle_version=%s live scan target=%s" % (
                scan.get("version") if isinstance(scan, dict) else None,
                verify_result.get("bundle_version"), base_url))
        if scan_problems:
            return finalize()

        result["scan"] = _brief_scan(scan, base_url)
        results = scan["results"]
        summary = scan["summary"]
        counts = summary.get("counts") if isinstance(summary.get("counts"), dict) else {}
        total_tasks = summary.get("total")

        # 3. Recompute summary counters from raw results.
        summary_problems = []
        seen = set()
        for idx, row in enumerate(results):
            if not isinstance(row, dict):
                summary_problems.append("results[%d] is not an object" % idx)
                continue
            key = row.get("key")
            if not isinstance(key, str) or not key:
                summary_problems.append("results[%d] has no task key" % idx)
            elif key in seen:
                summary_problems.append("duplicate task key in results: %s" % key)
            else:
                seen.add(key)
            if row.get("status") not in ALL_STATUSES:
                summary_problems.append("invalid status %r for %s" % (row.get("status"), key))
            if row.get("surface") not in SURFACES:
                summary_problems.append("unknown surface %r for %s" % (row.get("surface"), key))
            try:
                level = int(row.get("level"))
            except (TypeError, ValueError):
                level = None
            if level not in (1, 2):
                summary_problems.append("invalid level %r for %s" % (row.get("level"), key))
        if not summary_problems:
            computed = summarize(results)
            if computed != summary:
                for field in ("total", "counts", "by_surface", "by_level"):
                    if computed.get(field) != summary.get(field):
                        summary_problems.append(
                            "summary.%s does not match values recomputed from results" % field)
        _add_check(
            checks, "scan_summary", "Summary counters recomputed from results", summary_problems,
            "total=%s V=%s B=%s LI=%s E=%s SK=%s; counts, by_surface and by_level match results" % (
                summary.get("total"), counts.get(VULNERABLE, 0), counts.get(BLOCKED, 0),
                counts.get(LEVEL_INDEPENDENT, 0), counts.get(ERROR, 0), counts.get(SKIPPED, 0)))

        # 4. Checkpoint alignment.
        checkpoint_problems = []
        if "scan/checkpoint.json" not in names:
            checkpoint_problems.append("scan/checkpoint.json is missing from the bundle")
        else:
            try:
                checkpoint = _read_json_member(zf, "scan/checkpoint.json")
                if not isinstance(checkpoint, dict):
                    checkpoint_problems.append("checkpoint.json must contain a JSON object")
                else:
                    if checkpoint.get("target") != base_url:
                        checkpoint_problems.append(
                            "checkpoint target %r differs from scan target %r" % (
                                checkpoint.get("target"), base_url))
                    ck_results = checkpoint.get("results")
                    if not isinstance(ck_results, dict):
                        checkpoint_problems.append("checkpoint.json results must be an object keyed by task")
                    else:
                        ck_keys, scan_keys = set(ck_results), set(seen)
                        if ck_keys != scan_keys:
                            checkpoint_problems.append(
                                "checkpoint task keys differ from scan results (missing=%d extra=%d)" % (
                                    len(scan_keys - ck_keys), len(ck_keys - scan_keys)))
            except ValueError as exc:
                checkpoint_problems.append(str(exc))
        _add_check(
            checks, "checkpoint", "Checkpoint target and task coverage", checkpoint_problems,
            "checkpoint target matches scan target and all %d task keys align" % len(seen))

        # 5. Markdown / HTML / SARIF / JUnit companion artifacts.
        artifact_problems = []
        for name in ("scan/scan.md", "scan/scan.html"):
            if name not in names:
                artifact_problems.append("%s is missing from the bundle" % name)
            elif zf.getinfo(name).file_size == 0:
                artifact_problems.append("%s is empty" % name)
        expected_sarif_results = int(counts.get(VULNERABLE, 0)) + int(counts.get(ERROR, 0))
        if "scan/scan.sarif" not in names:
            artifact_problems.append("scan/scan.sarif is missing from the bundle")
        else:
            artifact_problems.extend(_validate_scan_sarif(
                zf, "scan/scan", scan.get("version"), expected_sarif_results))
        if "scan/scan.junit.xml" not in names:
            artifact_problems.append("scan/scan.junit.xml is missing from the bundle")
        else:
            _validate_junit(zf, "scan/scan.junit.xml", "aigoat-ladder", {
                "tests": int(total_tasks or 0),
                "failures": int(counts.get(VULNERABLE, 0)),
                "errors": int(counts.get(ERROR, 0)),
                "skipped": int(counts.get(SKIPPED, 0)),
            }, artifact_problems)
        _add_check(
            checks, "report_artifacts", "Markdown, HTML, SARIF and JUnit consistency", artifact_problems,
            "SARIF results=%d (V+E) and JUnit tests=%s failures=%s errors=%s skipped=%s match scan summary" % (
                expected_sarif_results, total_tasks, counts.get(VULNERABLE, 0),
                counts.get(ERROR, 0), counts.get(SKIPPED, 0)))

        # 6. Policy input, scan policy block and policy report consistency.
        policy_problems = []
        policy_block = scan.get("policy") if "policy" in scan and scan.get("policy") is not None else None
        has_policy_header = policy_block is not None
        policy_prefix = [n for n in names if n.startswith("scan/policy/")]
        has_policy_dir = bool(policy_prefix)
        has_policy_input = "inputs/policy.json" in names
        if not has_policy_header:
            if has_policy_dir or has_policy_input:
                policy_problems.append(
                    "policy artifacts exist in bundle but scan.json has no policy block")
            policy_ok_message = "no policy gate recorded; no policy artifacts present"
            result["scan"]["policy"] = {"present": False}
        else:
            required_policy = [
                "inputs/policy.json", "scan/policy/policy.json", "scan/policy/policy.md",
                "scan/policy/policy.html", "scan/policy/policy.sarif", "scan/policy/policy.junit.xml",
            ]
            missing_policy = [n for n in required_policy if n not in names]
            for n in missing_policy:
                policy_problems.append("%s is missing from the bundle" % n)
            policy_report = None
            if "scan/policy/policy.json" in names:
                try:
                    policy_report = _read_json_member(zf, "scan/policy/policy.json")
                    if not isinstance(policy_report, dict):
                        policy_problems.append("scan/policy/policy.json must contain a JSON object")
                        policy_report = None
                except ValueError as exc:
                    policy_problems.append(str(exc))
            if not isinstance(policy_block, dict):
                policy_problems.append("scan.json policy block must be an object")
                policy_block = {}
            if "inputs/policy.json" in names:
                try:
                    policy_input_raw = _read_bytes(zf, "inputs/policy.json")
                    policy_input = json.loads(policy_input_raw.decode("utf-8"))
                    input_sha = hashlib.sha256(policy_input_raw).hexdigest()
                    if input_sha != policy_block.get("policy_sha256"):
                        policy_problems.append(
                            "inputs/policy.json sha256 %s differs from scan.json policy.policy_sha256 %s" % (
                                input_sha[:16], str(policy_block.get("policy_sha256"))[:16]))
                    if policy_report is not None and input_sha != policy_report.get("policy_sha256"):
                        policy_problems.append(
                            "inputs/policy.json sha256 %s differs from policy.json policy_sha256 %s" % (
                                input_sha[:16], str(policy_report.get("policy_sha256"))[:16]))
                    try:
                        normalized = validate_policy(policy_input)
                    except ValueError as exc:
                        policy_problems.append("inputs/policy.json is not a valid policy: %s" % exc)
                    else:
                        if policy_report is not None and normalized != policy_report.get("policy"):
                            policy_problems.append(
                                "inputs/policy.json normalized policy differs from scan/policy/policy.json policy snapshot")
                except (ValueError, UnicodeDecodeError) as exc:
                    policy_problems.append("invalid inputs/policy.json: %s" % exc)
            if policy_report is not None:
                for field in ("name", "passed", "verdict", "summary", "violations"):
                    if policy_block.get(field) != policy_report.get(field):
                        policy_problems.append(
                            "scan.json policy.%s differs from policy.json %s" % (field, field))
                if policy_report.get("counts") != counts:
                    policy_problems.append(
                        "policy.json counts differ from scan summary counts")
                report_meta = policy_report.get("report") if isinstance(policy_report.get("report"), dict) else {}
                if report_meta.get("version") != scan.get("version"):
                    policy_problems.append(
                        "policy.json report.version %r differs from scan version %r" % (
                            report_meta.get("version"), scan.get("version")))
                if report_meta.get("target_base_url") != base_url:
                    policy_problems.append(
                        "policy.json report.target_base_url %r differs from scan target %r" % (
                            report_meta.get("target_base_url"), base_url))
                violations = policy_report.get("violations")
                violation_count = len(violations) if isinstance(violations, list) else 0
                if "scan/policy/policy.sarif" in names:
                    policy_problems.extend(_validate_scan_sarif(
                        zf, "scan/policy/policy", scan.get("version"), violation_count))
                if "scan/policy/policy.junit.xml" in names:
                    if violation_count > 0:
                        expected_junit = {"tests": violation_count, "failures": violation_count,
                                          "errors": 0, "skipped": 0}
                    else:
                        expected_junit = {"tests": 1, "failures": 0, "errors": 0, "skipped": 0}
                    _validate_junit(zf, "scan/policy/policy.junit.xml", "aigoat-ladder.policy",
                                    expected_junit, policy_problems)
            name = policy_block.get("name", policy_report.get("name") if policy_report else None)
            verdict = policy_block.get("verdict", policy_report.get("verdict") if policy_report else None)
            violations = policy_block.get("violations")
            if not isinstance(violations, list) and policy_report is not None:
                violations = policy_report.get("violations")
            violation_count = len(violations) if isinstance(violations, list) else 0
            result["scan"]["policy"] = {
                "present": True, "name": name, "verdict": verdict,
                "violations": violation_count,
            }
            policy_ok_message = "input sha256, normalized policy, verdict, violations and SARIF/JUnit align (name=%s verdict=%s violations=%d)" % (
                name, verdict, violation_count)
        _add_check(
            checks, "policy_integrity", "Policy input, snapshot and report consistency",
            policy_problems, policy_ok_message)

        # 7. Baseline gate and regression file consistency.
        baseline_problems = []
        gate = scan.get("gate") if "gate" in scan and scan.get("gate") is not None else None
        has_gate = gate is not None
        has_regression = "scan/regression.json" in names
        has_baseline_input = "inputs/baseline.json" in names
        gate_pack_prefix = [n for n in names if n.startswith("scan/regression/")]
        if not has_gate:
            if has_regression or has_baseline_input or gate_pack_prefix:
                baseline_problems.append(
                    "baseline/regression artifacts exist in bundle but scan.json has no gate block")
            baseline_ok_message = "no baseline gate recorded; no baseline artifacts present"
            result["scan"]["baseline"] = {"present": False}
        else:
            if not has_regression:
                baseline_problems.append("scan/regression.json is missing from the bundle")
            if not has_baseline_input:
                baseline_problems.append("inputs/baseline.json is missing from the bundle")
            if has_regression:
                try:
                    regression = _read_json_member(zf, "scan/regression.json")
                    if regression != gate:
                        baseline_problems.append(
                            "scan.json gate block differs from scan/regression.json")
                except ValueError as exc:
                    baseline_problems.append(str(exc))
            if isinstance(gate, dict) and "report" in gate:
                required_gate = [
                    "scan/regression/regression.json", "scan/regression/regression.md",
                    "scan/regression/regression.html", "scan/regression/regression.sarif",
                    "scan/regression/regression.junit.xml",
                ]
                for n in required_gate:
                    if n not in names:
                        baseline_problems.append("%s is missing from the bundle" % n)
                if "scan/regression/regression.json" in names:
                    try:
                        gate_report = _read_json_member(zf, "scan/regression/regression.json")
                        if gate_report != gate:
                            baseline_problems.append(
                                "scan/regression/regression.json differs from scan.json gate block")
                    except ValueError as exc:
                        baseline_problems.append(str(exc))
                for n in ("scan/regression/regression.md", "scan/regression/regression.html"):
                    if n in names and zf.getinfo(n).file_size == 0:
                        baseline_problems.append("%s is empty" % n)
                if "scan/regression/regression.sarif" in names:
                    baseline_problems.extend(_validate_scan_sarif(
                        zf, "scan/regression/regression", gate.get("version") or scan.get("version"),
                        len(gate_violations(gate))))
                if "scan/regression/regression.junit.xml" in names:
                    gate_viols = gate_violations(gate)
                    if gate_viols:
                        expected_gate_junit = {
                            "tests": len(gate_viols), "failures": len(gate_viols),
                            "errors": 0, "skipped": 0,
                        }
                    elif gate.get("passed"):
                        expected_gate_junit = {
                            "tests": 1, "failures": 0, "errors": 0, "skipped": 0,
                        }
                    else:
                        expected_gate_junit = {
                            "tests": 1, "failures": 1, "errors": 0, "skipped": 0,
                        }
                    _validate_junit(zf, "scan/regression/regression.junit.xml",
                                    "aigoat-ladder.regression", expected_gate_junit, baseline_problems)
            if has_baseline_input:
                try:
                    baseline = _read_json_member(zf, "inputs/baseline.json")
                    if not isinstance(baseline, dict) or "results" not in baseline:
                        baseline_problems.append(
                            "inputs/baseline.json must be a baseline object or scan report with results")
                    elif baseline.get("dry_run"):
                        baseline_problems.append("inputs/baseline.json is a dry-run report")
                    elif not isinstance(baseline.get("results"), (dict, list)):
                        baseline_problems.append("inputs/baseline.json results must be an object or array")
                except ValueError as exc:
                    baseline_problems.append(str(exc))
            if not isinstance(gate, dict):
                baseline_problems.append("scan.json gate block must be an object")
                gate = {}
            recheck = gate.get("recheck") if isinstance(gate.get("recheck"), dict) else None
            result["scan"]["baseline"] = {
                "present": True,
                "passed": bool(gate.get("passed")),
                "initial_passed": bool(gate.get("initial_passed", gate.get("passed"))),
                "regressions": len(gate.get("regressions") or []),
                "missing": len(gate.get("missing") or []),
                "rechecked": bool(recheck),
            }
            pack_suffix = ", and gate report pack aligns" if isinstance(gate, dict) and "report" in gate else ""
            baseline_ok_message = "gate block equals regression.json and baseline input is valid%s (passed=%s regressions=%d)" % (
                pack_suffix, "yes" if gate.get("passed") else "no", len(gate.get("regressions") or []))
        _add_check(
            checks, "baseline_integrity", "Baseline input and regression gate consistency",
            baseline_problems, baseline_ok_message)

    return finalize()


def audit_exit_code(result):
    return EXIT_OK if result.get("passed") else EXIT_GATE_FAILED


def _render_text(result):
    s = result["summary"]
    lines = [
        "audit-bundle: %s" % result["bundle"],
        "verdict: %s (checks=%d passed=%d failed=%d)" % (
            result["verdict"], s["checks"], s["passed"], s["failed"]),
        "sha256: %s" % result["sha256"],
        "bundle: version=%s files=%s payload_bytes=%s archive_bytes=%s" % (
            result.get("bundle_version"), result.get("file_count", "?"),
            result.get("total_bytes", "?"), result.get("bundle_bytes")),
    ]
    scan = result.get("scan") or {}
    if scan:
        c = scan.get("counts") or {}
        lines.append("scan: version=%s tasks=%s V=%s B=%s LI=%s E=%s SK=%s target=%s" % (
            scan.get("version"), scan.get("tasks"), c.get(VULNERABLE, 0), c.get(BLOCKED, 0),
            c.get(LEVEL_INDEPENDENT, 0), c.get(ERROR, 0), c.get(SKIPPED, 0), scan.get("target")))
        policy = scan.get("policy") or {}
        if policy.get("present"):
            lines.append("policy: name=%s verdict=%s violations=%d" % (
                policy.get("name"), policy.get("verdict"), policy.get("violations", 0)))
        baseline = scan.get("baseline") or {}
        if baseline.get("present"):
            lines.append("baseline: passed=%s regressions=%d missing=%d rechecked=%s" % (
                "yes" if baseline.get("passed") else "no", baseline.get("regressions", 0),
                baseline.get("missing", 0), "yes" if baseline.get("rechecked") else "no"))
    lines.append("checks:")
    for check in result["checks"]:
        lines.append("  [%s] %s — %s" % (check["status"], check["id"], check["message"]))
        for detail in check.get("details") or []:
            lines.append("      - %s" % detail)
    return "\n".join(lines) + "\n"


def _render_markdown(result):
    s = result["summary"]
    scan = result.get("scan") or {}
    lines = [
        "# AIGoat Evidence Bundle Audit",
        "",
        "**Verdict: %s** — %d/%d checks passed · generated %s" % (
            result["verdict"], s["passed"], s["checks"], result.get("generated_at")),
        "",
        "| Field | Value |",
        "| --- | --- |",
        "| Bundle | `%s` |" % _md(result["bundle"]),
        "| SHA256 | `%s` |" % result["sha256"],
        "| Bundle version | %s |" % _md(result.get("bundle_version")),
        "| Archive bytes | %s |" % result.get("bundle_bytes"),
        "| Scan tasks | %s |" % scan.get("tasks", "—"),
        "| Scan target | %s |" % _md(scan.get("target") or "—"),
        "",
    ]
    if scan:
        c = scan.get("counts") or {}
        lines += [
            "## Scan summary",
            "",
            "| VULNERABLE | BLOCKED | LEVEL_INDEPENDENT | ERROR | SKIPPED |",
            "| ---: | ---: | ---: | ---: | ---: |",
            "| %d | %d | %d | %d | %d |" % (
                c.get(VULNERABLE, 0), c.get(BLOCKED, 0), c.get(LEVEL_INDEPENDENT, 0),
                c.get(ERROR, 0), c.get(SKIPPED, 0)),
            "",
        ]
    lines += [
        "## Checks",
        "",
        "| Check | Status | Result |",
        "| --- | --- | --- |",
    ]
    for check in result["checks"]:
        lines.append("| `%s` | **%s** | %s |" % (
            check["id"], check["status"], _md(check["message"])))
    lines += [
        "",
        "> `PASS` requires cryptographic bundle verification plus agreement between "
        "`scan.json`, recomputed summary counters, checkpoint task keys, SARIF/JUnit "
        "artifact counts, bundled policy input/snapshot and baseline gate files.",
        "",
    ]
    return "\n".join(lines)


def _render_html(result):
    s = result["summary"]
    scan = result.get("scan") or {}
    verdict_css = "good" if result["verdict"] == "PASS" else "bad"
    rows = []
    for check in result["checks"]:
        badge = "bad" if check["status"] == "FAIL" else "good"
        details = ""
        if check.get("details"):
            details = "<ul>" + "".join("<li>%s</li>" % _e(d) for d in check["details"]) + "</ul>"
        rows.append(
            '<tr><td><code>%s</code></td><td>%s</td><td><span class="badge %s">%s</span></td>'
            '<td>%s%s</td></tr>' % (
                _e(check["id"]), _e(check["title"]), badge, _e(check["status"]),
                _e(check["message"]), details))
    rows_html = "".join(rows)
    counts = scan.get("counts") or {}
    policy = scan.get("policy") or {}
    baseline = scan.get("baseline") or {}
    policy_text = "not recorded"
    if policy.get("present"):
        policy_text = "%s · %s · violations=%d" % (
            policy.get("name"), policy.get("verdict"), policy.get("violations", 0))
    baseline_text = "not recorded"
    if baseline.get("present"):
        baseline_text = "passed=%s · regressions=%d · rechecked=%s" % (
            "yes" if baseline.get("passed") else "no", baseline.get("regressions", 0),
            "yes" if baseline.get("rechecked") else "no")

    template = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AIGoat Evidence Bundle Audit</title>
<style>
:root{--bg:#f5f7fa;--card:#fff;--ink:#17212b;--muted:#64707d;--line:#dbe2ea;--bad:#b42318;--good:#16794a;--warn:#a15c00;--blue:#0b63c5}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#0f1c2e;color:#fff;padding:26px 32px}header h1{margin:0 0 6px;font-size:24px}header .sub{color:#b9c7d8;font-size:13px}
main{max-width:1360px;margin:0 auto;padding:22px 24px 48px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}.card .n{font-size:24px;font-weight:700}.card .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.card.bad .n{color:var(--bad)}.card.good .n{color:var(--good)}.card.warn .n{color:var(--warn)}.card.neutral .n{color:#39516f}.card.blue .n{color:var(--blue)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:18px}h2{margin:0 0 12px;font-size:16px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:8px 9px;text-align:left;vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em}
.badge{display:inline-block;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:700;white-space:nowrap}.badge.bad{background:#fee4e2;color:var(--bad)}.badge.good{background:#dcfae6;color:var(--good)}.badge.neutral{background:#e8eef6;color:#39516f}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px;overflow-wrap:anywhere}.meta{display:grid;grid-template-columns:max-content 1fr;gap:5px 14px;margin:0}.meta dt{color:var(--muted)}.meta dd{margin:0;overflow-wrap:anywhere}
ul{margin:6px 0 0;padding-left:18px}.foot{color:var(--muted);font-size:12px;margin-top:10px}
</style></head><body>
<header><h1>AIGoat Evidence Bundle Audit</h1><div class="sub">aigoat-ladder v__VER__ · audited __GENERATED__</div></header>
<main>
<div class="cards">
<div class="card __VERDICT_CSS__"><div class="n">__VERDICT__</div><div class="l">Verdict</div></div>
<div class="card good"><div class="n">__CHECKS_PASSED__</div><div class="l">Checks passed</div></div>
<div class="card bad"><div class="n">__CHECKS_FAILED__</div><div class="l">Checks failed</div></div>
<div class="card blue"><div class="n">__TASKS__</div><div class="l">Scan tasks</div></div>
<div class="card warn"><div class="n">__VULNERABLE__</div><div class="l">Vulnerable</div></div>
<div class="card good"><div class="n">__BLOCKED__</div><div class="l">Blocked</div></div>
<div class="card neutral"><div class="n">__ERROR__</div><div class="l">Errors</div></div>
</div>
<section><h2>Bundle and scan metadata</h2><dl class="meta">
<dt>Bundle</dt><dd><code>__BUNDLE__</code></dd>
<dt>SHA256</dt><dd><code>__SHA256__</code></dd>
<dt>Bundle version · archive bytes</dt><dd>__BUNDLE_VERSION__ · __BUNDLE_BYTES__ bytes</dd>
<dt>Scan target</dt><dd>__TARGET__</dd>
<dt>Policy gate</dt><dd>__POLICY__</dd>
<dt>Baseline gate</dt><dd>__BASELINE__</dd>
<dt>Generated</dt><dd>__GENERATED__</dd>
</dl></section>
<section><h2>Audit checks</h2>
<table><thead><tr><th>Check</th><th>Scope</th><th>Status</th><th>Result</th></tr></thead><tbody>__CHECK_ROWS__</tbody></table></section>
<p class="foot">PASS requires cryptographic bundle verification plus cross-file agreement between scan.json, recomputed summary counters, checkpoint task keys, SARIF/JUnit artifacts, bundled policy input/snapshot and baseline gate files. The audit is fully offline.</p>
</main></body></html>"""
    replacements = {
        "__VER__": _e(__version__),
        "__GENERATED__": _e(result.get("generated_at")),
        "__VERDICT__": _e(result["verdict"]),
        "__VERDICT_CSS__": verdict_css,
        "__CHECKS_PASSED__": str(s["passed"]),
        "__CHECKS_FAILED__": str(s["failed"]),
        "__TASKS__": _e(scan.get("tasks", "—")),
        "__VULNERABLE__": str(counts.get(VULNERABLE, 0)),
        "__BLOCKED__": str(counts.get(BLOCKED, 0)),
        "__ERROR__": str(counts.get(ERROR, 0)),
        "__BUNDLE__": _e(result["bundle"]),
        "__SHA256__": _e(result["sha256"]),
        "__BUNDLE_VERSION__": _e(result.get("bundle_version") or "—"),
        "__BUNDLE_BYTES__": str(result.get("bundle_bytes")),
        "__TARGET__": _e(scan.get("target") or "—"),
        "__POLICY__": _e(policy_text),
        "__BASELINE__": _e(baseline_text),
        "__CHECK_ROWS__": rows_html,
    }
    return re.sub(r"__[A-Z0-9_]+__", lambda m: replacements.get(m.group(0), m.group(0)), template)


_AUDIT_SARIF_RULES = [
    ("bundle_integrity", "AIGOAT-AUDIT-BUNDLE-INTEGRITY",
     "AuditBundleIntegrity", "Evidence bundle cryptographic verification failed"),
    ("scan_report", "AIGOAT-AUDIT-SCAN-REPORT",
     "AuditScanReport", "Bundled scan report structure or metadata is invalid"),
    ("scan_summary", "AIGOAT-AUDIT-SCAN-SUMMARY",
     "AuditScanSummary", "Bundled scan summary counters disagree with results"),
    ("checkpoint", "AIGOAT-AUDIT-CHECKPOINT",
     "AuditCheckpoint", "Bundled checkpoint target or task coverage disagrees with scan"),
    ("report_artifacts", "AIGOAT-AUDIT-REPORT-ARTIFACTS",
     "AuditReportArtifacts", "Bundled Markdown, HTML, SARIF or JUnit artifacts are inconsistent"),
    ("policy_integrity", "AIGOAT-AUDIT-POLICY-INTEGRITY",
     "AuditPolicyIntegrity", "Bundled policy input, snapshot or report is inconsistent"),
    ("baseline_integrity", "AIGOAT-AUDIT-BASELINE-INTEGRITY",
     "AuditBaselineIntegrity", "Bundled baseline input or regression gate is inconsistent"),
]
_AUDIT_SARIF_RULE_MAP = {r[0]: (i, r[1]) for i, r in enumerate(_AUDIT_SARIF_RULES)}


def render_audit_sarif(result):
    """Render failed semantic audit checks as SARIF 2.1.0 for code scanning."""
    checks = result.get("checks") or []
    rules = []
    for check_id, rule_id, name, description in _AUDIT_SARIF_RULES:
        rules.append({
            "id": rule_id,
            "name": name,
            "shortDescription": {"text": description},
            "fullDescription": {"text": (
                "A semantic evidence-bundle audit check (%s). Only failed audit checks "
                "are emitted as SARIF results; a PASS audit produces zero results." % check_id
            )},
            "helpUri": "https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/PRODUCTION.md",
            "defaultConfiguration": {"level": "error"},
            "properties": {"tags": ["security", "aigoat", "audit-bundle", check_id]},
        })
    sarif_results = []
    bundle_label = result.get("sha256") or os.path.basename(str(result.get("bundle") or ""))
    for check in checks:
        if check.get("status") != "FAIL":
            continue
        check_id = str(check.get("id") or "unknown")
        if check_id in _AUDIT_SARIF_RULE_MAP:
            idx, rule_id = _AUDIT_SARIF_RULE_MAP[check_id]
        else:
            idx, rule_id = 0, "AIGOAT-AUDIT-UNKNOWN"
        title = str(check.get("title") or check_id)
        message = str(check.get("message") or "")
        sarif_results.append({
            "ruleId": rule_id,
            "ruleIndex": idx,
            "kind": "fail",
            "level": "error",
            "message": {"text": "audit bundle %s: %s — %s" % (bundle_label, title, message)},
            "locations": [{
                "logicalLocations": [{
                    "name": "bundle: %s" % check_id,
                    "fullyQualifiedName": "audit:%s#%s" % (bundle_label, check_id),
                    "kind": "aigoat-audit-check",
                }]
            }],
            "partialFingerprints": {"aigoatAuditFailure/v1": check_id},
            "properties": {
                "check": check_id,
                "title": title,
                "status": check.get("status"),
                "details": list(check.get("details") or []),
                "bundle": result.get("bundle") or "",
                "bundleSha256": result.get("sha256") or "",
                "expectedSha256": result.get("expected_sha256") or "",
            },
        })
    summary = result.get("summary") or {}
    scan = result.get("scan") or {}
    common_props = {
        "passed": bool(result.get("passed")),
        "verdict": result.get("verdict"),
        "summary": summary,
        "bundle": result.get("bundle") or "",
        "bundleSha256": result.get("sha256") or "",
        "expectedSha256": result.get("expected_sha256") or "",
        "bundleVersion": result.get("bundle_version") or "",
        "scanVersion": scan.get("version") or "",
        "generatedAt": result.get("generated_at") or "",
    }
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
                "properties": dict(common_props),
            }],
            "automationDetails": {"id": "aigoat-ladder/audit-bundle"},
            "properties": dict(common_props),
            "results": sarif_results,
        }],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2) + "\n"


def render_audit_junit(result):
    """Render every semantic audit check as a JUnit XML testcase."""
    checks = result.get("checks") or []
    failed = sum(1 for c in checks if c.get("status") == "FAIL")
    passed = len(checks) - failed
    suite = ET.Element("testsuite", {
        "name": "aigoat-ladder.audit-bundle",
        "tests": str(len(checks)),
        "failures": str(failed),
        "errors": "0",
        "skipped": "0",
        "time": "0.000",
        "timestamp": str(result.get("generated_at") or ""),
    })
    props = ET.SubElement(suite, "properties")
    scan = result.get("scan") or {}
    for k, v in (
        ("tool", result.get("tool")), ("version", result.get("version")),
        ("bundle", result.get("bundle")), ("bundle_sha256", result.get("sha256")),
        ("expected_sha256", result.get("expected_sha256") or ""),
        ("verdict", result.get("verdict")), ("passed", "true" if result.get("passed") else "false"),
        ("checks", len(checks)), ("passed_checks", passed), ("failed_checks", failed),
        ("bundle_version", result.get("bundle_version") or ""),
        ("scan_version", scan.get("version") or ""),
        ("generated_at", result.get("generated_at") or ""),
    ):
        ET.SubElement(props, "property", {"name": str(k), "value": str(v)})
    for check in checks:
        check_id = str(check.get("id") or "unknown")
        tc = ET.SubElement(suite, "testcase", {
            "classname": "aigoat-ladder.audit-bundle",
            "name": "audit.%s" % check_id,
            "time": "0.000",
        })
        message = str(check.get("message") or "")
        if check.get("status") == "FAIL":
            failure = ET.SubElement(tc, "failure", {
                "type": check_id,
                "message": message or str(check.get("title") or "audit check failed"),
            })
            details = [str(d) for d in (check.get("details") or [])]
            failure.text = "\n".join(details) if details else message
        else:
            ET.SubElement(tc, "system-out").text = "PASS: %s" % message
    if hasattr(ET, "indent"):
        ET.indent(suite)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n"


def render_audit(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        return _render_markdown(result)
    if fmt == "html":
        return _render_html(result)
    if fmt == "sarif":
        return render_audit_sarif(result)
    if fmt == "junit":
        return render_audit_junit(result)
    if fmt == "text":
        return _render_text(result)
    raise ValueError("unknown audit format: %r" % fmt)


def write_audit(result, out_dir, force=False):
    """Write audit-bundle JSON/MD/HTML/SARIF/JUnit artifacts atomically."""
    if os.path.exists(out_dir):
        if not os.path.isdir(out_dir):
            raise ValueError(
                "audit-bundle output path exists and is not a directory: %s" % out_dir)
        if os.listdir(out_dir) and not force:
            raise ValueError(
                "audit-bundle output directory is not empty: %s (use --force to overwrite)" % out_dir)
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "json": os.path.join(out_dir, "audit-bundle.json"),
        "md": os.path.join(out_dir, "audit-bundle.md"),
        "html": os.path.join(out_dir, "audit-bundle.html"),
        "sarif": os.path.join(out_dir, "audit-bundle.sarif"),
        "junit": os.path.join(out_dir, "audit-bundle.junit.xml"),
    }
    _write_text_atomic(paths["json"], render_audit(result, "json"))
    _write_text_atomic(paths["md"], render_audit(result, "md"))
    _write_text_atomic(paths["html"], render_audit(result, "html"))
    _write_text_atomic(paths["sarif"], render_audit(result, "sarif"))
    _write_text_atomic(paths["junit"], render_audit(result, "junit"))
    return paths
