"""Deterministic evidence bundles for ``aigoat-ladder``.

``bundle`` collects report files and directories into a reproducible ZIP with
a machine-readable ``manifest.json`` and a ``SHA256SUMS.txt`` index.
``verify-bundle`` validates a bundle offline: path safety, manifest structure,
payload sizes / SHA256 digests, checksum index consistency, and (optionally) a
caller-pinned SHA256 of the whole archive.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
import zipfile

from . import __version__
from .models import EXIT_GATE_FAILED, EXIT_OK

BUNDLE_FORMAT = 1
RESERVED_FILES = ("manifest.json", "SHA256SUMS.txt")
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_SUMS_BYTES = 16 * 1024 * 1024
MAX_ENTRIES = 20000
_ZIP_DATE = (2000, 1, 1, 0, 0, 0)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_UNSAFE_NAME_RE = re.compile(r"[\x00-\x1f\\:*?\"<>|]")


class BundleVerificationError(Exception):
    """Raised when a bundle fails offline verification.

    The ``result`` attribute holds the full ``verify_bundle`` result dict so
    callers can report the failed checks and still return a gate exit code.
    """

    def __init__(self, result):
        super().__init__("bundle verification failed")
        self.result = result


def _now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _validate_arcname(name):
    if not isinstance(name, str) or not name:
        raise ValueError("empty bundle path")
    if name.endswith("/"):
        raise ValueError("directory entries are not allowed: %s" % name)
    if name.startswith("/") or _UNSAFE_NAME_RE.search(name):
        raise ValueError("unsafe bundle path: %s" % name)
    for part in name.split("/"):
        if part in ("", ".", ".."):
            raise ValueError("unsafe bundle path: %s" % name)


def _zip_info(arcname):
    info = zipfile.ZipInfo(arcname, date_time=_ZIP_DATE)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = (0o100644 & 0xFFFF) << 16
    info.internal_attr = 0
    return info


def _write_bytes_atomic(path, data):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp-%d" % os.getpid()
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _collect_inputs(inputs):
    entries = {}

    def add(arcname, abs_path):
        try:
            _validate_arcname(arcname)
        except ValueError as exc:
            raise ValueError("%s (input: %s)" % (exc, abs_path))
        if arcname in RESERVED_FILES:
            raise ValueError("reserved bundle file name: %s (input: %s)" % (arcname, abs_path))
        if arcname in entries:
            raise ValueError("duplicate bundle path: %s" % arcname)
        entries[arcname] = abs_path

    for raw in inputs:
        path = os.path.abspath(raw)
        if not os.path.lexists(path):
            raise ValueError("input not found: %s" % raw)
        if os.path.islink(path):
            raise ValueError("symlinks are not supported: %s" % raw)
        if os.path.isdir(path):
            root = os.path.basename(os.path.normpath(path))
            if not root:
                raise ValueError("cannot derive a bundle root name from: %s" % raw)
            found = 0
            for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
                for dirname in list(dirnames):
                    full = os.path.join(dirpath, dirname)
                    if os.path.islink(full):
                        raise ValueError("symlinks are not supported: %s" % full)
                dirnames.sort()
                filenames.sort()
                for filename in filenames:
                    full = os.path.join(dirpath, filename)
                    if os.path.islink(full):
                        raise ValueError("symlinks are not supported: %s" % full)
                    if not os.path.isfile(full):
                        raise ValueError("unsupported input file type: %s" % full)
                    rel = os.path.relpath(full, path).replace(os.sep, "/")
                    add(root + "/" + rel, full)
                    found += 1
            if found == 0:
                raise ValueError("input directory is empty: %s" % raw)
        elif os.path.isfile(path):
            add(os.path.basename(path), path)
        else:
            raise ValueError("unsupported input type: %s" % raw)
    names = sorted(entries)
    name_set = set(names)
    for name in names:
        parts = name.split("/")
        for index in range(1, len(parts)):
            prefix = "/".join(parts[:index])
            if prefix in name_set:
                raise ValueError(
                    "bundle path conflicts with directory: %s (input: %s)" % (
                        name, entries[name]))
    return sorted(entries.items())


def _write_payload_entry(zf, info, abs_path):
    digest = hashlib.sha256()
    size = 0
    with open(abs_path, "rb") as src, zf.open(info, "w") as dst:
        while True:
            chunk = src.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
            dst.write(chunk)
    return size, digest.hexdigest()


def build_bundle(inputs, out_path, force=False):
    if not inputs:
        raise ValueError("at least one input path is required")
    out_abs = os.path.abspath(out_path)
    sidecar_abs = out_abs + ".sha256"
    if os.path.isdir(out_abs):
        raise ValueError("bundle output path is a directory: %s" % out_path)
    for path, label in ((out_abs, "bundle output"), (sidecar_abs, "checksum sidecar")):
        if os.path.exists(path) and not force:
            raise ValueError("%s already exists: %s (use --force to overwrite)" % (label, path))
    entries = _collect_inputs(inputs)
    parent = os.path.dirname(out_abs)
    os.makedirs(parent, exist_ok=True)
    tmp = out_abs + ".tmp-%d" % os.getpid()
    manifest_entries = []
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for arcname, abs_path in entries:
                info = _zip_info(arcname)
                size, digest = _write_payload_entry(zf, info, abs_path)
                manifest_entries.append({"path": arcname, "size": size, "sha256": digest})
            total_bytes = sum(item["size"] for item in manifest_entries)
            manifest = {
                "bundle_format": BUNDLE_FORMAT,
                "tool": "aigoat-ladder",
                "version": __version__,
                "file_count": len(manifest_entries),
                "total_bytes": total_bytes,
                "entries": manifest_entries,
            }
            manifest_bytes = (json.dumps(
                manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
            sums_bytes = "".join(
                "%s  %s\n" % (item["sha256"], item["path"]) for item in manifest_entries
            ).encode("utf-8")
            for name, payload in (("SHA256SUMS.txt", sums_bytes), ("manifest.json", manifest_bytes)):
                info = _zip_info(name)
                with zf.open(info, "w") as dst:
                    dst.write(payload)
        os.replace(tmp, out_abs)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise
    archive_sha256 = _sha256_file(out_abs)
    archive_bytes = os.path.getsize(out_abs)
    sidecar_text = "%s  %s\n" % (archive_sha256, os.path.basename(out_abs))
    _write_bytes_atomic(sidecar_abs, sidecar_text.encode("utf-8"))
    return {
        "tool": "aigoat-ladder",
        "version": __version__,
        "bundle_path": out_abs,
        "bundle_bytes": archive_bytes,
        "sha256": archive_sha256,
        "sha256_path": sidecar_abs,
        "file_count": len(manifest_entries),
        "total_bytes": total_bytes,
        "entries": manifest_entries,
    }


def _empty_verify_result(bundle_abs, archive_sha256, expected):
    return {
        "tool": "aigoat-ladder",
        "version": __version__,
        "bundle": bundle_abs,
        "ok": False,
        "sha256": archive_sha256,
        "expected_sha256": expected,
        "bundle_format": None,
        "bundle_version": None,
        "file_count": None,
        "total_bytes": None,
        "verified_files": 0,
        "checks": {
            "manifest": False,
            "sha256sums": False,
            "payload": False,
            "archive_sha256": (None if expected is None else False),
        },
        "errors": [],
    }


def verify_bundle(bundle_path, expected_sha256=None):
    bundle_abs = os.path.abspath(bundle_path)
    if not os.path.isfile(bundle_abs):
        raise ValueError("bundle file not found: %s" % bundle_path)
    expected = None
    if expected_sha256 is not None:
        expected = str(expected_sha256).strip().lower()
        if not _SHA256_RE.match(expected):
            raise ValueError("--sha256 must be a 64-character hex SHA256 digest")

    archive_sha256 = _sha256_file(bundle_abs)
    result = _empty_verify_result(bundle_abs, archive_sha256, expected)
    err_manifest, err_sums, err_payload, err_archive = [], [], [], []
    if expected is not None:
        if archive_sha256 == expected:
            result["checks"]["archive_sha256"] = True
        else:
            result["checks"]["archive_sha256"] = False
            err_archive.append("archive sha256 mismatch: expected %s got %s" % (
                expected, archive_sha256))

    try:
        zf = zipfile.ZipFile(bundle_abs, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        err_manifest.append("not a valid ZIP archive: %s" % exc)
        result["errors"] = err_archive + err_manifest
        return result

    with zf:
        try:
            infos = zf.infolist()
        except (zipfile.BadZipFile, OSError) as exc:
            err_manifest.append("cannot read ZIP directory: %s" % exc)
            result["errors"] = err_archive + err_manifest
            return result
        if len(infos) > MAX_ENTRIES:
            err_manifest.append("too many ZIP entries: %d (limit %d)" % (len(infos), MAX_ENTRIES))
            result["errors"] = err_archive + err_manifest
            return result

        by_name = {}
        zip_payload = {}
        for info in infos:
            name = info.filename
            if name in by_name:
                err_payload.append("duplicate ZIP entry: %s" % name)
                continue
            by_name[name] = info
            if info.is_dir():
                err_payload.append("directory entry not allowed: %s" % name)
                continue
            try:
                _validate_arcname(name)
            except ValueError as exc:
                err_payload.append(str(exc))
                continue
            if info.flag_bits & 0x1:
                err_payload.append("encrypted entry not allowed: %s" % name)
                continue
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                err_payload.append("symlink entry not allowed: %s" % name)
                continue
            if name in RESERVED_FILES:
                continue
            zip_payload[name] = info

        manifest = None
        manifest_info = by_name.get("manifest.json")
        if manifest_info is None:
            err_manifest.append("missing manifest.json")
        elif manifest_info.is_dir():
            err_manifest.append("manifest.json must be a regular file")
        elif manifest_info.file_size > MAX_MANIFEST_BYTES:
            err_manifest.append("manifest.json is too large: %d bytes" % manifest_info.file_size)
        else:
            try:
                raw = zf.read(manifest_info)
                manifest = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                err_manifest.append("invalid manifest.json: %s" % exc)
                manifest = None
        if manifest is not None and not isinstance(manifest, dict):
            err_manifest.append("manifest.json must contain a JSON object")
            manifest = None

        manifest_entries = []
        manifest_map = {}
        if manifest is not None:
            result["bundle_format"] = manifest.get("bundle_format")
            result["bundle_version"] = manifest.get("version")
            if manifest.get("bundle_format") != BUNDLE_FORMAT:
                err_manifest.append("unsupported bundle_format: %r" % (manifest.get("bundle_format"),))
            if manifest.get("tool") != "aigoat-ladder":
                err_manifest.append("unexpected manifest tool: %r" % (manifest.get("tool"),))
            if not isinstance(manifest.get("version"), str) or not manifest.get("version"):
                err_manifest.append("manifest version must be a non-empty string")
            raw_entries = manifest.get("entries")
            entries_is_list = isinstance(raw_entries, list)
            if not entries_is_list:
                err_manifest.append("manifest entries must be a list")
                raw_entries = []
            seen_manifest = set()
            for raw_entry in raw_entries:
                if not isinstance(raw_entry, dict):
                    err_manifest.append("manifest entry must be an object")
                    continue
                path = raw_entry.get("path")
                size = raw_entry.get("size")
                digest = raw_entry.get("sha256")
                try:
                    _validate_arcname(path)
                except ValueError as exc:
                    err_manifest.append("manifest entry: %s" % exc)
                    continue
                if path in RESERVED_FILES:
                    err_manifest.append("manifest entry uses reserved path: %s" % path)
                    continue
                if path in seen_manifest:
                    err_manifest.append("duplicate manifest entry: %s" % path)
                    continue
                seen_manifest.add(path)
                if isinstance(size, bool) or not isinstance(size, int) or size < 0:
                    err_manifest.append("invalid size for manifest entry: %s" % path)
                    continue
                if not isinstance(digest, str) or not _SHA256_RE.match(digest):
                    err_manifest.append("invalid sha256 for manifest entry: %s" % path)
                    continue
                item = {"path": path, "size": size, "sha256": digest}
                manifest_entries.append(item)
                manifest_map[path] = item
            paths_in_manifest = [item["path"] for item in manifest_entries]
            if paths_in_manifest != sorted(paths_in_manifest):
                err_manifest.append("manifest entries are not sorted by path")
            if manifest.get("file_count") != len(raw_entries):
                err_manifest.append("manifest file_count mismatch: %r != %d" % (
                    manifest.get("file_count"), len(raw_entries)))
            total = sum(item["size"] for item in manifest_entries)
            if manifest.get("total_bytes") != total:
                err_manifest.append("manifest total_bytes mismatch: %r != %d" % (
                    manifest.get("total_bytes"), total))
            result["file_count"] = manifest.get("file_count")
            result["total_bytes"] = manifest.get("total_bytes")

        # Checksum index must be exactly the canonical rendering of manifest entries.
        sums_info = by_name.get("SHA256SUMS.txt")
        if sums_info is None:
            err_sums.append("missing SHA256SUMS.txt")
        elif sums_info.is_dir():
            err_sums.append("SHA256SUMS.txt must be a regular file")
        elif sums_info.file_size > MAX_SUMS_BYTES:
            err_sums.append("SHA256SUMS.txt is too large: %d bytes" % sums_info.file_size)
        elif manifest is None or not isinstance(manifest.get("entries"), list) or len(manifest_entries) != len(manifest.get("entries")):
            err_sums.append("SHA256SUMS.txt cannot be checked: manifest entries are invalid")
        else:
            try:
                actual_sums = zf.read(sums_info)
                expected_sums = "".join(
                    "%s  %s\n" % (item["sha256"], item["path"]) for item in manifest_entries
                ).encode("utf-8")
                if actual_sums != expected_sums:
                    err_sums.append("SHA256SUMS.txt does not match manifest.json")
            except Exception as exc:
                err_sums.append("cannot read SHA256SUMS.txt: %s" % exc)

        # Payload set must exactly match the manifest (no missing or unlisted files).
        manifest_paths = set(manifest_map)
        zip_paths = set(zip_payload)
        if manifest is not None:
            missing = sorted(manifest_paths - zip_paths)
            unlisted = sorted(zip_paths - manifest_paths)
            if missing:
                err_payload.append("missing bundle files: %s" % ", ".join(missing))
            if unlisted:
                err_payload.append("unlisted bundle files: %s" % ", ".join(unlisted))

        verified = 0
        for path in sorted(manifest_paths & zip_paths):
            expected_item = manifest_map[path]
            info = zip_payload[path]
            try:
                digest = hashlib.sha256()
                size = 0
                with zf.open(info, "r") as src:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        digest.update(chunk)
                        if size > expected_item["size"]:
                            break
                if size != expected_item["size"]:
                    err_payload.append("payload size mismatch: %s (manifest %d, actual %d)" % (
                        path, expected_item["size"], size))
                elif digest.hexdigest() != expected_item["sha256"]:
                    err_payload.append("payload sha256 mismatch: %s" % path)
                else:
                    verified += 1
            except Exception as exc:
                err_payload.append("cannot read payload %s: %s" % (path, exc))

        result["verified_files"] = verified

    result["checks"] = {
        "manifest": not err_manifest,
        "sha256sums": not err_sums,
        "payload": not err_payload,
        "archive_sha256": (None if expected is None else not err_archive),
    }
    result["errors"] = err_archive + err_manifest + err_sums + err_payload
    result["ok"] = not result["errors"]
    return result


def verify_bundle_exit_code(result):
    return EXIT_OK if result.get("ok") else EXIT_GATE_FAILED


def render_bundle(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    lines = [
        "bundle: %s" % result["bundle_path"],
        "files=%d payload_bytes=%d bundle_bytes=%d" % (
            result["file_count"], result["total_bytes"], result["bundle_bytes"]),
        "sha256: %s" % result["sha256"],
        "sidecar: %s" % result["sha256_path"],
    ]
    return "\n".join(lines) + "\n"


def render_verify(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    checks = result.get("checks") or {}
    anchor = checks.get("archive_sha256")
    anchor_text = "not-pinned" if anchor is None else ("ok" if anchor else "FAIL")
    files = "%s/%s" % (result.get("verified_files", 0), result.get("file_count", "?"))
    lines = [
        "bundle: %s" % result["bundle"],
        "result: %s" % ("OK" if result["ok"] else "FAIL"),
        "sha256: %s" % result["sha256"],
        "files: %s payload_bytes=%s" % (files, result.get("total_bytes", "?")),
        "checks: manifest=%s sha256sums=%s payload=%s archive_sha256=%s" % (
            "ok" if checks.get("manifest") else "FAIL",
            "ok" if checks.get("sha256sums") else "FAIL",
            "ok" if checks.get("payload") else "FAIL",
            anchor_text),
    ]
    for error in result.get("errors") or []:
        lines.append("[ERROR] %s" % error)
    return "\n".join(lines) + "\n"


def load_verified_bundle(bundle_path, expected_sha256=None):
    """Verify a bundle offline and return ``(verify_result, manifest)``.

    Raises :class:`BundleVerificationError` (carrying the full verification
    result) when any verification check fails, and ``ValueError`` for invalid
    arguments or a missing bundle file.
    """
    result = verify_bundle(bundle_path, expected_sha256=expected_sha256)
    if not result.get("ok"):
        raise BundleVerificationError(result)
    try:
        with zipfile.ZipFile(result["bundle"], "r") as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
    except Exception as exc:
        raise ValueError("cannot read manifest.json from verified bundle: %s" % exc)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("entries"), list):
        raise ValueError("verified bundle manifest is malformed")
    return result, manifest


def _extract_payload_member(zf, info, dest, expected):
    digest = hashlib.sha256()
    size = 0
    with zf.open(info, "r") as src, open(dest, "wb") as dst:
        while True:
            chunk = src.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > expected["size"]:
                raise ValueError(
                    "bundle payload changed during extraction: %s" % expected["path"])
            digest.update(chunk)
            dst.write(chunk)
    if size != expected["size"] or digest.hexdigest() != expected["sha256"]:
        raise ValueError("bundle payload changed during extraction: %s" % expected["path"])


def extract_bundle(bundle_path, out_dir, expected_sha256=None, force=False):
    """Verify an evidence bundle offline, then extract it safely.

    Extraction happens in a sibling staging directory and is only moved into
    place after every payload member has been re-checked against its manifest
    size and SHA256. The output directory is replaced atomically when it is
    missing or empty; a non-empty output directory requires ``force=True``.
    """
    out_abs = os.path.abspath(out_dir)
    if os.path.islink(out_abs):
        raise ValueError("extract output path must not be a symlink: %s" % out_dir)
    if os.path.lexists(out_abs) and not os.path.isdir(out_abs):
        raise ValueError("extract output path exists and is not a directory: %s" % out_dir)

    verify_result, manifest = load_verified_bundle(
        bundle_path, expected_sha256=expected_sha256)
    entries = [dict(item) for item in manifest["entries"]]
    if os.path.isdir(out_abs) and os.listdir(out_abs) and not force:
        raise ValueError(
            "extract output directory is not empty: %s (use --force to overwrite)" % out_dir)

    parent = os.path.dirname(out_abs)
    os.makedirs(parent, exist_ok=True)
    stage = tempfile.mkdtemp(prefix=".extract-stage-", dir=parent)
    try:
        os.chmod(stage, 0o755)
        with zipfile.ZipFile(verify_result["bundle"], "r") as zf:
            by_name = {info.filename: info for info in zf.infolist()}
            for item in entries:
                path = item["path"]
                _validate_arcname(path)
                info = by_name.get(path)
                if info is None:
                    raise ValueError(
                        "bundle payload changed during extraction: missing %s" % path)
                dest = os.path.join(stage, *path.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                _extract_payload_member(zf, info, dest, item)
            for control in RESERVED_FILES:
                info = by_name.get(control)
                if info is None:
                    raise ValueError(
                        "bundle metadata changed during extraction: missing %s" % control)
                dest = os.path.join(stage, control)
                with open(dest, "wb") as f:
                    f.write(zf.read(info))

        if not os.path.lexists(out_abs):
            os.replace(stage, out_abs)
            stage = None
        elif not os.listdir(out_abs):
            os.rmdir(out_abs)
            os.replace(stage, out_abs)
            stage = None
        else:
            old = tempfile.mkdtemp(prefix=".extract-old-", dir=parent)
            os.rmdir(old)
            os.replace(out_abs, old)
            try:
                os.replace(stage, out_abs)
                stage = None
            except Exception:
                os.replace(old, out_abs)
                raise
            shutil.rmtree(old, ignore_errors=True)
    finally:
        if stage and os.path.exists(stage):
            shutil.rmtree(stage, ignore_errors=True)

    return {
        "tool": "aigoat-ladder",
        "version": __version__,
        "bundle": verify_result["bundle"],
        "sha256": verify_result["sha256"],
        "expected_sha256": verify_result["expected_sha256"],
        "output_dir": out_abs,
        "file_count": len(entries),
        "total_bytes": manifest["total_bytes"],
        "metadata_files": list(RESERVED_FILES),
        "entries": entries,
    }


def render_extract(result, fmt="text"):
    if fmt == "json":
        return json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    lines = [
        "bundle: %s" % result["bundle"],
        "result: OK",
        "sha256: %s" % result["sha256"],
        "output: %s" % result["output_dir"],
        "files: %d payload_bytes=%d metadata=%s" % (
            result["file_count"], result["total_bytes"],
            ", ".join(result["metadata_files"])),
    ]
    return "\n".join(lines) + "\n"