#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建确定性离线发布包（纯标准库，Windows / Linux 通用）。

用法（仓库根目录）：
    python3 scripts/build_release.py
    python3 scripts/build_release.py --version v1.24.0 --out dist/custom.zip

做的事：
  - 从仓库收集发布所需文件（.github / CHANGELOG.md / LICENSE / README*.md /
    data / docs / matrix / report / scripts），排除 __pycache__、*.pyc、dist 等；
  - 在包根写入 RELEASE-MANIFEST.json：version / tag / file_count / 逐文件 size + sha256；
  - 以固定时间戳、固定权限、按路径排序写出 DEFLATE-9 ZIP，保证同一内容两次构建逐字节一致；
  - 写出同名 .sha256 侧车文件（`<sha256>  <zip 文件名>`）。

默认版本号从 scripts/aigoat_mcp.py 的 SERVER_VERSION 读取；可用 --version 覆盖。
默认输出 dist/aigoat-45labs-defense-ladder-<version>.zip 与 .zip.sha256。
"""
import argparse
import hashlib
import json
import os
import re
import sys
import zipfile

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
NAME = "aigoat-45labs-defense-ladder"
INCLUDE_TOP = [".github", "CHANGELOG.md", "LICENSE", "README.en.md", "README.md",
               "data", "docs", "matrix", "report", "scripts"]
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache"}
SKIP_SUFFIXES = (".pyc", ".pyo")
ZIP_DATE_TIME = (2026, 12, 28, 0, 0, 0)


def read_version(root):
    path = os.path.join(root, "scripts", "aigoat_mcp.py")
    s = open(path, encoding="utf-8").read()
    m = re.search(r'^SERVER_VERSION\s*=\s*"([^"]+)"', s, re.M)
    if not m:
        raise SystemExit("无法从 %s 读取 SERVER_VERSION" % path)
    return m.group(1)


def normalize_version(v):
    v = (v or "").strip()
    if not v:
        raise SystemExit("版本号不能为空")
    tag = v if v.startswith("v") else "v" + v
    return tag[1:], tag


def collect_files(root):
    out = []
    for top in INCLUDE_TOP:
        p = os.path.join(root, top)
        if os.path.isfile(p):
            out.append(top)
        elif os.path.isdir(p):
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                for fn in sorted(filenames):
                    if fn.endswith(SKIP_SUFFIXES) or fn == ".DS_Store":
                        continue
                    full = os.path.join(dirpath, fn)
                    rel = os.path.relpath(full, root).replace(os.sep, "/")
                    out.append(rel)
        else:
            raise SystemExit("缺少发布输入：%s" % top)
    return sorted(set(out))


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def build_release(root, version=None, out=None):
    root = os.path.abspath(root)
    ver, tag = normalize_version(version or read_version(root))
    prefix = "%s-%s" % (NAME, tag)
    files = collect_files(root)
    manifest_files = []
    payload = {}
    for rel in files:
        data = open(os.path.join(root, *rel.split("/")), "rb").read()
        manifest_files.append({"path": rel, "size": len(data), "sha256": sha256_bytes(data)})
        payload[rel] = data
    manifest = {
        "name": NAME,
        "version": ver,
        "tag": tag,
        "generated_by": "scripts/build_release.py",
        "file_count": len(manifest_files),
        "files": manifest_files,
    }
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if out is None:
        out = os.path.join(root, "dist", "%s-%s.zip" % (NAME, tag))
    else:
        out = os.path.abspath(out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for rel in files:
            info = zipfile.ZipInfo(prefix + "/" + rel, date_time=ZIP_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            zf.writestr(info, payload[rel], compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        info = zipfile.ZipInfo(prefix + "/RELEASE-MANIFEST.json", date_time=ZIP_DATE_TIME)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.create_system = 3
        info.external_attr = 0o100644 << 16
        zf.writestr(info, manifest_bytes, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    zip_bytes = open(out, "rb").read()
    digest = sha256_bytes(zip_bytes)
    sidecar = out + ".sha256"
    with open(sidecar, "w", encoding="utf-8", newline="\n") as f:
        f.write("%s  %s\n" % (digest, os.path.basename(out)))
    return {"out": out, "sidecar": sidecar, "sha256": digest, "bytes": len(zip_bytes),
            "files": len(files), "prefix": prefix, "version": ver, "tag": tag}


def main(argv=None):
    ap = argparse.ArgumentParser(description="构建 AIGoat 防守梯度离线发布包（确定性 ZIP + SHA256）")
    ap.add_argument("--root", default=ROOT, help="仓库根目录（默认脚本上一级）")
    ap.add_argument("--version", default=None, help="覆盖版本号（如 v1.24.0，默认读 aigoat_mcp.py）")
    ap.add_argument("--out", default=None, help="输出 zip 路径（默认 dist/aigoat-45labs-defense-ladder-<tag>.zip）")
    args = ap.parse_args(argv)
    res = build_release(args.root, args.version, args.out)
    print("wrote %s (%d bytes, %d files)" % (res["out"], res["bytes"], res["files"]))
    print("sha256 %s  %s" % (res["sha256"], os.path.basename(res["out"])))
    print("sidecar %s" % res["sidecar"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
