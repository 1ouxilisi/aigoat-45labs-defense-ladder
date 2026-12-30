"""Compare two verified evidence bundles offline.

``bundle-diff`` loads two deterministic evidence ZIPs produced by
``aigoat-ladder bundle``, verifies both with ``verify-bundle`` semantics, and
classifies every payload path as added, removed, changed or unchanged.
Reports can be rendered as text, JSON, Markdown or a self-contained HTML page
with client-side filtering, and ``--fail-on-changes`` turns any difference into
exit code 1 for CI gates.
"""

from __future__ import annotations

import html
import json
import os
import re
import time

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


def render_bundle_diff(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        return _render_markdown(result)
    if fmt == "html":
        return _render_html(result)
    if fmt == "text":
        return _render_text(result)
    raise ValueError("unknown bundle-diff format: %r" % fmt)


def write_bundle_diff(result, out_dir, force=False):
    """Write bundle-diff.json, bundle-diff.md and bundle-diff.html atomically."""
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
    }
    _write_text_atomic(paths["json"], render_bundle_diff(result, "json"))
    _write_text_atomic(paths["md"], render_bundle_diff(result, "md"))
    _write_text_atomic(paths["html"], render_bundle_diff(result, "html"))
    return paths


def bundle_diff_exit_code(result, fail_on_changes=False):
    if fail_on_changes and result["summary"]["verdict"] != "IDENTICAL":
        return EXIT_GATE_FAILED
    return EXIT_OK