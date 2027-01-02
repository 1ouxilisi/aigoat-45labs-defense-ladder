"""Compare two verified evidence bundles offline.

``bundle-diff`` loads two deterministic evidence ZIPs produced by
``aigoat-ladder bundle``, verifies both with ``verify-bundle`` semantics, and
classifies every payload path as added, removed, changed or unchanged.
Reports can be rendered as text, JSON, Markdown, a self-contained HTML page,
SARIF 2.1.0 or JUnit XML, and the output directory always receives the full
five-file CI report pack. Gate modes cover any difference (``--fail-on-changes``),
payload-content changes only (``--fail-on-content-changes``) and removed files
only (``--fail-on-removed``).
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
from .bundle import BundleVerificationError, load_verified_bundle
from .models import EXIT_GATE_FAILED, EXIT_OK


def _now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _e(value):
    return html.escape(str(value), quote=True)


def _fmt_delta(delta):
    return "+%d" % delta if delta >= 0 else str(delta)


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


def _load_side(path, label, side_name):
    try:
        verify_result, manifest = load_verified_bundle(path)
    except BundleVerificationError as exc:
        detail = "; ".join(exc.result.get("errors") or []) or "unknown verification error"
        raise ValueError("%s bundle failed verification: %s" % (side_name, detail))
    entries = manifest["entries"]
    return {
        "path": verify_result["bundle"],
        "label": label or os.path.basename(verify_result["bundle"]) or verify_result["bundle"],
        "sha256": verify_result["sha256"],
        "bundle_bytes": os.path.getsize(verify_result["bundle"]),
        "bundle_format": manifest["bundle_format"],
        "bundle_version": manifest["version"],
        "file_count": manifest["file_count"],
        "total_bytes": manifest["total_bytes"],
    }, entries


def compare_bundle_files(left_path, right_path, left_label=None, right_label=None):
    """Verify two evidence bundles and return a structured diff result dict."""
    left, left_entries = _load_side(left_path, left_label, "left")
    right, right_entries = _load_side(right_path, right_label, "right")
    left_map = {item["path"]: item for item in left_entries}
    right_map = {item["path"]: item for item in right_entries}

    added = [
        {"path": path, "size": right_map[path]["size"], "sha256": right_map[path]["sha256"]}
        for path in sorted(set(right_map) - set(left_map))
    ]
    removed = [
        {"path": path, "size": left_map[path]["size"], "sha256": left_map[path]["sha256"]}
        for path in sorted(set(left_map) - set(right_map))
    ]
    changed = []
    unchanged_files = 0
    for path in sorted(set(left_map) & set(right_map)):
        litem, ritem = left_map[path], right_map[path]
        fields = []
        if litem["size"] != ritem["size"]:
            fields.append("size")
        if litem["sha256"] != ritem["sha256"]:
            fields.append("sha256")
        if fields:
            changed.append({
                "path": path,
                "changed_fields": fields,
                "left": {"size": litem["size"], "sha256": litem["sha256"]},
                "right": {"size": ritem["size"], "sha256": ritem["sha256"]},
            })
        else:
            unchanged_files += 1

    archive_identical = left["sha256"] == right["sha256"]
    entries_identical = not added and not removed and not changed
    if archive_identical:
        verdict = "IDENTICAL"
    elif entries_identical:
        verdict = "METADATA_ONLY"
    else:
        verdict = "CHANGED"
    total_changes = len(added) + len(removed) + len(changed)
    summary = {
        "verdict": verdict,
        "identical": archive_identical,
        "entries_identical": entries_identical,
        "archive_identical": archive_identical,
        "added": len(added),
        "removed": len(removed),
        "changed": len(changed),
        "unchanged_files": unchanged_files,
        "total_changes": total_changes,
        "file_count_left": left["file_count"],
        "file_count_right": right["file_count"],
        "file_count_delta": right["file_count"] - left["file_count"],
        "total_bytes_left": left["total_bytes"],
        "total_bytes_right": right["total_bytes"],
        "total_bytes_delta": right["total_bytes"] - left["total_bytes"],
    }
    return {
        "tool": "aigoat-ladder",
        "version": __version__,
        "generated_at": _now_utc(),
        "left": left,
        "right": right,
        "summary": summary,
        "added": added,
        "removed": removed,
        "changed": changed,
    }


def _render_text(result):
    s = result["summary"]
    left, right = result["left"], result["right"]
    lines = [
        "bundle-diff: %s -> %s" % (left["label"], right["label"]),
        "verdict: %s (archive_identical=%s, entries_identical=%s)" % (
            s["verdict"], "yes" if s["archive_identical"] else "no",
            "yes" if s["entries_identical"] else "no"),
        "summary: files %d -> %d (%s) · bytes %d -> %d (%s) · added=%d removed=%d changed=%d unchanged=%d" % (
            s["file_count_left"], s["file_count_right"], _fmt_delta(s["file_count_delta"]),
            s["total_bytes_left"], s["total_bytes_right"], _fmt_delta(s["total_bytes_delta"]),
            s["added"], s["removed"], s["changed"], s["unchanged_files"]),
        "left: %s sha256=%s bytes=%d version=%s" % (
            left["path"], left["sha256"], left["bundle_bytes"], left["bundle_version"]),
        "right: %s sha256=%s bytes=%d version=%s" % (
            right["path"], right["sha256"], right["bundle_bytes"], right["bundle_version"]),
    ]
    if result["added"]:
        lines.append("added files:")
        for item in result["added"]:
            lines.append("  [ADDED] %s (%d bytes, sha256 %s)" % (
                item["path"], item["size"], item["sha256"]))
    if result["removed"]:
        lines.append("removed files:")
        for item in result["removed"]:
            lines.append("  [REMOVED] %s (%d bytes, sha256 %s)" % (
                item["path"], item["size"], item["sha256"]))
    if result["changed"]:
        lines.append("changed files:")
        for item in result["changed"]:
            parts = []
            if "size" in item["changed_fields"]:
                parts.append("size %d -> %d" % (
                    item["left"]["size"], item["right"]["size"]))
            if "sha256" in item["changed_fields"]:
                parts.append("sha256 %s -> %s" % (
                    item["left"]["sha256"], item["right"]["sha256"]))
            lines.append("  [CHANGED] %s — %s" % (item["path"], "; ".join(parts)))
    return "\n".join(lines) + "\n"


def _render_markdown(result):
    s = result["summary"]
    left, right = result["left"], result["right"]
    lines = [
        "# AIGoat Evidence Bundle Diff",
        "",
        "**Verdict: %s** — added %d · removed %d · changed %d · unchanged %d" % (
            s["verdict"], s["added"], s["removed"], s["changed"], s["unchanged_files"]),
        "",
        "| Metric | Left | Right | Delta |",
        "| --- | --- | --- | --- |",
        "| Label | %s | %s | — |" % (_md(left["label"]), _md(right["label"])),
        "| SHA256 | `%s` | `%s` | %s |" % (
            left["sha256"], right["sha256"],
            "same" if s["archive_identical"] else "differs"),
        "| Bundle bytes | %d | %d | %s |" % (
            left["bundle_bytes"], right["bundle_bytes"],
            _fmt_delta(right["bundle_bytes"] - left["bundle_bytes"])),
        "| Files | %d | %d | %s |" % (
            s["file_count_left"], s["file_count_right"], _fmt_delta(s["file_count_delta"])),
        "| Payload bytes | %d | %d | %s |" % (
            s["total_bytes_left"], s["total_bytes_right"], _fmt_delta(s["total_bytes_delta"])),
        "| Bundle version | %s | %s | — |" % (
            _md(left["bundle_version"]), _md(right["bundle_version"])),
        "",
        "## Added files",
        "",
    ]
    if result["added"]:
        lines += ["| Path | Size | SHA256 |", "| --- | ---: | --- |"]
        for item in result["added"]:
            lines.append("| `%s` | %d | `%s` |" % (
                _md(item["path"]), item["size"], item["sha256"]))
    else:
        lines.append("No added files.")
    lines += ["", "## Removed files", ""]
    if result["removed"]:
        lines += ["| Path | Size | SHA256 |", "| --- | ---: | --- |"]
        for item in result["removed"]:
            lines.append("| `%s` | %d | `%s` |" % (
                _md(item["path"]), item["size"], item["sha256"]))
    else:
        lines.append("No removed files.")
    lines += ["", "## Changed files", ""]
    if result["changed"]:
        lines += [
            "| Path | Changed fields | Left size | Right size | Left SHA256 | Right SHA256 |",
            "| --- | --- | ---: | ---: | --- | --- |",
        ]
        for item in result["changed"]:
            lines.append("| `%s` | %s | %d | %d | `%s` | `%s` |" % (
                _md(item["path"]), ", ".join(item["changed_fields"]),
                item["left"]["size"], item["right"]["size"],
                item["left"]["sha256"], item["right"]["sha256"]))
    else:
        lines.append("No changed files.")
    lines += [
        "",
        "> Verdicts: `IDENTICAL` means the two archive SHA256 digests match; "
        "`METADATA_ONLY` means payload entries match but archive bytes differ "
        "(for example a different manifest tool version); `CHANGED` means at "
        "least one file was added, removed or modified.",
        "",
    ]
    return "\n".join(lines)


def _render_html(result):
    s = result["summary"]
    left, right = result["left"], result["right"]
    verdict_css = {
        "IDENTICAL": "good",
        "METADATA_ONLY": "warn",
        "CHANGED": "bad",
    }.get(s["verdict"], "neutral")
    rows = []
    for item in result["added"]:
        rows.append(
            '<tr data-action="added"><td><span class="badge warn">ADDED</span></td>'
            '<td><code>%s</code></td><td>—</td><td>%d</td><td>—</td>'
            '<td><code>%s</code></td></tr>' % (
                _e(item["path"]), item["size"], _e(item["sha256"])))
    for item in result["removed"]:
        rows.append(
            '<tr data-action="removed"><td><span class="badge neutral">REMOVED</span></td>'
            '<td><code>%s</code></td><td>%d</td><td>—</td>'
            '<td><code>%s</code></td><td>—</td></tr>' % (
                _e(item["path"]), item["size"], _e(item["sha256"])))
    for item in result["changed"]:
        left_size = str(item["left"]["size"]) if "size" in item["changed_fields"] else "%d (same)" % item["left"]["size"]
        right_size = str(item["right"]["size"]) if "size" in item["changed_fields"] else "%d (same)" % item["right"]["size"]
        left_sha = item["left"]["sha256"]
        right_sha = item["right"]["sha256"]
        if "sha256" not in item["changed_fields"]:
            left_sha = right_sha = "%s (same)" % left_sha
        rows.append(
            '<tr data-action="changed"><td><span class="badge bad">CHANGED</span></td>'
            '<td><code>%s</code></td><td>%s</td><td>%s</td>'
            '<td><code>%s</code></td><td><code>%s</code></td></tr>' % (
                _e(item["path"]), _e(left_size), _e(right_size),
                _e(left_sha), _e(right_sha)))
    rows_html = "".join(rows) or (
        '<tr><td colspan="6" class="muted">No file differences.</td></tr>')

    template = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AIGoat Evidence Bundle Diff</title>
<style>
:root{--bg:#f5f7fa;--card:#fff;--ink:#17212b;--muted:#64707d;--line:#dbe2ea;--bad:#b42318;--good:#16794a;--warn:#a15c00;--blue:#0b63c5}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{background:#0f1c2e;color:#fff;padding:26px 32px}header h1{margin:0 0 6px;font-size:24px}header .sub{color:#b9c7d8;font-size:13px}
main{max-width:1360px;margin:0 auto;padding:22px 24px 48px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px;margin-bottom:18px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}.card .n{font-size:24px;font-weight:700}.card .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.card.bad .n{color:var(--bad)}.card.good .n{color:var(--good)}.card.warn .n{color:var(--warn)}.card.neutral .n{color:#39516f}.card.blue .n{color:var(--blue)}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:18px}h2{margin:0 0 12px;font-size:16px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:8px 9px;text-align:left;vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.03em}
.badge{display:inline-block;border-radius:999px;padding:2px 8px;font-size:11px;font-weight:700;white-space:nowrap}.badge.bad{background:#fee4e2;color:var(--bad)}.badge.good{background:#dcfae6;color:var(--good)}.badge.neutral{background:#e8eef6;color:#39516f}.badge.warn{background:#fff0d6;color:var(--warn)}.badge.muted{background:#eef1f4;color:var(--muted)}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px}select,input{padding:7px 9px;border:1px solid var(--line);border-radius:7px;font:inherit;background:#fff}input{min-width:280px}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px;overflow-wrap:anywhere}.meta{display:grid;grid-template-columns:max-content 1fr;gap:5px 14px;margin:0}.meta dt{color:var(--muted)}.meta dd{margin:0;overflow-wrap:anywhere}
.muted{color:var(--muted)}.foot{color:var(--muted);font-size:12px;margin-top:10px}.hidden{display:none}
</style></head><body>
<header><h1>AIGoat Evidence Bundle Diff</h1><div class="sub">aigoat-ladder v__VER__ · __LEFT_LABEL__ → __RIGHT_LABEL__ · generated __GENERATED__</div></header>
<main>
<div class="cards">
<div class="card __VERDICT_CSS__"><div class="n">__VERDICT__</div><div class="l">Verdict</div></div>
<div class="card warn"><div class="n">__ADDED__</div><div class="l">Added files</div></div>
<div class="card neutral"><div class="n">__REMOVED__</div><div class="l">Removed files</div></div>
<div class="card bad"><div class="n">__CHANGED__</div><div class="l">Changed files</div></div>
<div class="card good"><div class="n">__UNCHANGED__</div><div class="l">Unchanged files</div></div>
<div class="card"><div class="n">__FILE_DELTA__</div><div class="l">File count delta</div></div>
<div class="card"><div class="n">__BYTE_DELTA__</div><div class="l">Payload byte delta</div></div>
</div>
<section><h2>Bundle metadata</h2><dl class="meta">
<dt>Left</dt><dd><b>__LEFT_LABEL__</b> — <code>__LEFT_PATH__</code></dd>
<dt>Left sha256 · files · bytes</dt><dd><code>__LEFT_SHA__</code> · __LEFT_FILES__ files · __LEFT_BYTES__ bytes · v__LEFT_VERSION__</dd>
<dt>Right</dt><dd><b>__RIGHT_LABEL__</b> — <code>__RIGHT_PATH__</code></dd>
<dt>Right sha256 · files · bytes</dt><dd><code>__RIGHT_SHA__</code> · __RIGHT_FILES__ files · __RIGHT_BYTES__ bytes · v__RIGHT_VERSION__</dd>
<dt>Archive bytes</dt><dd>__LEFT_ARCHIVE_BYTES__ → __RIGHT_ARCHIVE_BYTES__</dd>
<dt>Generated</dt><dd>__GENERATED__</dd>
</dl></section>
<section><h2>File changes</h2>
<div class="toolbar"><select id="f-action"><option value="">All actions</option><option value="added">Added</option><option value="removed">Removed</option><option value="changed">Changed</option></select><input id="f-search" placeholder="Search path or SHA256"></div>
<table><thead><tr><th>Action</th><th>Path</th><th>Left size</th><th>Right size</th><th>Left SHA256</th><th>Right SHA256</th></tr></thead><tbody id="file-rows">__FILE_ROWS__</tbody></table></section>
<p class="foot">Verdicts: <b>IDENTICAL</b> means the two archive SHA256 digests match; <b>METADATA_ONLY</b> means payload entries match but archive bytes differ (for example a different manifest tool version); <b>CHANGED</b> means at least one file was added, removed or modified. Both bundles are verified offline before comparison.</p>
</main>
<script>
const rows=[...document.querySelectorAll('#file-rows tr[data-action]')];
function apply(){const a=document.getElementById('f-action').value,q=document.getElementById('f-search').value.toLowerCase();
for(const r of rows){const ok=(!a||r.dataset.action===a)&&(!q||r.textContent.toLowerCase().includes(q));r.classList.toggle('hidden',!ok);}}
for(const id of ['f-action','f-search'])document.getElementById(id).addEventListener('input',apply);
</script></body></html>"""
    replacements = {
        "__VER__": _e(str(result.get("version"))),
        "__GENERATED__": _e(str(result.get("generated_at"))),
        "__LEFT_LABEL__": _e(left["label"]),
        "__RIGHT_LABEL__": _e(right["label"]),
        "__LEFT_PATH__": _e(left["path"]),
        "__RIGHT_PATH__": _e(right["path"]),
        "__LEFT_SHA__": _e(left["sha256"]),
        "__RIGHT_SHA__": _e(right["sha256"]),
        "__LEFT_FILES__": str(left["file_count"]),
        "__RIGHT_FILES__": str(right["file_count"]),
        "__LEFT_BYTES__": str(left["total_bytes"]),
        "__RIGHT_BYTES__": str(right["total_bytes"]),
        "__LEFT_VERSION__": _e(left["bundle_version"]),
        "__RIGHT_VERSION__": _e(right["bundle_version"]),
        "__LEFT_ARCHIVE_BYTES__": str(left["bundle_bytes"]),
        "__RIGHT_ARCHIVE_BYTES__": str(right["bundle_bytes"]),
        "__VERDICT__": _e(s["verdict"]),
        "__VERDICT_CSS__": verdict_css,
        "__ADDED__": str(s["added"]),
        "__REMOVED__": str(s["removed"]),
        "__CHANGED__": str(s["changed"]),
        "__UNCHANGED__": str(s["unchanged_files"]),
        "__FILE_DELTA__": _e(_fmt_delta(s["file_count_delta"])),
        "__BYTE_DELTA__": _e(_fmt_delta(s["total_bytes_delta"])),
        "__FILE_ROWS__": rows_html,
    }
    return re.sub(r"__[A-Z0-9_]+__", lambda m: replacements.get(m.group(0), m.group(0)), template)


_BUNDLE_DIFF_SARIF_RULES = [
    ("added", "AIGOAT-BUNDLE-DIFF-FILE-ADDED", "BundleDiffFileAdded",
     "A file was added to the evidence bundle"),
    ("removed", "AIGOAT-BUNDLE-DIFF-FILE-REMOVED", "BundleDiffFileRemoved",
     "A file was removed from the evidence bundle"),
    ("changed", "AIGOAT-BUNDLE-DIFF-FILE-CHANGED", "BundleDiffFileChanged",
     "A file in the evidence bundle was changed"),
    ("metadata_only", "AIGOAT-BUNDLE-DIFF-METADATA-ONLY", "BundleDiffMetadataOnly",
     "Bundle archive metadata differs while payload entries are identical"),
]
_BUNDLE_DIFF_SARIF_RULE_MAP = {r[0]: (i, r[1]) for i, r in enumerate(_BUNDLE_DIFF_SARIF_RULES)}


def _bundle_diff_mode(fail_on_changes, fail_on_content_changes, fail_on_removed):
    modes = []
    if fail_on_changes:
        modes.append("changes")
    if fail_on_content_changes:
        modes.append("content-changes")
    if fail_on_removed:
        modes.append("removed")
    return "+".join(modes) if modes else "report-only"


def _bundle_diff_item_violation(category, item):
    path = str(item.get("path") or "")
    if category == "added":
        size = int(item.get("size") or 0)
        sha = str(item.get("sha256") or "")
        return {
            "category": "added",
            "key": path,
            "path": path,
            "message": "added file: %s (%d bytes, sha256 %s)" % (path, size, sha),
            "detailText": "path=%s size=%d sha256=%s" % (path, size, sha),
            "properties": {"path": path, "size": size, "sha256": sha},
        }
    if category == "removed":
        size = int(item.get("size") or 0)
        sha = str(item.get("sha256") or "")
        return {
            "category": "removed",
            "key": path,
            "path": path,
            "message": "removed file: %s (%d bytes, sha256 %s)" % (path, size, sha),
            "detailText": "path=%s size=%d sha256=%s" % (path, size, sha),
            "properties": {"path": path, "size": size, "sha256": sha},
        }
    fields = list(item.get("changed_fields") or [])
    left = item.get("left") or {}
    right = item.get("right") or {}
    bits = []
    if "size" in fields:
        bits.append("size %d -> %d" % (int(left.get("size") or 0), int(right.get("size") or 0)))
    if "sha256" in fields:
        bits.append("sha256 %s -> %s" % (left.get("sha256") or "", right.get("sha256") or ""))
    detail = "; ".join(bits) or "content changed"
    return {
        "category": "changed",
        "key": path,
        "path": path,
        "message": "changed file: %s (%s)" % (path, detail),
        "detailText": "path=%s changed_fields=%s left_size=%d right_size=%d left_sha256=%s right_sha256=%s" % (
            path, ",".join(fields), int(left.get("size") or 0), int(right.get("size") or 0),
            left.get("sha256") or "", right.get("sha256") or ""),
        "properties": {
            "path": path,
            "changedFields": fields,
            "leftFileSize": int(left.get("size") or 0),
            "rightFileSize": int(right.get("size") or 0),
            "leftFileSha256": left.get("sha256") or "",
            "rightFileSha256": right.get("sha256") or "",
        },
    }


def bundle_diff_violations(result, fail_on_changes=None, fail_on_content_changes=None,
                           fail_on_removed=None):
    """Return itemized bundle-diff gate violations for the enabled gate flags.

    ``--fail-on-changes`` gates any non-identical verdict, including a
    ``METADATA_ONLY`` archive difference. ``--fail-on-content-changes`` gates
    added / removed / changed payload files only. ``--fail-on-removed`` gates
    only removed payload files. Multiple flags combine by union; no flag is an
    informational report with zero violations.
    """
    gate = result.get("gate") if isinstance(result.get("gate"), dict) else {}
    if fail_on_changes is None:
        fail_on_changes = bool(gate.get("fail_on_changes"))
    if fail_on_content_changes is None:
        fail_on_content_changes = bool(gate.get("fail_on_content_changes"))
    if fail_on_removed is None:
        fail_on_removed = bool(gate.get("fail_on_removed"))
    summary = result.get("summary") or {}
    include_content = bool(fail_on_changes or fail_on_content_changes)
    items = []
    if include_content:
        for item in result.get("added") or []:
            items.append(_bundle_diff_item_violation("added", item))
    if include_content or fail_on_removed:
        for item in result.get("removed") or []:
            items.append(_bundle_diff_item_violation("removed", item))
    if include_content:
        for item in result.get("changed") or []:
            items.append(_bundle_diff_item_violation("changed", item))
    if (fail_on_changes and not summary.get("archive_identical", True)
            and summary.get("entries_identical", False)):
        left = result.get("left") or {}
        right = result.get("right") or {}
        lsha = str(left.get("sha256") or "")
        rsha = str(right.get("sha256") or "")
        unchanged = int(summary.get("unchanged_files", 0) or 0)
        items.append({
            "category": "metadata_only",
            "key": "archive",
            "path": "archive",
            "message": "archive metadata differs but payload entries are identical",
            "detailText": "archive_sha256=%s->%s entries=%d" % (lsha, rsha, unchanged),
            "properties": {
                "path": "archive",
                "leftSha256": lsha,
                "rightSha256": rsha,
                "unchangedFiles": unchanged,
            },
        })
    return items


def prepare_bundle_diff_result(result, fail_on_changes=False, fail_on_content_changes=False,
                               fail_on_removed=False):
    """Attach schema_version and the CI gate classification to a bundle-diff copy."""
    prepared = copy.deepcopy(result)
    prepared["schema_version"] = "1"
    summary = prepared.get("summary") or {}
    prepared["gate"] = {
        "schema_version": "1",
        "tool": "aigoat-ladder",
        "version": prepared.get("version") or __version__,
        "mode": _bundle_diff_mode(
            bool(fail_on_changes), bool(fail_on_content_changes), bool(fail_on_removed)),
        "required": bool(fail_on_changes or fail_on_content_changes or fail_on_removed),
        "fail_on_changes": bool(fail_on_changes),
        "fail_on_content_changes": bool(fail_on_content_changes),
        "fail_on_removed": bool(fail_on_removed),
        "report_verdict": summary.get("verdict") or "",
        "archive_identical": bool(summary.get("archive_identical")),
        "entries_identical": bool(summary.get("entries_identical")),
        "added": int(summary.get("added", 0) or 0),
        "removed": int(summary.get("removed", 0) or 0),
        "changed": int(summary.get("changed", 0) or 0),
        "unchanged_files": int(summary.get("unchanged_files", 0) or 0),
        "total_changes": int(summary.get("total_changes", 0) or 0),
        "generated_at": prepared.get("generated_at") or "",
        "passed": True,
        "verdict": "PASS",
        "violations": 0,
    }
    violations = bundle_diff_violations(prepared)
    prepared["gate"]["violations"] = len(violations)
    prepared["gate"]["passed"] = len(violations) == 0
    prepared["gate"]["verdict"] = "PASS" if prepared["gate"]["passed"] else "FAIL"
    return prepared


def _bundle_diff_gate_info(result):
    gate = result.get("gate") if isinstance(result.get("gate"), dict) else {}
    mode = str(gate.get("mode") or "report-only")
    passed = bool(gate.get("passed", True))
    verdict = str(gate.get("verdict") or ("PASS" if passed else "FAIL"))
    return gate, mode, passed, verdict


def render_bundle_diff_sarif(result):
    """Render bundle-diff gate violations as SARIF 2.1.0."""
    violations = bundle_diff_violations(result)
    gate, mode, passed, verdict = _bundle_diff_gate_info(result)
    rules = []
    for category, rule_id, name, description in _BUNDLE_DIFF_SARIF_RULES:
        rules.append({
            "id": rule_id,
            "name": name,
            "shortDescription": {"text": description},
            "fullDescription": {"text": (
                "An aigoat-ladder evidence bundle diff gate failure (%s). Only itemized "
                "gate-failing changes are emitted; a PASS gate produces zero results." % category
            )},
            "helpUri": "https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/PRODUCTION.md",
            "defaultConfiguration": {"level": "error"},
            "properties": {"tags": ["security", "aigoat", "bundle-diff", category]},
        })
    left = result.get("left") or {}
    right = result.get("right") or {}
    summary = result.get("summary") or {}
    sarif_results = []
    for violation in violations:
        category = str(violation.get("category") or "changed")
        if category in _BUNDLE_DIFF_SARIF_RULE_MAP:
            idx, rule_id = _BUNDLE_DIFF_SARIF_RULE_MAP[category]
        else:
            idx, rule_id = 0, "AIGOAT-BUNDLE-DIFF-UNKNOWN"
        path = str(violation.get("path") or violation.get("key") or "")
        props = {
            "category": category,
            "path": path,
            "gateMode": mode,
            "leftLabel": left.get("label") or "",
            "rightLabel": right.get("label") or "",
            "leftSha256": left.get("sha256") or "",
            "rightSha256": right.get("sha256") or "",
        }
        props.update(violation.get("properties") or {})
        sarif_results.append({
            "ruleId": rule_id,
            "ruleIndex": idx,
            "kind": "fail",
            "level": "error",
            "message": {"text": "bundle-diff: %s" % (violation.get("message") or "")},
            "locations": [{
                "logicalLocations": [{
                    "name": "bundle-diff: %s" % path,
                    "fullyQualifiedName": "bundle-diff:%s->%s#%s" % (
                        left.get("label") or "", right.get("label") or "", path),
                    "kind": "aigoat-bundle-diff-item",
                }]
            }],
            "partialFingerprints": {
                "aigoatBundleDiffViolation/v1": "%s:%s" % (category, path),
            },
            "properties": props,
        })
    common_props = {
        "passed": passed,
        "verdict": verdict,
        "gateMode": mode,
        "reportVerdict": summary.get("verdict") or "",
        "archiveIdentical": bool(summary.get("archive_identical")),
        "entriesIdentical": bool(summary.get("entries_identical")),
        "failOnChanges": bool(gate.get("fail_on_changes")),
        "failOnContentChanges": bool(gate.get("fail_on_content_changes")),
        "failOnRemoved": bool(gate.get("fail_on_removed")),
        "leftLabel": left.get("label") or "",
        "leftSha256": left.get("sha256") or "",
        "rightLabel": right.get("label") or "",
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
            "automationDetails": {"id": "aigoat-ladder/bundle-diff"},
            "properties": dict(common_props),
            "results": sarif_results,
        }],
    }
    return json.dumps(sarif, ensure_ascii=False, indent=2) + "\n"


def render_bundle_diff_junit(result):
    """Render bundle-diff gate violations as JUnit XML for CI test panels."""
    violations = bundle_diff_violations(result)
    gate, mode, passed, verdict = _bundle_diff_gate_info(result)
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
        "name": "aigoat-ladder.bundle-diff",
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
        ("left_label", left.get("label") or ""),
        ("left_sha256", left.get("sha256") or ""),
        ("right_label", right.get("label") or ""),
        ("right_sha256", right.get("sha256") or ""),
        ("verdict", verdict),
        ("report_verdict", summary.get("verdict") or ""),
        ("gate_mode", mode),
        ("passed", "true" if passed else "false"),
        ("fail_on_changes", "true" if gate.get("fail_on_changes") else "false"),
        ("fail_on_content_changes", "true" if gate.get("fail_on_content_changes") else "false"),
        ("fail_on_removed", "true" if gate.get("fail_on_removed") else "false"),
        ("archive_identical", "true" if summary.get("archive_identical") else "false"),
        ("entries_identical", "true" if summary.get("entries_identical") else "false"),
        ("added", summary.get("added", 0)),
        ("removed", summary.get("removed", 0)),
        ("changed", summary.get("changed", 0)),
        ("unchanged_files", summary.get("unchanged_files", 0)),
        ("total_changes", summary.get("total_changes", 0)),
        ("file_count_left", summary.get("file_count_left", 0)),
        ("file_count_right", summary.get("file_count_right", 0)),
        ("total_bytes_left", summary.get("total_bytes_left", 0)),
        ("total_bytes_right", summary.get("total_bytes_right", 0)),
        ("generated_at", result.get("generated_at") or ""),
    ):
        ET.SubElement(props, "property", {"name": str(k), "value": str(v)})
    if violations:
        for violation in violations:
            category = str(violation.get("category") or "changed")
            path = str(violation.get("path") or violation.get("key") or "")
            tc = ET.SubElement(suite, "testcase", {
                "classname": "aigoat-ladder.bundle-diff",
                "name": "bundle-diff.%s[%s]" % (category, path),
                "time": "0.000",
            })
            failure = ET.SubElement(tc, "failure", {
                "type": category,
                "message": str(violation.get("message") or ""),
            })
            failure.text = "path=%s gate_mode=%s left=%s right=%s; %s" % (
                path, mode, left.get("label") or "", right.get("label") or "",
                violation.get("detailText") or "")
    elif passed:
        tc = ET.SubElement(suite, "testcase", {
            "classname": "aigoat-ladder.bundle-diff",
            "name": "bundle-diff.gate",
            "time": "0.000",
        })
        ET.SubElement(tc, "system-out").text = (
            "PASS: verdict=%s gate_mode=%s added=%d removed=%d changed=%d "
            "unchanged=%d total_changes=%d" % (
                summary.get("verdict") or "", mode,
                int(summary.get("added", 0) or 0),
                int(summary.get("removed", 0) or 0),
                int(summary.get("changed", 0) or 0),
                int(summary.get("unchanged_files", 0) or 0),
                int(summary.get("total_changes", 0) or 0)))
    else:
        tc = ET.SubElement(suite, "testcase", {
            "classname": "aigoat-ladder.bundle-diff",
            "name": "bundle-diff.gate",
            "time": "0.000",
        })
        failure = ET.SubElement(tc, "failure", {
            "type": "gate",
            "message": "bundle-diff gate failed without itemized violations",
        })
        failure.text = "verdict=%s" % verdict
    if hasattr(ET, "indent"):
        ET.indent(suite)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n"


def render_bundle_diff(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        return _render_markdown(result)
    if fmt == "html":
        return _render_html(result)
    if fmt == "text":
        return _render_text(result)
    if fmt == "sarif":
        return render_bundle_diff_sarif(result)
    if fmt == "junit":
        return render_bundle_diff_junit(result)
    raise ValueError("unknown bundle-diff format: %r" % fmt)


def write_bundle_diff(result, out_dir, force=False):
    """Write bundle-diff.json/.md/.html/.sarif/.junit.xml atomically into out_dir."""
    if os.path.exists(out_dir):
        if not os.path.isdir(out_dir):
            raise ValueError(
                "bundle-diff output path exists and is not a directory: %s" % out_dir)
        if os.listdir(out_dir) and not force:
            raise ValueError(
                "bundle-diff output directory is not empty: %s (use --force to overwrite)" % out_dir)
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "json": os.path.join(out_dir, "bundle-diff.json"),
        "md": os.path.join(out_dir, "bundle-diff.md"),
        "html": os.path.join(out_dir, "bundle-diff.html"),
        "sarif": os.path.join(out_dir, "bundle-diff.sarif"),
        "junit": os.path.join(out_dir, "bundle-diff.junit.xml"),
    }
    _write_text_atomic(paths["json"], render_bundle_diff(result, "json"))
    _write_text_atomic(paths["md"], render_bundle_diff(result, "md"))
    _write_text_atomic(paths["html"], render_bundle_diff(result, "html"))
    _write_text_atomic(paths["sarif"], render_bundle_diff(result, "sarif"))
    _write_text_atomic(paths["junit"], render_bundle_diff(result, "junit"))
    return paths


def bundle_diff_exit_code(result, fail_on_changes=False, fail_on_content_changes=False,
                          fail_on_removed=False):
    if fail_on_changes or fail_on_content_changes or fail_on_removed:
        violations = bundle_diff_violations(
            result, fail_on_changes=fail_on_changes,
            fail_on_content_changes=fail_on_content_changes,
            fail_on_removed=fail_on_removed)
        if violations:
            return EXIT_GATE_FAILED
    return EXIT_OK
