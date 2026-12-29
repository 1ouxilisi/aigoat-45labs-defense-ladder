#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验离线发布包（纯标准库，Windows / Linux 通用，无网络）。

用法：
    python3 scripts/verify_release.py dist/aigoat-45labs-defense-ladder-v1.25.0.zip
    python3 scripts/verify_release.py bundle.zip --sha256 bundle.zip.sha256 --format json
    python3 scripts/verify_release.py bundle.zip --extract /path/to/empty-dir

做的事（11 项校验，全部 PASS 退出码 0）：
  1. ZIP 可读且 CRC 完整；
  2. 同名 `.sha256` 侧车存在、格式合法、文件名与 ZIP 一致；
  3. ZIP 总 SHA256 与侧车一致；
  4. 路径安全：无绝对路径 / `..` / 反斜杠 / 重复条目 / 符号链接 / 加密条目；
  5. 单一顶层目录 `aigoat-45labs-defense-ladder-v<version>/`；
  6. `RELEASE-MANIFEST.json` 字段完整、计数一致、路径合法且按路径排序；
  7. ZIP 条目集合 = 清单文件 + `RELEASE-MANIFEST.json`（无多余 / 缺失 / 重复）；
  8. 清单逐文件 size + sha256 与 ZIP 内容一致；
  9. 无禁止条目（.git / dist / __pycache__ / *.pyc / .DS_Store）；
  10. 发布必需文件齐全；
  11. 包内 `scripts/aigoat_mcp.py` 的 `SERVER_VERSION` 与 manifest.version 一致。

`--extract DIR` 仅在任何校验通过后执行，目标必须不存在或为空目录；解压时去掉顶层目录，
直接得到可运行的仓库文件（含 `RELEASE-MANIFEST.json`）。`--format json` 输出机读结果。
退出码：0 = 校验通过；1 = 校验失败；2 = 输入 / 解压目录错误。
"""
import argparse
import hashlib
import json
import os
import re
import stat
import sys
import zipfile

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

NAME = "aigoat-45labs-defense-ladder"
MANIFEST_NAME = "RELEASE-MANIFEST.json"
SIDECAR_RE = re.compile(r"^([0-9a-fA-F]{64}) [ *]([^\r\n]+)\r?\n?$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
VERSION_PATTERN = r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?"
VERSION_RE = re.compile(r"^" + VERSION_PATTERN + r"$")
MANIFEST_KEYS = {"name", "version", "tag", "generated_by", "file_count", "files"}
FILE_KEYS = {"path", "size", "sha256"}
MAX_ENTRIES = 2000
MAX_TOTAL_UNCOMPRESSED = 64 * 1024 * 1024
REQUIRED = [
    "README.md", "README.en.md", "CHANGELOG.md", "LICENSE",
    "docs/index.html",
    "matrix/AIGoat-45-Labs_防守梯度矩阵.json",
    "matrix/AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json",
    "matrix/AIGoat-45-Labs_控件裁决统计.json",
    "matrix/AIGoat-45-Labs_防守梯度图.svg",
    "matrix/AIGoat-45-Labs_证据索引.json",
    "data/SHA256SUMS",
    "report/REPORT-AIGoat-45-Labs-防守梯度-2026-12-27.md",
    "scripts/lab_query.py", "scripts/aigoat_mcp.py", "scripts/reproduce.py",
    "scripts/build_release.py", "scripts/check_release.py",
    "scripts/verify_release.py", "scripts/check_verify.py", "scripts/check_bundle.py",
    ".github/workflows/verify.yml",
]

CHECK_NAMES = {
    "zip_integrity": "ZIP 可读且完整（CRC 校验）",
    "sidecar_format": "SHA256 侧车文件存在且格式合法（文件名与 ZIP 一致）",
    "sidecar_hash": "ZIP 总 SHA256 与侧车一致",
    "path_safety": "路径安全：仅普通相对路径文件（无穿越 / 重复 / 链接 / 加密）",
    "layout": "单一顶层目录与发布包命名一致",
    "manifest": "RELEASE-MANIFEST.json 字段完整、路径合法、计数一致",
    "entries": "ZIP 条目集合 = 清单文件 + RELEASE-MANIFEST.json",
    "hashes": "清单逐文件 size + sha256 与 ZIP 内容一致",
    "forbidden": "无禁止条目（.git / dist / __pycache__ / *.pyc / .DS_Store）",
    "required": "发布必需文件齐全",
    "version": "包内 SERVER_VERSION 与 manifest version 一致",
}


class InputError(Exception):
    pass


class Report:
    def __init__(self):
        self.checks = []
        self.errors = []

    def add(self, cid, ok, detail=""):
        self.checks.append({"id": cid, "name": CHECK_NAMES[cid], "ok": bool(ok),
                            "detail": "" if ok else str(detail)})

    def ok(self):
        return len(self.checks) == len(CHECK_NAMES) and all(c["ok"] for c in self.checks) and not self.errors


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def bad_rel_path(name):
    """清单 / ZIP 内相对路径的通用安全检查；安全返回空串，否则返回原因。"""
    if not isinstance(name, str) or not name:
        return "空路径"
    if "\x00" in name or any(ord(ch) < 32 for ch in name):
        return "包含控制字符"
    if "\\" in name:
        return "包含反斜杠"
    if name.startswith("/"):
        return "绝对路径"
    if re.match(r"^[A-Za-z]:", name):
        return "盘符路径"
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "包含空段 / . / .."
    return ""


def entry_mode(info):
    return (info.external_attr >> 16) & 0o170000


def read_manifest(zf, prefix, names):
    if not prefix:
        return None, "缺少合法顶层目录"
    mpath = prefix + "/" + MANIFEST_NAME
    if mpath not in set(names):
        return None, "缺少 %s" % mpath
    try:
        raw = zf.read(mpath)
        return json.loads(raw.decode("utf-8")), ""
    except Exception as e:
        return None, "无法解析 %s：%s" % (mpath, e)


def validate_manifest(manifest, prefix):
    """返回 (ok, errs, records, info)。records 为可用的文件记录列表（按清单原顺序）。"""
    errs = []
    if not isinstance(manifest, dict):
        return False, ["manifest 不是 JSON 对象"], [], {}
    if set(manifest.keys()) != MANIFEST_KEYS:
        errs.append("字段集合不符：%s" % sorted(manifest.keys()))
    if manifest.get("name") != NAME:
        errs.append("name 应为 %s" % NAME)
    ver = manifest.get("version")
    tag = manifest.get("tag")
    if not isinstance(ver, str) or not VERSION_RE.match(ver):
        errs.append("version 非法：%r" % (ver,))
    if tag != "v" + str(ver):
        errs.append("tag 应为 v+version：%r" % (tag,))
    if prefix != NAME + "-" + str(tag):
        errs.append("顶层目录 %r 与 name-tag 不一致" % (prefix,))
    if manifest.get("generated_by") != "scripts/build_release.py":
        errs.append("generated_by 应为 scripts/build_release.py")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        errs.append("files 应为非空数组")
        files = []
    fc = manifest.get("file_count")
    if isinstance(fc, bool) or not isinstance(fc, int) or fc != len(files):
        errs.append("file_count=%r 与 files 长度 %d 不一致" % (fc, len(files)))
    records = []
    paths = []
    for i, item in enumerate(files):
        if not isinstance(item, dict) or set(item.keys()) != FILE_KEYS:
            errs.append("files[%d] 字段集合不符" % i)
            continue
        p = item.get("path")
        reason = bad_rel_path(p)
        if reason:
            errs.append("files[%d].path 非法（%s）：%r" % (i, reason, p))
            continue
        if p == MANIFEST_NAME:
            errs.append("files 不应包含 RELEASE-MANIFEST.json 自身")
            continue
        size = item.get("size")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            errs.append("files[%d].size 非法：%r" % (i, size))
            continue
        digest = item.get("sha256")
        if not isinstance(digest, str) or not HEX64_RE.match(digest):
            errs.append("files[%d].sha256 非小写 64 位 hex" % i)
            continue
        records.append(item)
        paths.append(p)
    if len(paths) != len(set(paths)):
        errs.append("files 中存在重复 path")
    if paths != sorted(paths):
        errs.append("files 未按 path 升序排序")
    info = {
        "version": ver if isinstance(ver, str) else None,
        "tag": tag if isinstance(tag, str) else None,
        "file_count": manifest.get("file_count") if isinstance(manifest.get("file_count"), int) else len(files),
        "paths": paths,
    }
    return not errs, errs, records, info


def verify(zip_path, sidecar_path=None):
    rep = Report()
    zip_path = os.path.abspath(zip_path)
    if not os.path.isfile(zip_path):
        raise InputError("ZIP 不存在：%s" % zip_path)
    if sidecar_path is None:
        sidecar_path = zip_path + ".sha256"
    sidecar_path = os.path.abspath(sidecar_path)
    zb = os.path.basename(zip_path)
    meta = {"zip": zip_path, "sidecar": sidecar_path, "bytes": os.path.getsize(zip_path),
            "sha256": "", "version": None, "tag": None, "file_count": None,
            "prefix": None, "records": [], "names": []}
    meta["sha256"] = sha256_file(zip_path)

    # ---- ZIP 完整性
    zf = None
    names = []
    infos = []
    try:
        zf = zipfile.ZipFile(zip_path)
        bad = zf.testzip()
        infos = zf.infolist()
        names = [i.filename for i in infos]
        meta["names"] = names
        total = sum(max(0, i.file_size) for i in infos)
        if bad is not None:
            rep.add("zip_integrity", False, "CRC 损坏条目：%s" % bad)
        elif not infos:
            rep.add("zip_integrity", False, "ZIP 为空")
        elif len(infos) > MAX_ENTRIES:
            rep.add("zip_integrity", False, "条目过多：%d > %d" % (len(infos), MAX_ENTRIES))
        elif total > MAX_TOTAL_UNCOMPRESSED:
            rep.add("zip_integrity", False, "解压后体积过大：%d > %d" % (total, MAX_TOTAL_UNCOMPRESSED))
        else:
            rep.add("zip_integrity", True)
    except Exception as e:
        rep.add("zip_integrity", False, str(e))
        zf = None

    # ---- 侧车格式与总哈希
    side_txt = ""
    side_digest = None
    side_name = None
    if not os.path.isfile(sidecar_path):
        rep.add("sidecar_format", False, "找不到侧车文件：%s" % os.path.basename(sidecar_path))
        rep.add("sidecar_hash", False, "侧车不可用")
    else:
        try:
            side_txt = open(sidecar_path, encoding="utf-8").read()
        except Exception as e:
            side_txt = ""
            rep.add("sidecar_format", False, "无法读取侧车：%s" % e)
        else:
            m = SIDECAR_RE.fullmatch(side_txt)
            if not m:
                rep.add("sidecar_format", False, "应为 `<64位hex>  <zip 文件名>` 单行")
            else:
                side_digest = m.group(1).lower()
                side_name = m.group(2)
                if side_name != zb:
                    rep.add("sidecar_format", False, "侧车内文件名 %r 与 ZIP 文件名 %r 不一致" % (side_name, zb))
                else:
                    rep.add("sidecar_format", True)
        if side_digest is not None and not rep.checks[-1]["ok"]:
            rep.add("sidecar_hash", False, "侧车格式 / 文件名不合法")
        elif side_digest is not None:
            rep.add("sidecar_hash", side_digest == meta["sha256"],
                    "侧车 %s ≠ 实际 %s" % (side_digest, meta["sha256"]))
        elif not any(c["id"] == "sidecar_hash" for c in rep.checks):
            rep.add("sidecar_hash", False, "侧车格式不合法")

    if zf is None:
        for cid in ("path_safety", "layout", "manifest", "entries", "hashes", "forbidden", "required", "version"):
            rep.add(cid, False, "ZIP 不可读，无法校验")
        return rep, meta

    try:
        # ---- 路径安全
        unsafe, duplicates, links, encrypted, dirs = [], [], [], [], []
        seen = set()
        for info in infos:
            nm = info.filename
            if nm in seen:
                duplicates.append(nm)
            seen.add(nm)
            reason = bad_rel_path(nm)
            if reason:
                unsafe.append("%s（%s）" % (nm, reason))
            if info.flag_bits & 0x1:
                encrypted.append(nm)
            mode = entry_mode(info)
            if mode == stat.S_IFLNK:
                links.append(nm)
            elif mode == stat.S_IFDIR or nm.endswith("/"):
                dirs.append(nm)
        safety_problems = []
        if unsafe:
            safety_problems.append("路径非法：" + ", ".join(unsafe[:3]))
        if duplicates:
            safety_problems.append("重复条目：" + ", ".join(duplicates[:3]))
        if links:
            safety_problems.append("符号链接：" + ", ".join(links[:3]))
        if encrypted:
            safety_problems.append("加密条目：" + ", ".join(encrypted[:3]))
        if dirs:
            safety_problems.append("目录条目：" + ", ".join(dirs[:3]))
        rep.add("path_safety", not safety_problems, "；".join(safety_problems))

        # ---- 顶层目录
        tops = set()
        no_slash = []
        for nm in names:
            if "/" not in nm:
                no_slash.append(nm)
            else:
                tops.add(nm.split("/", 1)[0])
        prefix = next(iter(tops)) if len(tops) == 1 and not no_slash else None
        prefix_re = re.compile(r"^" + re.escape(NAME) + r"-v" + VERSION_PATTERN + r"$")
        layout_ok = bool(prefix) and bool(prefix_re.match(prefix))
        layout_detail = ""
        if not layout_ok:
            layout_detail = "顶层目录=%r，无斜杠条目=%r" % (sorted(tops), no_slash[:3])
        rep.add("layout", layout_ok, layout_detail)
        meta["prefix"] = prefix if layout_ok else None
        if not layout_ok:
            for cid in ("manifest", "entries", "hashes", "forbidden", "required", "version"):
                rep.add(cid, False, "顶层目录不合法，无法校验")
            return rep, meta

        # ---- 清单
        manifest, merr = read_manifest(zf, prefix, names)
        if manifest is None:
            rep.add("manifest", False, merr)
            for cid in ("entries", "hashes", "forbidden", "required", "version"):
                rep.add(cid, False, "清单不可用")
            return rep, meta
        m_ok, m_errs, records, minfo = validate_manifest(manifest, prefix)
        rep.add("manifest", m_ok, "；".join(m_errs[:4]))
        meta["version"] = minfo.get("version")
        meta["tag"] = minfo.get("tag")
        meta["file_count"] = minfo.get("file_count")
        meta["records"] = records
        paths = minfo.get("paths") or []
        paths_set = set(paths)

        # ---- 条目集合
        expected = {prefix + "/" + MANIFEST_NAME} | {prefix + "/" + p for p in paths}
        actual = set(names)
        extra = sorted(actual - expected)
        missing = sorted(expected - actual)
        entries_ok = (not extra and not missing and len(names) == len(actual)
                      and len(paths) == len(records) and len(paths) == len(manifest.get("files") or []))
        detail = ""
        if not entries_ok:
            detail = "多余=%r 缺失=%r 重复=%s" % (extra[:3], missing[:3], len(names) != len(actual))
        rep.add("entries", entries_ok, detail)

        # ---- 逐文件哈希
        bad_files = []
        for rec in records:
            full = prefix + "/" + rec["path"]
            try:
                data = zf.read(full)
            except Exception:
                bad_files.append(rec["path"] + "（读取失败）")
                continue
            if len(data) != rec["size"] or hashlib.sha256(data).hexdigest() != rec["sha256"]:
                bad_files.append(rec["path"])
        hash_ok = not bad_files and len(records) == len(manifest.get("files") or [])
        rep.add("hashes", hash_ok, "不一致 %d 个：%s" % (len(bad_files), ", ".join(bad_files[:3])))

        # ---- 禁止条目
        forbidden = []
        for nm in names:
            rel = nm[len(prefix) + 1:] if nm.startswith(prefix + "/") else nm
            segs = rel.split("/")
            base = segs[-1]
            if (any(seg in (".git", "dist", "__pycache__", ".pytest_cache", ".mypy_cache") for seg in segs)
                    or base.endswith((".pyc", ".pyo")) or base == ".DS_Store"):
                forbidden.append(rel)
        rep.add("forbidden", not forbidden, "命中：%s" % ", ".join(forbidden[:3]))

        # ---- 必需文件
        missing_req = [p for p in REQUIRED if p not in paths_set or (prefix + "/" + p) not in actual]
        rep.add("required", not missing_req, "缺失：%s" % ", ".join(missing_req[:4]))

        # ---- 版本一致性
        ver_expected = minfo.get("version")
        ver_actual = None
        vdetail = ""
        try:
            src = zf.read(prefix + "/scripts/aigoat_mcp.py").decode("utf-8", "replace")
            vm = re.search(r'^SERVER_VERSION\s*=\s*"([^"]+)"', src, re.M)
            ver_actual = vm.group(1) if vm else None
        except Exception as e:
            vdetail = "无法读取 scripts/aigoat_mcp.py：%s" % e
        version_ok = (ver_actual is not None and isinstance(ver_expected, str)
                      and ver_actual == ver_expected)
        if not version_ok and not vdetail:
            vdetail = "SERVER_VERSION=%r，manifest.version=%r" % (ver_actual, ver_expected)
        rep.add("version", version_ok, vdetail)
    finally:
        try:
            zf.close()
        except Exception:
            pass
    return rep, meta


def extract_bundle(zip_path, out_dir, meta):
    """校验通过后安全解压（去掉顶层目录）。目标必须不存在或为空目录。"""
    out_dir = os.path.abspath(out_dir)
    if os.path.exists(out_dir):
        if not os.path.isdir(out_dir):
            raise InputError("解压目标不是目录：%s" % out_dir)
        if os.listdir(out_dir):
            raise InputError("解压目标目录非空（为避免覆盖，请使用空目录或新目录）：%s" % out_dir)
    else:
        os.makedirs(out_dir)
    root_real = os.path.realpath(out_dir)
    prefix = meta["prefix"]
    entries = [(prefix + "/" + r["path"], r["path"]) for r in meta["records"]]
    entries.append((prefix + "/" + MANIFEST_NAME, MANIFEST_NAME))
    written = []
    with zipfile.ZipFile(zip_path) as zf:
        for src_name, rel in entries:
            parts = rel.split("/")
            dest = os.path.abspath(os.path.join(out_dir, *parts))
            try:
                if os.path.commonpath([root_real, os.path.realpath(dest)]) != root_real:
                    raise InputError("拒绝解压越界路径：%s" % src_name)
            except ValueError:
                raise InputError("拒绝跨盘符解压：%s" % src_name)
            parent = os.path.dirname(dest)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with zf.open(src_name) as fin, open(dest, "wb") as fout:
                while True:
                    chunk = fin.read(1 << 20)
                    if not chunk:
                        break
                    fout.write(chunk)
            try:
                os.chmod(dest, 0o644)
            except Exception:
                pass
            written.append(rel)
    return out_dir, written


def build_result(rep, meta, extracted=None):
    nfail = sum(1 for c in rep.checks if not c["ok"])
    return {
        "ok": rep.ok(),
        "zip": meta["zip"],
        "sidecar": meta["sidecar"],
        "sha256": meta["sha256"],
        "bytes": meta["bytes"],
        "version": meta["version"],
        "tag": meta["tag"],
        "file_count": meta["file_count"],
        "failed_checks": nfail,
        "total_checks": len(rep.checks),
        "checks": rep.checks,
        "errors": list(rep.errors),
        "extracted_to": extracted,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="校验 AIGoat 防守梯度离线发布包（ZIP + .sha256 + RELEASE-MANIFEST.json）")
    ap.add_argument("zip", help="发布包 ZIP 路径")
    ap.add_argument("--sha256", dest="sidecar", default=None,
                    help="SHA256 侧车路径（默认：<zip>.sha256）")
    ap.add_argument("--extract", metavar="DIR", default=None,
                    help="校验通过后安全解压到空目录（去掉顶层目录）")
    ap.add_argument("--format", choices=("text", "json"), default="text", help="输出格式（默认 text）")
    args = ap.parse_args(argv)

    zip_path = os.path.abspath(args.zip)
    sidecar_path = os.path.abspath(args.sidecar) if args.sidecar else None
    try:
        rep, meta = verify(zip_path, sidecar_path)
    except InputError as e:
        res = {"ok": False, "zip": zip_path, "sidecar": sidecar_path or zip_path + ".sha256",
               "sha256": "", "bytes": 0, "version": None, "tag": None, "file_count": None,
               "failed_checks": 0, "total_checks": 0, "checks": [], "errors": [str(e)],
               "extracted_to": None}
        if args.format == "json":
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            sys.stderr.write("ERROR: %s\n" % e)
        return 2

    extracted = None
    extract_err = None
    if args.extract is not None:
        if not rep.ok():
            extract_err = "校验未通过，拒绝解压"
        else:
            try:
                extracted, _ = extract_bundle(zip_path, args.extract, meta)
            except InputError as e:
                extract_err = str(e)
    if extract_err:
        rep.errors.append(extract_err)

    res = build_result(rep, meta, extracted)
    ok = res["ok"]
    if args.format == "json":
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        for c in rep.checks:
            line = ("[PASS] " if c["ok"] else "[FAIL] ") + c["name"]
            if not c["ok"] and c["detail"]:
                line += " — " + c["detail"]
            print(line)
        for e in rep.errors:
            print("[ERROR] " + e)
        print("")
        if ok:
            print("VERIFIED  %s" % os.path.basename(meta["zip"]))
            print("version %s · %s files · %d bytes" % (meta["version"], meta["file_count"], meta["bytes"]))
            print("sha256 %s" % meta["sha256"])
            if extracted:
                print("extracted %s" % extracted)
        else:
            print("FAILED  %s" % os.path.basename(meta["zip"]))
            print("%d/%d checks failed" % (res["failed_checks"], res["total_checks"]))
    if ok:
        return 0
    if extract_err and all(c["ok"] for c in rep.checks):
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())