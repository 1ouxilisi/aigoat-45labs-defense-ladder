"""Command-line interface for aigoat-ladder."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time

from . import __version__
from .audit import audit_evidence_bundle, audit_exit_code, render_audit, write_audit
from .bundle import (BundleVerificationError, build_bundle, extract_bundle, render_bundle,
                     render_extract, render_verify, verify_bundle, verify_bundle_exit_code)
from .bundle_diff import (bundle_diff_exit_code, compare_bundle_files,
                          prepare_bundle_diff_result, render_bundle_diff, write_bundle_diff)
from .catalog import CASES, select_cases
from .diff import compare_reports, diff_exit_code, load_scan_report, render_diff, write_diff
from .history import build_history, history_exit_code, render_history, write_history
from .policy import (evaluate_policy, load_policy, policy_exit_code, policy_from_report,
                     render_policy, write_policy, write_policy_snapshot)
from .policy_diff import (compare_policy_files, policy_diff_exit_code,
                          prepare_policy_diff_result, render_policy_diff, write_policy_diff)
from .gate import (baseline_from_report, compare, default_baseline_path, load_baseline,
                   prepare_gate_result, render_gate, write_baseline, write_gate)
from .http import TargetClient, TargetError
from .models import (BLOCKED, ERROR, EXIT_ERROR, EXIT_GATE_FAILED, EXIT_OK, LEVEL_INDEPENDENT, SKIPPED,
                     SURFACES, VULNERABLE)
from .reports import write_reports
from .recheck import apply_recheck, recheck_regressions
from .retest import load_source_report, render_retest, run_retest
from .runner import Settings, is_loopback_url, make_client, run_scan, summarize
from .stability import analyze_reports, load_report_entries, render_stability


def _reconfig_stdout():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _split_multi(values):
    out = []
    for v in values or []:
        for part in str(v).split(","):
            part = part.strip()
            if part:
                out.append(part)
    return out


def _load_config(path):
    if not path:
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("config file must contain a JSON object")
    return data


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _cred(env, name, default_user, default_password, cfg):
    c = (cfg.get("credentials") or {}).get(name)
    if isinstance(c, dict):
        user = c.get("username", default_user)
        pw = c.get("password", default_password)
    elif isinstance(c, (list, tuple)) and len(c) == 2:
        user, pw = c
    else:
        user, pw = default_user, default_password
    user = env.get("AIGOAT_%s_USER" % name.upper(), user)
    pw = env.get("AIGOAT_%s_PASSWORD" % name.upper(), pw)
    return str(user), str(pw)


def settings_from_args(args, env=None):
    env = os.environ if env is None else env
    cfg = _load_config(getattr(args, "config", None))
    base_url = (getattr(args, "url", None) or cfg.get("base_url")
                or env.get("AIGOAT_BASE_URL") or "http://127.0.0.1:18080")
    timeout = getattr(args, "timeout", None)
    if timeout is None:
        timeout = cfg.get("timeout", env.get("AIGOAT_TIMEOUT", 30.0))
    retries = getattr(args, "retries", None)
    if retries is None:
        retries = cfg.get("retries", env.get("AIGOAT_RETRIES", 2))
    backoff = getattr(args, "backoff", None)
    if backoff is None:
        backoff = cfg.get("backoff", env.get("AIGOAT_BACKOFF", 0.5))
    rate_limit = getattr(args, "rate_limit", None)
    if rate_limit is None:
        rate_limit = cfg.get("rate_limit", env.get("AIGOAT_RATE_LIMIT", 0.0))
    workers = getattr(args, "workers", None)
    if workers is None:
        workers = cfg.get("workers", env.get("AIGOAT_WORKERS", 1))
    allow_remote = getattr(args, "allow_remote_target", None)
    if allow_remote is None:
        allow_remote = cfg.get("allow_remote_target", env.get("AIGOAT_ALLOW_REMOTE_TARGET", False))
    allow_remote = _as_bool(allow_remote)
    s = Settings(
        base_url=str(base_url).rstrip("/"),
        timeout=float(timeout), retries=int(retries), backoff=float(backoff),
        rate_limit=float(rate_limit), workers=int(workers),
        allow_remote_target=allow_remote,
    )
    s.alice_user, s.alice_password = _cred(env, "alice", "alice", "password123", cfg)
    s.bob_user, s.bob_password = _cred(env, "bob", "bob", "password123", cfg)
    s.admin_user, s.admin_password = _cred(env, "admin", "admin", "admin123", cfg)
    if s.timeout <= 0:
        raise ValueError("timeout must be > 0")
    if s.retries < 0 or s.backoff < 0 or s.rate_limit < 0 or s.workers < 1:
        raise ValueError("retries/backoff/rate-limit must be >= 0 and workers >= 1")
    if not s.base_url.startswith(("http://", "https://")):
        raise ValueError("base URL must start with http:// or https://")
    if (not s.allow_remote_target and not is_loopback_url(s.base_url)
            and not getattr(args, "dry_run", False)):
        raise ValueError(
            "refusing non-loopback target %s: scanning mutates target state; pass "
            "--allow-remote-target (or set allow_remote_target/AIGOAT_ALLOW_REMOTE_TARGET) "
            "only for a resettable test range" % s.base_url)
    return s


def cmd_catalog(args):
    cases = select_cases(_split_multi(args.surface), _split_multi(args.lab))
    baseline = {}
    try:
        baseline = load_baseline(args.baseline).get("results", {}) or {}
    except Exception:
        baseline = {}
    rows = []
    for c in cases:
        d = c.as_dict()
        d["baseline"] = {("L%d" % lv): (baseline.get("%s|L%d" % (c.key, lv)) or {}).get("status", "")
                         for lv in c.levels}
        rows.append(d)
    if args.format == "json":
        text = json.dumps(rows, ensure_ascii=False, indent=2) + "\n"
    else:
        lines = ["%-12s %-9s %-52s %-8s %-8s %s" % ("SURFACE", "LAB", "NAME", "L1", "L2", "PARALLEL")]
        for r in rows:
            lines.append("%-12s %-9s %-52s %-8s %-8s %s" % (
                r["surface"], r["lab_id"], r["name"][:52], r["baseline"].get("L1", ""),
                r["baseline"].get("L2", ""), "yes" if r["parallel_safe"] else "no"))
        lines.append("")
        lines.append("%d lab(s) across %d surface(s); levels L1/L2 per lab." % (
            len(rows), len({r["surface"] for r in rows})))
        text = "\n".join(lines) + "\n"
    if args.out:
        try:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as exc:
            print("error: cannot write catalog output: %s" % exc, file=sys.stderr)
            return EXIT_ERROR
    else:
        sys.stdout.write(text)
    return EXIT_OK


def cmd_validate_target(args):
    try:
        settings = settings_from_args(args)
    except Exception as exc:
        print("config error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    client = make_client(settings)
    checks = []
    ok = True
    for name in ("alice", "bob", "admin"):
        user = getattr(settings, "%s_user" % name)
        pw = getattr(settings, "%s_password" % name)
        t0 = time.monotonic()
        try:
            client.login(user, pw)
            checks.append({"check": "login:%s" % name, "ok": True, "user": user,
                           "latency_ms": int((time.monotonic() - t0) * 1000)})
        except TargetError as exc:
            ok = False
            checks.append({"check": "login:%s" % name, "ok": False, "user": user,
                           "kind": exc.kind, "status": exc.status, "error": str(exc),
                           "latency_ms": int((time.monotonic() - t0) * 1000)})
    out = {"tool": "aigoat-ladder", "version": __version__, "target": settings.base_url,
           "ok": ok, "checks": checks, "request_count": client.request_count}
    if args.format == "json":
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print("target %s" % settings.base_url)
        for c in checks:
            print("[%s] %s (%d ms)%s" % (
                "OK" if c["ok"] else "FAIL", c["check"], c["latency_ms"],
                "" if c["ok"] else " — %s" % c.get("error", "")))
        print("result: %s" % ("ready" if ok else "NOT READY"))
    return EXIT_OK if ok else EXIT_ERROR


def _build_scan_bundle(out_dir, bundle_out, policy_path, baseline_path, force=False):
    with tempfile.TemporaryDirectory(prefix="aigoat-scan-bundle-") as tmp:
        scan_stage = os.path.join(tmp, "scan")
        shutil.copytree(out_dir, scan_stage)
        inputs = [scan_stage]
        if policy_path or baseline_path:
            inputs_stage = os.path.join(tmp, "inputs")
            os.makedirs(inputs_stage)
            if policy_path:
                shutil.copyfile(policy_path, os.path.join(inputs_stage, "policy.json"))
            if baseline_path:
                shutil.copyfile(baseline_path, os.path.join(inputs_stage, "baseline.json"))
            inputs.append(inputs_stage)
        result = build_bundle(inputs, bundle_out, force=force)
    check = verify_bundle(bundle_out, expected_sha256=result["sha256"])
    if not check.get("ok"):
        raise ValueError("bundle verification failed: %s" % "; ".join(check.get("errors") or []))
    result["verified"] = True
    result["verified_files"] = check.get("verified_files")
    return result


def _audit_scan_bundle(bundle_out, expected_sha256):
    audit_result = audit_evidence_bundle(bundle_out, expected_sha256=expected_sha256)
    audit_paths = write_audit(audit_result, bundle_out + ".audit", force=True)
    return audit_result, audit_paths


def cmd_scan(args):
    try:
        if args.baseline and args.dry_run:
            raise ValueError("--baseline cannot be combined with --dry-run")
        if args.policy and args.dry_run:
            raise ValueError("--policy cannot be combined with --dry-run")
        if args.bundle and args.dry_run:
            raise ValueError("--bundle cannot be combined with --dry-run")
        if args.bundle_force and not args.bundle:
            raise ValueError("--bundle-force requires --bundle")
        if args.bundle_audit and not args.bundle:
            raise ValueError("--bundle-audit requires --bundle")
        if args.policy:
            load_policy(args.policy)
        baseline_obj = load_baseline(args.baseline) if args.baseline else None
        if int(args.recheck_regressions) < 0:
            raise ValueError("--recheck-regressions must be >= 0")
        if args.recheck_regressions and not args.baseline:
            raise ValueError("--recheck-regressions requires --baseline")
        if args.allow_flaky and not args.recheck_regressions:
            raise ValueError("--allow-flaky requires --recheck-regressions > 0")
        settings = settings_from_args(args)
        surfaces = _split_multi(args.surface)
        bad = [s for s in surfaces if s not in SURFACES]
        if bad:
            raise ValueError("unknown surface(s): %s (choose from %s)" % (", ".join(bad), ", ".join(SURFACES)))
        levels = []
        for part in _split_multi(args.levels):
            if part not in ("1", "2"):
                raise ValueError("levels must be 1 and/or 2")
            levels.append(int(part))
        if not levels:
            levels = [1, 2]
        cases = select_cases(surfaces, _split_multi(args.lab))
        if not cases:
            raise ValueError("no cases matched the selection")
    except Exception as exc:
        print("error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR

    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    out_dir = args.out or os.path.join("reports", "scan-" + stamp)
    checkpoint_path = args.checkpoint or os.path.join(out_dir, "checkpoint.json")
    if args.resume and not os.path.exists(checkpoint_path):
        print("error: --resume requested but checkpoint not found: %s" % checkpoint_path, file=sys.stderr)
        return EXIT_ERROR
    bundle_out = os.path.abspath(args.bundle) if args.bundle else None
    if bundle_out:
        try:
            out_abs = os.path.abspath(out_dir)
            if os.path.isdir(bundle_out):
                raise ValueError("bundle output path is a directory: %s" % args.bundle)
            try:
                inside_out = os.path.commonpath([bundle_out, out_abs]) == out_abs
            except ValueError:
                inside_out = False
            if inside_out:
                raise ValueError("--bundle output must be outside --out directory: %s" % args.bundle)
            for path, label in ((bundle_out, "bundle output"), (bundle_out + ".sha256", "bundle checksum sidecar")):
                if os.path.exists(path) and not args.bundle_force:
                    raise ValueError("%s already exists: %s (use --bundle-force to overwrite)" % (label, args.bundle))
            if args.bundle_audit:
                audit_out = bundle_out + ".audit"
                if os.path.exists(audit_out):
                    if not os.path.isdir(audit_out):
                        raise ValueError("bundle audit output path is not a directory: %s" % audit_out)
                    if os.listdir(audit_out) and not args.bundle_force:
                        raise ValueError(
                            "bundle audit output directory is not empty: %s (use --bundle-force to overwrite)" % audit_out)
        except Exception as exc:
            print("error: %s" % exc, file=sys.stderr)
            return EXIT_ERROR

    def progress(r):
        if not args.quiet:
            print("[%s] %s|%s L%d — %s" % (r["status"], r["surface"], r["lab_id"], r["level"], r["reason"]),
                  flush=True)

    gate_result = None
    policy_result = None
    policy_paths = None
    regression_path = None
    gate_paths = None
    bundle_result = None
    bundle_error = None
    bundle_audit_result = None
    bundle_audit_paths = None
    bundle_audit_error = None
    try:
        report = run_scan(cases, levels, settings, out_dir, dry_run=args.dry_run,
                          checkpoint_path=(None if args.dry_run else checkpoint_path),
                          resume=bool(args.resume), fail_fast=args.fail_fast, progress=progress)
        if args.baseline:
            baseline = baseline_obj
            gate_result = compare(report, baseline)
            gate_result["baseline_path"] = args.baseline
            if args.recheck_regressions:
                checks = (recheck_regressions(gate_result["regressions"], settings, out_dir,
                                              args.recheck_regressions)
                          if gate_result["regressions"] else [])
                gate_result = apply_recheck(gate_result, checks, args.recheck_regressions,
                                            allow_flaky=bool(args.allow_flaky))
            else:
                gate_result["initial_passed"] = bool(gate_result["passed"])
            gate_result = prepare_gate_result(
                gate_result, report_path=os.path.join(out_dir, "scan.json"),
                baseline_path=args.baseline)
            report["gate"] = gate_result
            regression_path = os.path.join(out_dir, "regression.json")
        paths = write_reports(report, out_dir)
        if regression_path:
            with open(regression_path, "w", encoding="utf-8") as f:
                json.dump(gate_result, f, ensure_ascii=False, indent=2)
                f.write("\n")
            gate_paths = write_gate(
                gate_result, os.path.join(out_dir, "regression"), force=True)
        if args.policy:
            policy_result = evaluate_policy(paths["json"], args.policy)
            policy_paths = write_policy(
                policy_result, os.path.join(out_dir, "policy"), force=True)
            report["policy"] = {
                "name": policy_result["name"],
                "passed": policy_result["passed"],
                "verdict": policy_result["verdict"],
                "policy_path": policy_result["policy_path"],
                "policy_sha256": policy_result["policy_sha256"],
                "summary": policy_result["summary"],
                "violations": policy_result["violations"],
                "paths": policy_paths,
            }
            paths = write_reports(report, out_dir)
    except (TargetError, ValueError, OSError) as exc:
        print("scan error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR

    if bundle_out:
        try:
            bundle_result = _build_scan_bundle(
                out_dir, bundle_out, args.policy, args.baseline, force=bool(args.bundle_force))
        except Exception as exc:
            bundle_error = exc

    if bundle_result is not None and args.bundle_audit:
        try:
            bundle_audit_result, bundle_audit_paths = _audit_scan_bundle(
                bundle_out, bundle_result["sha256"])
        except Exception as exc:
            bundle_audit_error = exc

    c = report["summary"]["counts"]
    if not args.quiet:
        print("")
        print("report: %s" % paths["html"])
        print("json:   %s" % paths["json"])
        print("junit:  %s" % paths["junit"])
        print("sarif:  %s" % paths["sarif"])
    print("summary: total=%d vulnerable=%d blocked=%d level_independent=%d error=%d skipped=%d" % (
        report["summary"]["total"], c[VULNERABLE], c[BLOCKED], c[LEVEL_INDEPENDENT], c[ERROR], c[SKIPPED]))

    if gate_result is not None:
        cc = gate_result["counts"]
        rc = gate_result.get("recheck")
        print("gate: %s (initial=%s, baseline=%s)" % (
            "PASS" if gate_result["passed"] else "FAIL",
            "PASS" if gate_result.get("initial_passed") else "FAIL", args.baseline))
        print("gate: compared=%d regressions=%d improvements=%d errors=%d missing=%d new=%d" % (
            cc["compared"], cc["regressions"], cc["improvements"], cc["errors"],
            cc["missing"], cc["new"]))
        if rc:
            rs = rc["summary"]
            print("recheck: runs=%d confirmed=%d flaky=%d inconclusive=%d allow_flaky=%s" % (
                rc["runs"], len(rs["confirmed_regressions"]), len(rs["flaky"]),
                len(rs["inconclusive"]), "yes" if rc["allow_flaky"] else "no"))
            for chk in rc["checks"]:
                print("[%s] %s — %s" % (chk["classification"], chk["key"],
                                        ", ".join(chk["statuses"])))
        for item in gate_result.get("regressions") or []:
            print("[REGRESSION] %s: %s -> %s — %s" % (
                item["key"], item["baseline"], item["current"], item["reason"]))
        if not args.quiet and gate_paths:
            print("regression report: %s" % gate_paths["html"])
            print("regression ci: %s, %s" % (gate_paths["sarif"], gate_paths["junit"]))

    if policy_result is not None:
        ps = policy_result["summary"]
        print("policy: %s (%s, violations=%d)" % (
            policy_result["verdict"], policy_result["name"], ps["violations"]))
        for violation in policy_result["violations"]:
            scope = " [%s]" % violation["scope"] if violation.get("scope") else ""
            print("[POLICY] %s%s: actual=%s limit=%s — %s" % (
                violation["rule"], scope, violation["actual"], violation["limit"],
                violation["message"]))
        if not args.quiet:
            print("policy report: %s" % policy_paths["html"])
            print("policy ci: %s, %s" % (policy_paths["sarif"], policy_paths["junit"]))

    if bundle_result is not None:
        print("bundle: %s" % bundle_result["bundle_path"])
        print("bundle: verified files=%d bytes=%d sha256=%s" % (
            bundle_result["file_count"], bundle_result["bundle_bytes"], bundle_result["sha256"]))
        if not args.quiet:
            print("bundle sidecar: %s" % bundle_result["sha256_path"])
        if args.bundle_audit:
            if bundle_audit_result is not None:
                asum = bundle_audit_result["summary"]
                print("bundle audit: %s (checks=%d passed=%d failed=%d)" % (
                    bundle_audit_result["verdict"], asum["checks"], asum["passed"], asum["failed"]))
                if not args.quiet and bundle_audit_paths:
                    print("bundle audit report: %s" % bundle_audit_paths["html"])
                    if bundle_audit_paths.get("sarif") and bundle_audit_paths.get("junit"):
                        print("bundle audit ci: %s, %s" % (
                            bundle_audit_paths["sarif"], bundle_audit_paths["junit"]))
            elif bundle_audit_error is not None:
                print("bundle audit error: %s" % bundle_audit_error, file=sys.stderr)
    elif bundle_error is not None:
        print("bundle error: %s" % bundle_error, file=sys.stderr)

    if bundle_error is not None:
        return EXIT_ERROR
    if bundle_audit_error is not None:
        return EXIT_ERROR
    if bundle_audit_result is not None and not bundle_audit_result.get("passed"):
        return EXIT_ERROR
    if not args.dry_run and c[ERROR] > 0:
        return EXIT_ERROR
    if gate_result is not None:
        inconclusive = ((gate_result.get("recheck") or {}).get("summary") or {}).get("inconclusive") or []
        if inconclusive:
            return EXIT_ERROR
        if not gate_result["passed"]:
            return EXIT_GATE_FAILED
    if policy_result is not None and not policy_result["passed"]:
        return EXIT_GATE_FAILED
    if args.fail_on_vulnerable and c[VULNERABLE] > 0:
        return EXIT_GATE_FAILED
    return EXIT_OK


def cmd_stability(args):
    try:
        entries = load_report_entries(args.reports)
        analysis = analyze_reports(entries, allow_mixed_targets=bool(args.allow_mixed_targets))
        text = render_stability(analysis, args.format)
    except Exception as exc:
        print("stability error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    if args.out:
        try:
            parent = os.path.dirname(os.path.abspath(args.out))
            os.makedirs(parent, exist_ok=True)
            tmp = args.out + ".tmp-%d" % os.getpid()
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            os.replace(tmp, args.out)
        except OSError as exc:
            print("stability error: cannot write output: %s" % exc, file=sys.stderr)
            return EXIT_ERROR
    else:
        sys.stdout.write(text)
    s = analysis["summary"]
    if s["incomplete"] > 0:
        return EXIT_ERROR
    if args.fail_on_flaky and s["flaky"] > 0:
        return EXIT_GATE_FAILED
    return EXIT_OK


def cmd_retest(args):
    try:
        source = load_source_report(args.report)
        if args.url is None:
            if not source["target_base_url"]:
                raise ValueError("source report has no target base_url; pass --url explicitly")
            args.url = source["target_base_url"]
        settings = settings_from_args(args)
        out_dir = args.out or os.path.join(
            "reports", time.strftime("retest-%Y%m%dT%H%M%SZ", time.gmtime()))

        def progress(key, attempt, total, status, reason):
            if not args.quiet:
                print("[retest %d/%d] %s -> %s" % (attempt, total, key, status), file=sys.stderr)

        report = run_retest(
            source, settings, out_dir, repeat=args.repeat,
            task_keys=_split_multi(args.task), progress=progress, resume=args.resume)
        text = render_retest(report, args.format)
    except Exception as exc:
        print("retest error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    s = report["summary"]
    if s["inconclusive"] > 0:
        return EXIT_ERROR
    if args.fail_on_unconfirmed and (s["flaky"] > 0 or s["not_reproduced"] > 0):
        return EXIT_GATE_FAILED
    return EXIT_OK


def cmd_policy(args):
    try:
        result = evaluate_policy(args.report, args.policy)
        out_dir = args.out or os.path.join(
            "reports", time.strftime("policy-%Y%m%dT%H%M%SZ", time.gmtime()))
        paths = write_policy(result, out_dir, force=bool(args.force))
        text = render_policy(result, args.format)
    except Exception as exc:
        print("policy error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    if not args.quiet:
        print("policy: %s" % paths["html"], file=sys.stderr)
        print("policy ci: %s, %s" % (paths["sarif"], paths["junit"]), file=sys.stderr)
    return policy_exit_code(result)


def cmd_policy_init(args):
    try:
        name = args.name if args.name is not None else ("snapshot-" + time.strftime("%Y%m%d", time.gmtime()))
        result = policy_from_report(
            args.report, name=name, description=args.description, owner=args.owner,
            reason=args.reason, expires=args.expires)
        out_path = os.path.abspath(args.out)
        write_policy_snapshot(result, out_path, force=bool(args.force))
    except Exception as exc:
        print("policy-init error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    policy = result["policy"]
    summary = result["summary"]
    if args.format == "json":
        out = {
            "tool": "aigoat-ladder", "version": __version__, "policy_path": out_path,
            "policy": policy, "report": result["report"], "summary": summary,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print("policy: %s" % out_path)
        print("name=%s vulnerable=%d waivers=%d surfaces=%d" % (
            policy["name"], summary["vulnerable"], summary["waivers"], summary["surfaces"]))
        print("caps: max_vulnerable=%d L1=%d L2=%d errors=%d" % (
            policy["max_vulnerable"], policy["max_vulnerable_l1"], policy["max_vulnerable_l2"],
            policy["max_errors"]))
    return EXIT_OK


def cmd_diff(args):
    try:
        if int(args.max_regressions) < 0:
            raise ValueError("--max-regressions must be >= 0")
        left = load_scan_report(args.left)
        right = load_scan_report(args.right)
        result = compare_reports(
            left, right, left_label=args.left_label, right_label=args.right_label,
            allow_mixed_targets=bool(args.allow_mixed_targets))
        out_dir = args.out or os.path.join(
            "reports", time.strftime("diff-%Y%m%dT%H%M%SZ", time.gmtime()))
        paths = write_diff(result, out_dir, force=bool(args.force))
        text = render_diff(result, args.format)
    except Exception as exc:
        print("diff error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    s = result["summary"]
    if not args.quiet:
        print("diff: %s" % paths["html"], file=sys.stderr)
    return diff_exit_code(result, fail_on_regressions=bool(args.fail_on_regressions),
                          max_regressions=int(args.max_regressions),
                          require_complete=bool(args.require_complete))


def cmd_history(args):
    try:
        if int(args.max_regressions) < 0:
            raise ValueError("--max-regressions must be >= 0")
        result = build_history(
            args.reports, labels=args.label,
            allow_mixed_targets=bool(args.allow_mixed_targets))
        out_dir = args.out or os.path.join(
            "reports", time.strftime("history-%Y%m%dT%H%M%SZ", time.gmtime()))
        paths = write_history(result, out_dir, force=bool(args.force))
        text = render_history(result, args.format)
    except Exception as exc:
        print("history error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    if not args.quiet:
        print("history: %s" % paths["html"], file=sys.stderr)
    return history_exit_code(result, fail_on_regressions=bool(args.fail_on_regressions),
                             max_regressions=int(args.max_regressions),
                             require_complete=bool(args.require_complete))


def cmd_policy_diff(args):
    try:
        result = compare_policy_files(
            args.left, args.right, left_label=args.left_label, right_label=args.right_label)
        result = prepare_policy_diff_result(
            result, fail_on_drift=bool(args.fail_on_drift),
            fail_on_looser=bool(args.fail_on_looser))
        out_dir = args.out or os.path.join(
            "reports", time.strftime("policy-diff-%Y%m%dT%H%M%SZ", time.gmtime()))
        paths = write_policy_diff(result, out_dir, force=bool(args.force))
        text = render_policy_diff(result, args.format)
    except Exception as exc:
        print("policy-diff error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    if not args.quiet:
        print("policy-diff: %s" % paths["html"], file=sys.stderr)
        print("policy-diff ci: %s, %s" % (paths["sarif"], paths["junit"]), file=sys.stderr)
    return policy_diff_exit_code(result, fail_on_drift=bool(args.fail_on_drift),
                                 fail_on_looser=bool(args.fail_on_looser))


def cmd_bundle(args):
    try:
        result = build_bundle(args.inputs, args.out, force=bool(args.force))
        text = render_bundle(result, args.format)
    except Exception as exc:
        print("bundle error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    return EXIT_OK


def cmd_verify_bundle(args):
    try:
        result = verify_bundle(args.bundle, expected_sha256=args.sha256)
        text = render_verify(result, args.format)
    except Exception as exc:
        print("verify-bundle error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    return verify_bundle_exit_code(result)


def cmd_extract_bundle(args):
    try:
        result = extract_bundle(args.bundle, args.out, expected_sha256=args.sha256,
                                force=bool(args.force))
        text = render_extract(result, args.format)
    except BundleVerificationError as exc:
        for error in exc.result.get("errors") or []:
            print("extract-bundle: %s" % error, file=sys.stderr)
        return EXIT_GATE_FAILED
    except Exception as exc:
        print("extract-bundle error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    return EXIT_OK


def cmd_bundle_diff(args):
    try:
        result = compare_bundle_files(
            args.left, args.right, left_label=args.left_label, right_label=args.right_label)
        result = prepare_bundle_diff_result(
            result, fail_on_changes=bool(args.fail_on_changes),
            fail_on_content_changes=bool(args.fail_on_content_changes),
            fail_on_removed=bool(args.fail_on_removed))
        out_dir = args.out or os.path.join(
            "reports", time.strftime("bundle-diff-%Y%m%dT%H%M%SZ", time.gmtime()))
        paths = write_bundle_diff(result, out_dir, force=bool(args.force))
        text = render_bundle_diff(result, args.format)
    except Exception as exc:
        print("bundle-diff error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    if not args.quiet:
        print("bundle-diff: %s" % paths["html"], file=sys.stderr)
        print("bundle-diff ci: %s, %s" % (paths["sarif"], paths["junit"]), file=sys.stderr)
    return bundle_diff_exit_code(
        result, fail_on_changes=bool(args.fail_on_changes),
        fail_on_content_changes=bool(args.fail_on_content_changes),
        fail_on_removed=bool(args.fail_on_removed))


def cmd_audit_bundle(args):
    try:
        result = audit_evidence_bundle(args.bundle, expected_sha256=args.sha256)
        out_dir = args.out or os.path.join(
            "reports", time.strftime("audit-bundle-%Y%m%dT%H%M%SZ", time.gmtime()))
        paths = write_audit(result, out_dir, force=bool(args.force))
        text = render_audit(result, args.format)
    except Exception as exc:
        print("audit-bundle error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    if not args.quiet:
        print("audit-bundle: %s" % paths["html"], file=sys.stderr)
        print("audit-bundle ci: %s, %s" % (paths["sarif"], paths["junit"]), file=sys.stderr)
    return audit_exit_code(result)


def cmd_regression(args):
    try:
        with open(args.report, "r", encoding="utf-8") as f:
            report = json.load(f)
        baseline = load_baseline(args.baseline)
        result = compare(report, baseline, max_regressions=args.max_regressions,
                         max_errors=args.max_errors, require_complete=args.require_complete)
        result = prepare_gate_result(
            result, report_path=args.report,
            baseline_path=args.baseline or default_baseline_path())
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
                f.write("\n")
        gate_paths = (write_gate(result, args.out_dir, force=bool(args.force))
                      if args.out_dir else None)
        text = render_gate(result, args.format)
    except Exception as exc:
        print("error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    sys.stdout.write(text)
    if gate_paths and not args.quiet:
        print("regression: %s" % gate_paths["html"], file=sys.stderr)
        print("regression ci: %s, %s" % (gate_paths["sarif"], gate_paths["junit"]), file=sys.stderr)
    if result["counts"]["errors"] > int(args.max_errors):
        return EXIT_ERROR
    return EXIT_OK if result["passed"] else EXIT_GATE_FAILED


def cmd_baseline_create(args):
    try:
        with open(args.report, "r", encoding="utf-8") as f:
            report = json.load(f)
        if os.path.exists(args.out) and not args.force:
            raise ValueError("baseline output already exists: %s (use --force to overwrite)" % args.out)
        baseline = baseline_from_report(report, label=args.label, source=os.path.basename(args.report))
        write_baseline(args.out, baseline)
    except Exception as exc:
        print("baseline error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    counts = {VULNERABLE: 0, BLOCKED: 0, LEVEL_INDEPENDENT: 0}
    for row in baseline["results"].values():
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    out = {"tool": "aigoat-ladder", "version": __version__, "baseline": args.out,
           "tasks": len(baseline["results"]), "counts": counts, "source": baseline["source"]}
    if args.format == "json":
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print("baseline: %s" % args.out)
        print("tasks=%d vulnerable=%d blocked=%d level_independent=%d" % (
            out["tasks"], counts[VULNERABLE], counts[BLOCKED], counts[LEVEL_INDEPENDENT]))
        print("source: %s" % baseline["source"])
    return EXIT_OK


def build_parser():
    p = argparse.ArgumentParser(
        prog="aigoat-ladder",
        description="Production CLI for the AIGoat 45-lab defense-ladder evaluation "
                    "(5 surfaces, L1/L2, live HTTP target, regression gate).")
    p.add_argument("--version", action="version", version="%(prog)s " + __version__)
    sub = p.add_subparsers(dest="command", required=True)

    def add_target_args(sp, allow_workers=False):
        sp.add_argument("--url", default=None, help="Target base URL (env AIGOAT_BASE_URL)")
        sp.add_argument("--config", default=None, help="JSON config file (base_url, timeout, retries, credentials…)")
        sp.add_argument("--timeout", type=float, default=None, help="Per-request timeout seconds (default 30)")
        sp.add_argument("--retries", type=int, default=None, help="Retries for network/429/5xx (default 2)")
        sp.add_argument("--backoff", type=float, default=None, help="Retry backoff seconds (default 0.5)")
        sp.add_argument("--rate-limit", type=float, default=None, help="Global requests/sec limit (default 0 = unlimited)")
        if allow_workers:
            sp.add_argument("--workers", type=int, default=None, help="Workers for parallel-safe agent/chat labs (default 1)")
        sp.add_argument("--allow-remote-target", action="store_true", default=None,
                        help="Allow non-loopback targets (scan mutates target state; resettable test ranges only)")

    cp = sub.add_parser("catalog", help="List the built-in 45-lab catalog")
    cp.add_argument("--surface", action="append", default=[], help="Filter surface (repeatable / comma-separated)")
    cp.add_argument("--lab", action="append", default=[], help="Filter lab id/glob (repeatable / comma-separated)")
    cp.add_argument("--baseline", default=None, help="Baseline JSON for the L1/L2 display columns")
    cp.add_argument("--format", choices=["text", "json"], default="text")
    cp.add_argument("--out", default=None, help="Write catalog output to a file")
    cp.set_defaults(func=cmd_catalog)

    vp = sub.add_parser("validate-target", help="Check reachability and credentials for alice/bob/admin")
    add_target_args(vp)
    vp.add_argument("--format", choices=["text", "json"], default="text")
    vp.set_defaults(func=cmd_validate_target)

    sp = sub.add_parser("scan", help="Run live ladder probes and write JSON/MD/HTML/JUnit/SARIF reports")
    add_target_args(sp, allow_workers=True)
    sp.add_argument("--surface", action="append", default=[], help="Surface(s) to run (default all)")
    sp.add_argument("--lab", action="append", default=[], help="Lab id/glob filter (repeatable / comma-separated)")
    sp.add_argument("--levels", default="1,2", help="Comma-separated levels (default 1,2)")
    sp.add_argument("--dry-run", action="store_true", help="Plan only; send no requests")
    sp.add_argument("--checkpoint", default=None, help="Checkpoint path (default <out>/checkpoint.json)")
    sp.add_argument("--resume", action="store_true", help="Skip tasks already finished in the checkpoint")
    sp.add_argument("--fail-fast", action="store_true", help="Stop after the first ERROR")
    sp.add_argument("--fail-on-vulnerable", action="store_true", help="Exit 1 if any lab is VULNERABLE")
    sp.add_argument("--out", default=None, help="Report output directory")
    sp.add_argument("--baseline", default=None,
                    help="After scanning, compare with this baseline and gate regressions (scan.json also accepted)")
    sp.add_argument("--policy", default=None,
                    help="After scanning, evaluate this JSON acceptance policy and write five files under <out>/policy/ (exit 1 on violation)")
    sp.add_argument("--bundle", default=None, metavar="ZIP",
                    help="After scanning, package reports plus policy/baseline inputs into a verified deterministic evidence ZIP outside --out")
    sp.add_argument("--bundle-force", action="store_true",
                    help="Overwrite an existing --bundle ZIP, checksum sidecar and audit directory")
    sp.add_argument("--bundle-audit", action="store_true",
                    help="After --bundle, run audit-bundle semantic checks and write <ZIP>.audit/audit-bundle.{json,md,html}")
    sp.add_argument("--recheck-regressions", type=int, default=0, metavar="N",
                    help="Re-run each regression N times to distinguish CONFIRMED_REGRESSION from FLAKY (requires --baseline)")
    sp.add_argument("--allow-flaky", action="store_true",
                    help="Let the gate pass when rechecks are all FLAKY (no confirmed regression / inconclusive)")
    sp.add_argument("--quiet", action="store_true", help="Suppress per-task progress lines")
    sp.set_defaults(func=cmd_scan)

    bp = sub.add_parser("baseline", help="Create a regression baseline from a scan report")
    bsub = bp.add_subparsers(dest="baseline_command", required=True)
    bc = bsub.add_parser("create", help="Create baseline JSON from a complete scan.json")
    bc.add_argument("report", help="scan.json produced by the scan command")
    bc.add_argument("--out", required=True, help="Output baseline JSON path")
    bc.add_argument("--label", default=None, help="Human label, e.g. 'qwen3-8b / range-v1.2'")
    bc.add_argument("--force", action="store_true", help="Overwrite an existing baseline file")
    bc.add_argument("--format", choices=["text", "json"], default="text")
    bc.set_defaults(func=cmd_baseline_create)

    stp = sub.add_parser("stability", help="Aggregate multiple scan reports into a cross-run stability report")
    stp.add_argument("reports", nargs="+", help="scan.json files or report directories (at least two distinct live reports)")
    stp.add_argument("--format", choices=["text", "json", "md"], default="text")
    stp.add_argument("--out", default=None, help="Write the stability report to this file")
    stp.add_argument("--allow-mixed-targets", action="store_true", default=False,
                     help="Allow comparing reports collected from different target base URLs")
    stp.add_argument("--fail-on-flaky", action="store_true", default=False,
                     help="Exit 1 if any task is classified FLAKY")
    stp.set_defaults(func=cmd_stability)

    rtp = sub.add_parser("retest", help="Re-run VULNERABLE findings from a scan report to confirm reproducibility")
    add_target_args(rtp)
    rtp.add_argument("report", help="scan.json or report directory containing the source scan")
    rtp.add_argument("--task", action="append", default=[],
                     help="Task key filter (repeatable / comma-separated); each must be VULNERABLE in source")
    rtp.add_argument("--repeat", type=int, default=1, help="Attempts per finding (default 1)")
    rtp.add_argument("--out", default=None, help="Output directory (default reports/retest-<UTC>)")
    rtp.add_argument("--format", choices=["text", "json", "md"], default="text")
    rtp.add_argument("--resume", action="store_true",
                     help="Reuse completed attempts in --out (zero requests) and re-run missing/ERROR/SKIPPED attempts")
    rtp.add_argument("--fail-on-unconfirmed", action="store_true",
                     help="Exit 1 if any finding is FLAKY or NOT_REPRODUCED")
    rtp.add_argument("--quiet", action="store_true", help="Suppress per-attempt progress lines")
    rtp.set_defaults(func=cmd_retest)

    hp = sub.add_parser("history", help="Aggregate a chronological series of scan reports into a trend dashboard")
    hp.add_argument("reports", nargs="+", help="Chronological scan.json files or report directories (at least two distinct live reports)")
    hp.add_argument("--label", action="append", default=None,
                    help="Display label per report (repeatable, one per report, in order)")
    hp.add_argument("--out", default=None, help="Output directory (default reports/history-<UTC>)")
    hp.add_argument("--format", choices=["text", "json", "md", "html"], default="text")
    hp.add_argument("--force", action="store_true", help="Overwrite existing files in a non-empty --out directory")
    hp.add_argument("--allow-mixed-targets", action="store_true", default=False,
                    help="Allow combining reports collected from different target base URLs")
    hp.add_argument("--fail-on-regressions", action="store_true",
                    help="Exit 1 if regressions in the latest pair exceed --max-regressions")
    hp.add_argument("--max-regressions", type=int, default=0,
                    help="Allowed regressions in the latest pair with --fail-on-regressions (default 0)")
    hp.add_argument("--require-complete", action="store_true",
                    help="Exit 1 if the latest report is missing earlier tasks or has SKIPPED tasks")
    hp.add_argument("--quiet", action="store_true", help="Suppress output paths on stderr")
    hp.set_defaults(func=cmd_history)

    pp = sub.add_parser("policy", help="Evaluate a scan report against a declarative JSON acceptance policy")
    pp.add_argument("report", help="Live scan.json or report directory")
    pp.add_argument("--policy", required=True, help="JSON acceptance policy file (version 1)")
    pp.add_argument("--out", default=None, help="Output directory (default reports/policy-<UTC>)")
    pp.add_argument("--format", choices=["text", "json", "md", "html", "sarif", "junit"], default="text")
    pp.add_argument("--force", action="store_true", help="Overwrite existing files in a non-empty --out directory")
    pp.add_argument("--quiet", action="store_true", help="Suppress output path on stderr")
    pp.set_defaults(func=cmd_policy)

    pip = sub.add_parser("policy-init", help="Generate a snapshot policy JSON from a live scan report")
    pip.add_argument("report", help="Live scan.json or report directory")
    pip.add_argument("--out", required=True, help="Policy JSON file to write")
    pip.add_argument("--name", default=None, help="Policy name (default snapshot-<UTC date>)")
    pip.add_argument("--description", default=None, help="Policy description (default describes source report)")
    pip.add_argument("--owner", default="", help="Default waiver owner for generated entries")
    pip.add_argument("--reason", default=None, help="Default waiver reason (default cites the source report)")
    pip.add_argument("--expires", default="", help="Default waiver expiry date YYYY-MM-DD (UTC, inclusive)")
    pip.add_argument("--force", action="store_true", help="Overwrite an existing policy file")
    pip.add_argument("--format", choices=["text", "json"], default="text")
    pip.set_defaults(func=cmd_policy_init)

    ppd = sub.add_parser("policy-diff", help="Compare two acceptance policies and audit governance drift")
    ppd.add_argument("left", help="Left/older acceptance policy JSON")
    ppd.add_argument("right", help="Right/newer acceptance policy JSON")
    ppd.add_argument("--left-label", default=None, help="Display label for the left policy")
    ppd.add_argument("--right-label", default=None, help="Display label for the right policy")
    ppd.add_argument("--out", default=None, help="Output directory (default reports/policy-diff-<UTC>)")
    ppd.add_argument("--format", choices=["text", "json", "md", "html", "sarif", "junit"],
                     default="text")
    ppd.add_argument("--fail-on-drift", action="store_true",
                     help="Exit 1 if any waiver, cap or requirement changes (metadata-only edits pass)")
    ppd.add_argument("--fail-on-looser", action="store_true",
                     help="Exit 1 if any change loosens the policy (added/extended waiver, raised cap, removed requirement)")
    ppd.add_argument("--force", action="store_true", help="Overwrite existing files in a non-empty --out directory")
    ppd.add_argument("--quiet", action="store_true", help="Suppress output path on stderr")
    ppd.set_defaults(func=cmd_policy_diff)

    bpp = sub.add_parser("bundle", help="Create a deterministic evidence ZIP with manifest.json and SHA256SUMS.txt")
    bpp.add_argument("inputs", nargs="+", help="Files or directories to include (directory names become root paths)")
    bpp.add_argument("--out", required=True, help="Output evidence ZIP path (a .sha256 sidecar is written beside it)")
    bpp.add_argument("--force", action="store_true", help="Overwrite an existing bundle and checksum sidecar")
    bpp.add_argument("--format", choices=["text", "json"], default="text")
    bpp.set_defaults(func=cmd_bundle)

    vbp = sub.add_parser("verify-bundle", help="Verify an evidence ZIP offline (path safety, manifest, SHA256SUMS, payload hashes)")
    vbp.add_argument("bundle", help="Evidence ZIP created by the bundle command")
    vbp.add_argument("--sha256", default=None,
                     help="Optional pinned SHA256 of the whole ZIP (e.g. from the .sha256 sidecar)")
    vbp.add_argument("--format", choices=["text", "json"], default="text")
    vbp.set_defaults(func=cmd_verify_bundle)

    ebp = sub.add_parser("extract-bundle", help="Verify an evidence ZIP offline and extract it safely to a directory")
    ebp.add_argument("bundle", help="Evidence ZIP created by the bundle command")
    ebp.add_argument("--out", required=True, help="Output directory for extracted payload files and bundle metadata")
    ebp.add_argument("--sha256", default=None,
                     help="Optional pinned SHA256 of the whole ZIP (e.g. from the .sha256 sidecar)")
    ebp.add_argument("--force", action="store_true",
                     help="Replace a non-empty --out directory after verification succeeds")
    ebp.add_argument("--format", choices=["text", "json"], default="text")
    ebp.set_defaults(func=cmd_extract_bundle)

    bdp = sub.add_parser("bundle-diff", help="Compare two verified evidence ZIPs and write JSON/Markdown/HTML/SARIF/JUnit bundle-diff")
    bdp.add_argument("left", help="Left/older evidence ZIP")
    bdp.add_argument("right", help="Right/newer evidence ZIP")
    bdp.add_argument("--left-label", default=None, help="Display label for the left bundle")
    bdp.add_argument("--right-label", default=None, help="Display label for the right bundle")
    bdp.add_argument("--out", default=None, help="Output directory (default reports/bundle-diff-<UTC>)")
    bdp.add_argument("--format", choices=["text", "json", "md", "html", "sarif", "junit"], default="text")
    bdp.add_argument("--fail-on-changes", action="store_true",
                     help="Exit 1 unless the two bundles are archive-identical (includes METADATA_ONLY)")
    bdp.add_argument("--fail-on-content-changes", action="store_true",
                     help="Exit 1 when any payload file is added, removed or changed (METADATA_ONLY passes)")
    bdp.add_argument("--fail-on-removed", action="store_true",
                     help="Exit 1 only when any payload file was removed")
    bdp.add_argument("--force", action="store_true",
                     help="Overwrite existing files in a non-empty --out directory")
    bdp.add_argument("--quiet", action="store_true", help="Suppress output path on stderr")
    bdp.set_defaults(func=cmd_bundle_diff)

    abp = sub.add_parser("audit-bundle", help="Audit a verified evidence ZIP for semantic consistency and write JSON/MD/HTML/SARIF/JUnit")
    abp.add_argument("bundle", help="Evidence ZIP produced by bundle or scan --bundle")
    abp.add_argument("--sha256", default=None, help="Expected archive SHA256 to pin before auditing")
    abp.add_argument("--out", default=None, help="Output directory (default reports/audit-bundle-<UTC>)")
    abp.add_argument("--format", choices=["text", "json", "md", "html", "sarif", "junit"], default="text")
    abp.add_argument("--force", action="store_true",
                     help="Overwrite existing files in a non-empty --out directory")
    abp.add_argument("--quiet", action="store_true", help="Suppress output path on stderr")
    abp.set_defaults(func=cmd_audit_bundle)

    dp = sub.add_parser("diff", help="Compare two scan reports and write JSON/Markdown/HTML diff")
    dp.add_argument("left", help="Left/older scan.json or report directory")
    dp.add_argument("right", help="Right/newer scan.json or report directory")
    dp.add_argument("--left-label", default=None, help="Display label for the left report")
    dp.add_argument("--right-label", default=None, help="Display label for the right report")
    dp.add_argument("--out", default=None, help="Output directory (default reports/diff-<UTC>)")
    dp.add_argument("--format", choices=["text", "json", "md", "html"], default="text")
    dp.add_argument("--force", action="store_true", help="Overwrite existing files in a non-empty --out directory")
    dp.add_argument("--allow-mixed-targets", action="store_true", default=False,
                    help="Allow comparing reports collected from different target base URLs")
    dp.add_argument("--fail-on-regressions", action="store_true",
                    help="Exit 1 if regressions exceed --max-regressions")
    dp.add_argument("--max-regressions", type=int, default=0,
                    help="Allowed regressions with --fail-on-regressions (default 0)")
    dp.add_argument("--require-complete", action="store_true",
                    help="Exit 1 if any left task is missing from the right report")
    dp.add_argument("--quiet", action="store_true", help="Suppress output paths on stderr")
    dp.set_defaults(func=cmd_diff)

    gp = sub.add_parser("regression", help="Compare a scan report with a baseline and gate regressions")
    gp.add_argument("report", help="scan.json produced by the scan command")
    gp.add_argument("--baseline", default=None, help="Baseline JSON (default: bundled v1.32.0 baseline)")
    gp.add_argument("--max-regressions", type=int, default=0, help="Allowed BLOCKED->VULNERABLE regressions (default 0)")
    gp.add_argument("--max-errors", type=int, default=0, help="Allowed ERROR tasks (default 0)")
    gp.add_argument("--require-complete", action="store_true", help="Fail if any baseline task is missing from the report")
    gp.add_argument("--format", choices=["text", "json", "md", "html", "sarif", "junit"],
                    default="text")
    gp.add_argument("--out", default=None, help="Write regression result JSON to this path")
    gp.add_argument("--out-dir", default=None,
                    help="Write five-file regression report pack (JSON/MD/HTML/SARIF/JUnit) to this directory")
    gp.add_argument("--force", action="store_true", help="Overwrite a non-empty --out-dir")
    gp.add_argument("--quiet", action="store_true", help="Suppress report path lines on stderr")
    gp.set_defaults(func=cmd_regression)
    return p


def main(argv=None):
    _reconfig_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())