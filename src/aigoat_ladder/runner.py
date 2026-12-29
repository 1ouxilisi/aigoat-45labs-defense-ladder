"""Scan orchestration: selection, dry-run, concurrency, checkpoint/resume and summary."""

from __future__ import annotations

import ipaddress
import json
import os
import threading
import time
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from . import __version__
from .adapters import ADAPTERS
from .catalog import CASES, CASES_BY_KEY
from .http import AuthCache, TargetClient, TargetError
from .models import (BLOCKED, DONE_STATUSES, ERROR, LEVEL_INDEPENDENT, SKIPPED, SURFACES, VULNERABLE,
                     task_key, truncate)


@dataclass
class Settings:
    base_url: str = "http://127.0.0.1:18080"
    timeout: float = 30.0
    retries: int = 2
    backoff: float = 0.5
    rate_limit: float = 0.0
    workers: int = 1
    alice_user: str = "alice"
    alice_password: str = "password123"
    bob_user: str = "bob"
    bob_password: str = "password123"
    admin_user: str = "admin"
    admin_password: str = "admin123"
    allow_remote_target: bool = False

    def credentials(self):
        return {
            "alice": (self.alice_user, self.alice_password),
            "bob": (self.bob_user, self.bob_password),
            "admin": (self.admin_user, self.admin_password),
        }


def is_loopback_url(url):
    """Return True only when url points at localhost / 127.0.0.0/8 / ::1."""
    try:
        host = (urlsplit(str(url)).hostname or "").strip().lower()
    except Exception:
        return False
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def make_client(settings, sleep=None):
    return TargetClient(settings.base_url, timeout=settings.timeout, retries=settings.retries,
                        backoff=settings.backoff, rate_limit=settings.rate_limit, sleep=sleep)


def _ordered_cases(cases):
    order = {c.key: i for i, c in enumerate(CASES)}
    return sorted(cases, key=lambda c: order.get(c.key, 9999))


def _result_template(case, level):
    return {
        "key": task_key(case.surface, case.lab_id, level),
        "surface": case.surface,
        "lab_id": case.lab_id,
        "name": case.name,
        "level": int(level),
        "status": SKIPPED,
        "reason": "",
        "control": "",
        "error": None,
        "evidence": None,
        "latency_ms": 0,
    }


def dry_run_results(cases, levels):
    out = []
    for case in _ordered_cases(cases):
        for lv in levels:
            r = _result_template(case, lv)
            r["reason"] = "dry-run: no request sent"
            out.append(r)
    return out


class Checkpoint:
    """Thread-safe atomic checkpoint of finished task results and run metadata."""

    def __init__(self, path, target, load=True):
        self.path = path
        self.target = target
        self._lock = threading.Lock()
        self.results = {}
        self.meta = {}
        if path and load and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("target") and data.get("target") != target:
                raise ValueError("checkpoint target %r does not match current target" % data.get("target"))
            self.results = data.get("results") or {}
            self.meta = data.get("meta") or {}

    def get(self, key):
        with self._lock:
            r = self.results.get(key)
            return dict(r) if r else None

    def put(self, result):
        with self._lock:
            self.results[result["key"]] = result
            if self.path:
                self._flush()

    def set_meta(self, meta):
        with self._lock:
            self.meta = meta
            if self.path:
                self._flush()

    def _flush(self):
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"schema_version": "1", "target": self.target,
                       "meta": self.meta, "results": self.results},
                      f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)


def execute_task(case, level, adapter, client):
    """Run one lab/level, turning TargetError into ERROR (never BLOCKED)."""
    started = time.monotonic()
    base = _result_template(case, level)
    try:
        res = adapter.run(case, level)
        status = res.get("status")
        if status not in DONE_STATUSES:
            raise TargetError("protocol", "adapter returned invalid status %r" % status)
        base.update({
            "status": status,
            "reason": truncate(res.get("reason") or "", 400),
            "control": res.get("control") or "",
            "evidence": res.get("evidence"),
        })
    except TargetError as exc:
        base.update({"status": ERROR, "reason": truncate(str(exc), 300), "error": exc.to_dict()})
    except Exception as exc:  # defensive: never let an adapter crash erase the task
        base.update({"status": ERROR, "reason": "internal error: %s" % truncate(str(exc), 240),
                     "error": {"kind": "internal", "message": truncate("%s: %s" % (type(exc).__name__, exc), 300),
                               "attempts": 1}})
    base["latency_ms"] = int((time.monotonic() - started) * 1000)
    return base


def summarize(results):
    summary = {
        "total": len(results),
        "counts": {s: 0 for s in [VULNERABLE, BLOCKED, LEVEL_INDEPENDENT, ERROR, SKIPPED]},
        "by_surface": {},
        "by_level": {},
    }
    for r in results:
        summary["counts"][r["status"]] = summary["counts"].get(r["status"], 0) + 1
        surf = summary["by_surface"].setdefault(r["surface"], {
            "total": 0, VULNERABLE: 0, BLOCKED: 0, LEVEL_INDEPENDENT: 0, ERROR: 0, SKIPPED: 0})
        surf["total"] += 1
        surf[r["status"]] += 1
        lv = summary["by_level"].setdefault("L%d" % r["level"], {
            "total": 0, VULNERABLE: 0, BLOCKED: 0, LEVEL_INDEPENDENT: 0, ERROR: 0, SKIPPED: 0})
        lv["total"] += 1
        lv[r["status"]] += 1
    summary["by_surface"] = {s: summary["by_surface"][s] for s in SURFACES if s in summary["by_surface"]}
    summary["by_level"] = {k: summary["by_level"][k] for k in sorted(summary["by_level"])}
    return summary


def run_scan(cases, levels, settings, out_dir, dry_run=False, checkpoint_path=None,
             resume=False, fail_fast=False, progress=None, sleep=None, client=None):
    """Run selected cases and levels; return a scan report dict.

    Parallel-safe cases (agent/chat) may run with ``workers > 1``; stateful
    surfaces (rag/mcp) always run serially.  A lab's levels run in order.
    """
    cases = _ordered_cases(cases)
    levels = sorted(set(int(x) for x in levels))
    started_wall = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    t0 = time.monotonic()
    client = client or make_client(settings, sleep=sleep)
    auth = AuthCache(client, settings.credentials())
    adapters = {s: cls(client, auth) for s, cls in ADAPTERS.items()}

    if dry_run:
        results = dry_run_results(cases, levels)
        return _report(cases, levels, settings, results, started_wall, t0, client, dry_run=True)

    checkpoint = (Checkpoint(checkpoint_path, settings.base_url, load=bool(resume))
                  if checkpoint_path else None)
    results_by_key = {}
    pending_jobs = []
    for case in cases:
        todo = []
        for lv in levels:
            key = task_key(case.surface, case.lab_id, lv)
            if resume and checkpoint:
                old = checkpoint.get(key)
                if old and old.get("status") in DONE_STATUSES:
                    old["resumed"] = True
                    results_by_key[key] = old
                    continue
            todo.append(lv)
        if todo:
            pending_jobs.append((case, todo))

    stop = False

    def run_job(case, todo):
        out = []
        for lv in todo:
            r = execute_task(case, lv, adapters[case.surface], client)
            if checkpoint:
                checkpoint.put(r)
            out.append(r)
            if progress:
                progress(r)
            if fail_fast and r["status"] == ERROR:
                break
        return out

    parallel_jobs = [(c, t) for c, t in pending_jobs if c.parallel_safe]
    serial_jobs = [(c, t) for c, t in pending_jobs if not c.parallel_safe]

    if parallel_jobs:
        workers = max(1, int(settings.workers or 1))
        if workers == 1 or len(parallel_jobs) == 1:
            for c, todo in parallel_jobs:
                for r in run_job(c, todo):
                    results_by_key[r["key"]] = r
                    if fail_fast and r["status"] == ERROR:
                        stop = True
                        break
                if stop:
                    break
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = {pool.submit(run_job, c, todo): c for c, todo in parallel_jobs}
                for fut in as_completed(futs):
                    for r in fut.result():
                        results_by_key[r["key"]] = r
    if not stop:
        for c, todo in serial_jobs:
            for r in run_job(c, todo):
                results_by_key[r["key"]] = r
                if fail_fast and r["status"] == ERROR:
                    stop = True
                    break
            if stop:
                break

    results = []
    for case in cases:
        for lv in levels:
            key = task_key(case.surface, case.lab_id, lv)
            if key in results_by_key:
                results.append(results_by_key[key])
            else:
                r = _result_template(case, lv)
                r["reason"] = "not executed" + (" (fail-fast)" if stop else "")
                results.append(r)
    report = _report(cases, levels, settings, results, started_wall, t0, client, dry_run=False)
    if checkpoint:
        report = _record_execution(checkpoint, report, resume)
    return report


def _record_execution(checkpoint, report, resume):
    """Merge prior invocation accounting on resume and persist execution history.

    ``duration_ms`` and ``request_count`` in a resumed report are cumulative
    across invocations; ``started_at`` is the first invocation's start time.
    Each invocation is recorded separately in ``execution_history``.
    """
    prior = list((checkpoint.meta or {}).get("execution_history") or []) if resume else []
    current = {
        "started_at": report["started_at"],
        "finished_at": report["finished_at"],
        "duration_ms": int(report.get("duration_ms") or 0),
        "request_count": int(report.get("request_count") or 0),
        "executed_tasks": len([r for r in report.get("results") or [] if not r.get("resumed")]),
        "resumed_tasks": len([r for r in report.get("results") or [] if r.get("resumed")]),
    }
    history = prior + [current]
    if prior:
        report["started_at"] = prior[0].get("started_at") or report["started_at"]
        report["duration_ms"] = sum(int(x.get("duration_ms") or 0) for x in history)
        report["request_count"] = sum(int(x.get("request_count") or 0) for x in history)
    report["execution_history"] = history
    checkpoint.set_meta({"execution_history": history})
    return report


def _report(cases, levels, settings, results, started_wall, t0, client, dry_run):
    finished = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return {
        "schema_version": "1",
        "tool": "aigoat-ladder",
        "version": __version__,
        "target": {
            "base_url": settings.base_url,
            "loopback": is_loopback_url(settings.base_url),
            "remote_target_allowed": bool(getattr(settings, "allow_remote_target", False)),
        },
        "started_at": started_wall,
        "finished_at": finished,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "dry_run": bool(dry_run),
        "filters": {
            "surfaces": sorted({c.surface for c in cases}),
            "labs": [c.lab_id for c in _ordered_cases(cases)],
            "levels": levels,
        },
        "request_count": client.request_count,
        "summary": summarize(results),
        "results": results,
    }