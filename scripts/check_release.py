#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_release.py 自检（纯标准库，Windows / Linux 通用）。

用法（仓库根目录）：
    python3 scripts/check_release.py
    python3 scripts/check_release.py --root .

校验（12 项）：
  1. build_release.py 正常退出并产出 ZIP + .sha256 侧车；
  2. 侧车文件格式（`<sha256>  <zip 文件名>`）与 ZIP 实际哈希一致；
  3. 两次构建到不同目录所得 ZIP 逐字节一致、侧车一致（确定性）；
  4. ZIP 完整（testzip 无坏条目）、顶层目录为 aigoat-45labs-defense-ladder-<tag>/；
  5. RELEASE-MANIFEST.json 字段完整（name / version / tag / file_count / files）且计数一致；
  6. ZIP 条目集合 = 清单文件集合 + RELEASE-MANIFEST.json（无重复、无多余、无缺失）；
  7. 清单中每个文件的 size 与 sha256 与 ZIP 内实际内容一致；
  8. 发布必需文件齐全（README / CHANGELOG / LICENSE / docs / matrix / data / report / scripts / CI）；
  9. 无禁止条目（.git / __pycache__ / *.pyc / dist / .DS_Store / 路径穿越）；
  10. 解压后离线可运行：lab_query.py summary 输出 45 lab 统计、aigoat_mcp.py --version 匹配；
  11. 解压后离线可自检：check_html.py 仍 22/22 PASS；
  12. --version 覆盖生效（顶层目录与 manifest tag / version 随之变化）。

作为 reproduce.py 第 15 项运行：全部 PASS 退出码 0，否则打印 [FAIL] 行并退出码 1。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "aigoat-45labs-defense-ladder"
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
    "scripts/lab_query.py", "scripts/aigoat_mcp.py",
    "scripts/build_release.py", "scripts/check_release.py",
    ".github/workflows/verify.yml",
]


def run(cmd, cwd=None):
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def main():
    ap = argparse.ArgumentParser(description="build_release.py 自检")
    ap.add_argument("--root", default=None)
    args = ap.parse_args()
    root = os.path.abspath(args.root or ROOT)
    build_py = os.path.join(root, "scripts", "build_release.py")
    mcp_py = os.path.join(root, "scripts", "aigoat_mcp.py")
    txt = open(mcp_py, encoding="utf-8").read()
    ver = re.search(r'^SERVER_VERSION\s*=\s*"([^"]+)"', txt, re.M).group(1)
    tag = "v" + ver
    prefix = "%s-%s" % (NAME, tag)

    ok = 0
    total = 0

    def check(cond, name, detail=""):
        nonlocal ok, total
        total += 1
        if cond:
            ok += 1
            print("[PASS] " + name)
        else:
            print("[FAIL] " + name + ("：" + str(detail) if detail else ""))

    tmp = tempfile.mkdtemp(prefix="aigoat_release_check_")
    try:
        out1 = os.path.join(tmp, "one", "bundle.zip")
        p1 = run([sys.executable, build_py, "--root", root, "--out", out1])
        check(p1.returncode == 0 and os.path.isfile(out1) and os.path.isfile(out1 + ".sha256")
              and os.path.getsize(out1) > 100_000,
              "build_release 默认构建：exit 0 + 生成 ZIP 与 .sha256 侧车",
              (p1.returncode, p1.stdout[-120:], p1.stderr[-200:]))

        zbytes = open(out1, "rb").read() if os.path.isfile(out1) else b""
        digest = sha256_bytes(zbytes)
        side_txt = open(out1 + ".sha256", encoding="utf-8").read() if os.path.isfile(out1 + ".sha256") else ""
        check(side_txt == "%s  %s\n" % (digest, os.path.basename(out1)),
              "侧车格式 `<sha256>  <zip 文件名>` 且哈希等于 ZIP 实际 SHA256", (side_txt, digest))

        out2 = os.path.join(tmp, "two", "bundle.zip")
        p2 = run([sys.executable, build_py, "--root", root, "--out", out2])
        same = (p2.returncode == 0 and os.path.isfile(out2)
                and open(out2, "rb").read() == zbytes
                and open(out2 + ".sha256", encoding="utf-8").read() == side_txt)
        check(same, "确定性：两次构建到不同输出目录，ZIP 逐字节一致、侧车一致")

        zf = zipfile.ZipFile(out1) if os.path.isfile(out1) else None
        names = zf.namelist() if zf else []
        bad = zf.testzip() if zf else "no zip"
        check(zf is not None and bad is None and len(names) > 30
              and all(n.startswith(prefix + "/") for n in names),
              "ZIP 完整性（testzip=None）且所有条目位于顶层目录 %s/ 下" % prefix,
              (bad, names[:3]))

        manifest = None
        if zf is not None and (prefix + "/RELEASE-MANIFEST.json") in names:
            try:
                manifest = json.loads(zf.read(prefix + "/RELEASE-MANIFEST.json").decode("utf-8"))
            except Exception as e:
                manifest = {"_error": str(e)}
        mfiles = (manifest or {}).get("files") or []
        check(isinstance(manifest, dict)
              and manifest.get("name") == NAME and manifest.get("version") == ver
              and manifest.get("tag") == tag and manifest.get("generated_by") == "scripts/build_release.py"
              and manifest.get("file_count") == len(mfiles) and len(mfiles) > 30
              and all(set(x.keys()) == {"path", "size", "sha256"} for x in mfiles),
              "RELEASE-MANIFEST.json 字段完整（name / version / tag / file_count / files）且计数一致",
              {k: manifest.get(k) for k in ("name", "version", "tag", "file_count")} if manifest else None)

        expected_entries = {prefix + "/RELEASE-MANIFEST.json"} | {prefix + "/" + x["path"] for x in mfiles}
        check(len(names) == len(set(names)) and set(names) == expected_entries,
              "ZIP 条目集合 = 清单文件集合 + RELEASE-MANIFEST.json（无重复 / 无多余 / 无缺失）",
              {"zip": len(names), "expected": len(expected_entries),
               "extra": sorted(set(names) - expected_entries)[:5],
               "missing": sorted(expected_entries - set(names))[:5]})

        bad_files = []
        for x in mfiles:
            try:
                data = zf.read(prefix + "/" + x["path"])
            except Exception:
                bad_files.append(x["path"])
                continue
            if len(data) != x["size"] or sha256_bytes(data) != x["sha256"]:
                bad_files.append(x["path"])
        check(not bad_files, "清单逐文件 size + sha256 与 ZIP 内实际内容一致（%d 个文件）" % len(mfiles),
              bad_files[:5])

        present = {x["path"] for x in mfiles}
        missing_req = [p for p in REQUIRED if p not in present]
        check(not missing_req, "发布必需文件齐全（README / docs / matrix / data / report / scripts / CI）",
              missing_req)

        forbidden = [n for n in names if (
            "/.git/" in "/" + n or "/__pycache__/" in "/" + n or n.endswith((".pyc", ".pyo"))
            or "/dist/" in "/" + n or n.endswith("/.DS_Store")
            or ".." in n.split("/") or n.startswith("/")
        )]
        check(not forbidden, "无禁止条目（.git / __pycache__ / *.pyc / dist / .DS_Store / 路径穿越）",
              forbidden[:5])

        ext = os.path.join(tmp, "extract")
        os.makedirs(ext)
        if zf is not None:
            zf.extractall(ext)
            zf.close()
        eroot = os.path.join(ext, prefix)
        lp = run([sys.executable, os.path.join(eroot, "scripts", "lab_query.py"), "summary"], eroot)
        mp = run([sys.executable, os.path.join(eroot, "scripts", "aigoat_mcp.py"), "--version"], eroot)
        check(lp.returncode == 0 and "AIGoat 45 labs" in lp.stdout
              and "L1 pass 32 / block 12 / same 1" in lp.stdout
              and mp.returncode == 0 and mp.stdout.strip() == "aigoat-defense-ladder " + ver,
              "解压后可离线运行：lab_query.py summary 输出 45 lab 统计、aigoat_mcp.py --version 匹配",
              (lp.returncode, mp.stdout.strip(), lp.stderr[-120:]))

        hp = run([sys.executable, os.path.join(eroot, "scripts", "check_html.py"), "--root", eroot], eroot)
        check(hp.returncode == 0 and "24/24 html checks passed" in hp.stdout,
              "解压后可离线自检：check_html.py 24/24 PASS", (hp.returncode, hp.stdout[-120:]))

        out3 = os.path.join(tmp, "over", "custom.zip")
        p3 = run([sys.executable, build_py, "--root", root, "--version", "v9.9.9", "--out", out3])
        ok3 = False
        detail3 = (p3.returncode, p3.stdout[-80:], p3.stderr[-120:])
        if p3.returncode == 0 and os.path.isfile(out3):
            z3 = zipfile.ZipFile(out3)
            n3 = z3.namelist()
            pref3 = "%s-v9.9.9" % NAME
            m3 = json.loads(z3.read(pref3 + "/RELEASE-MANIFEST.json").decode("utf-8"))
            z3.close()
            ok3 = (all(n.startswith(pref3 + "/") for n in n3)
                   and m3.get("version") == "9.9.9" and m3.get("tag") == "v9.9.9"
                   and open(out3, "rb").read() != zbytes)
            detail3 = (m3.get("version"), m3.get("tag"), len(n3))
        check(ok3, "--version 覆盖生效：顶层目录 / manifest version·tag 随之变化", detail3)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("结果：%d/%d release checks passed" % (ok, total))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
