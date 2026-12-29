#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线发布包端到端验收（纯标准库，Windows / Linux 通用）。

用法（仓库根目录）：
    python3 scripts/check_bundle.py
    python3 scripts/check_bundle.py --root .

做的事（9 项）：
  1. 用 scripts/build_release.py 构建临时发布包（ZIP + .sha256 侧车）；
  2. scripts/verify_release.py --format json 校验发布包：11 项全 PASS；
  3. scripts/verify_release.py --extract 安全解压到临时目录（去掉顶层目录）；
  4. 解压副本文件齐全：RELEASE-MANIFEST.json / scripts/reproduce.py / check_bundle.py 等；
  5. 解压副本内离线 `lab_query.py summary` 正常（45 lab）；
  6. 解压副本内 `aigoat_mcp.py --version` 等于 manifest.version；
  7. 解压副本内 `check_html.py` 20/20 PASS；
  8. 解压副本内 `verify_release.py` 对同一 ZIP 仍 11 项 PASS（随包校验器可独立使用）；
  9. 解压副本内跑完整 `reproduce.py`：设置 AIGOAT_BUNDLE_SELFCHECK=1 跳过本项（避免递归），
     期望 16/16 PASS、退出码 0。

作为 reproduce.py 第 17 项运行：全部 PASS 退出码 0，否则打印 [FAIL] 行并退出码 1。
包内副本里的 reproduce.py 会因 AIGOAT_BUNDLE_SELFCHECK=1 以 16 项（15 项原自检 + check_verify）运行。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQUIRED_IN_EXTRACT = [
    "README.md", "README.en.md", "CHANGELOG.md", "LICENSE",
    "RELEASE-MANIFEST.json", "docs/index.html", "data/SHA256SUMS",
    "matrix/AIGoat-45-Labs_防守梯度矩阵.json",
    "scripts/reproduce.py", "scripts/build_release.py", "scripts/verify_release.py",
    "scripts/check_verify.py", "scripts/check_bundle.py", "scripts/check_html.py",
    "scripts/lab_query.py", "scripts/aigoat_mcp.py",
]


def run(cmd, cwd=None, env_extra=None):
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)


def last_line(text):
    lines = [l for l in text.strip().splitlines() if l.strip()]
    return lines[-1] if lines else ""


def main():
    ap = argparse.ArgumentParser(description="离线发布包端到端验收（构建 → 校验 → 解压 → 副本内自检）")
    ap.add_argument("--root", default=None)
    args = ap.parse_args()
    root = os.path.abspath(args.root or ROOT)
    build_py = os.path.join(root, "scripts", "build_release.py")
    verify_py = os.path.join(root, "scripts", "verify_release.py")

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

    tmp = tempfile.mkdtemp(prefix="aigoat_bundle_check_")
    try:
        bundle = os.path.join(tmp, "bundle.zip")
        # 1. 构建
        p = run([sys.executable, build_py, "--root", root, "--out", bundle], root)
        check(p.returncode == 0 and os.path.isfile(bundle) and os.path.isfile(bundle + ".sha256")
              and os.path.getsize(bundle) > 100_000,
              "build_release.py 构建临时发布包（ZIP + 侧车）",
              (p.returncode, p.stdout[-120:], p.stderr[-200:]))

        # 2. 校验
        vp = run([sys.executable, verify_py, bundle, "--format", "json"], root)
        try:
            vdata = json.loads(vp.stdout)
        except Exception:
            vdata = {}
        check(vp.returncode == 0 and vdata.get("ok") is True
              and vdata.get("total_checks") == 11 and vdata.get("failed_checks") == 0,
              "verify_release.py：11 项校验全 PASS",
              (vp.returncode, vdata.get("ok"), vdata.get("failed_checks"), vp.stdout[-120:], vp.stderr[-120:]))
        ver = vdata.get("version") or ""
        tag = vdata.get("tag") or ""
        files = vdata.get("file_count") or 0
        verify_digest = vdata.get("sha256") or ""

        # 3. 安全解压
        ext = os.path.join(tmp, "extracted")
        ep = run([sys.executable, verify_py, bundle, "--extract", ext], root)
        check(ep.returncode == 0 and os.path.isdir(ext)
              and "extracted " in ep.stdout,
              "verify_release.py --extract 安全解压到临时目录（去掉顶层目录）",
              (ep.returncode, ep.stdout[-160:], ep.stderr[-160:]))

        # 4. 副本文件齐全 + manifest 一致
        missing = [p for p in REQUIRED_IN_EXTRACT if not os.path.isfile(os.path.join(ext, *p.split("/")))]
        mpath = os.path.join(ext, "RELEASE-MANIFEST.json")
        m_ok = False
        m_info = ""
        if os.path.isfile(mpath):
            try:
                m = json.load(open(mpath, encoding="utf-8"))
                m_ok = (m.get("version") == ver and m.get("tag") == tag
                        and m.get("file_count") == files
                        and all(os.path.isfile(os.path.join(ext, *r["path"].split("/"))) for r in m.get("files", [])))
                m_info = (m.get("version"), m.get("file_count"))
            except Exception as e:
                m_info = str(e)
        check(not missing and m_ok,
              "解压副本文件齐全且 RELEASE-MANIFEST.json 与版本 / 文件数一致",
              (missing[:4], m_info, os.path.isfile(mpath)))

        def ext_py(rel):
            return os.path.join(ext, *rel.split("/"))

        # 5. lab_query summary
        lp = run([sys.executable, ext_py("scripts/lab_query.py"), "summary"], ext)
        check(lp.returncode == 0 and "AIGoat 45 labs" in lp.stdout
              and "L1 pass 32 / block 12 / same 1" in lp.stdout,
              "解压副本离线 lab_query.py summary（45 lab 统计）",
              (lp.returncode, lp.stdout[:120], lp.stderr[-120:]))

        # 6. 版本
        mp = run([sys.executable, ext_py("scripts/aigoat_mcp.py"), "--version"], ext)
        check(mp.returncode == 0 and mp.stdout.strip() == "aigoat-defense-ladder " + ver,
              "解压副本 aigoat_mcp.py --version 与 manifest.version 一致",
              (mp.returncode, mp.stdout.strip(), ver))

        # 7. check_html
        hp = run([sys.executable, ext_py("scripts/check_html.py"), "--root", ext], ext)
        check(hp.returncode == 0 and "20/20 html checks passed" in hp.stdout,
              "解压副本 check_html.py 20/20 PASS",
              (hp.returncode, last_line(hp.stdout)))

        # 8. 副本内校验器仍能校验原 zip
        xp = run([sys.executable, ext_py("scripts/verify_release.py"), bundle, "--format", "json"], ext)
        try:
            xdata = json.loads(xp.stdout)
        except Exception:
            xdata = {}
        check(xp.returncode == 0 and xdata.get("ok") is True
              and xdata.get("sha256") == verify_digest and xdata.get("total_checks") == 11,
              "解压副本内 verify_release.py 对同一 ZIP 仍 11/11 PASS",
              (xp.returncode, xdata.get("ok"), xdata.get("sha256"), xdata.get("total_checks")))

        # 9. 副本内完整 reproduce（16/16，跳过外层 check_bundle 避免递归）
        rp = run([sys.executable, ext_py("scripts/reproduce.py")], ext,
                 env_extra={"AIGOAT_BUNDLE_SELFCHECK": "1"})
        rout = rp.stdout
        check(rp.returncode == 0 and "结果：16/16 一致" in rout and "[FAIL]" not in rout,
              "解压副本内 reproduce.py 完整 16/16 PASS（AIGOAT_BUNDLE_SELFCHECK=1 跳过本项）",
              (rp.returncode, last_line(rout)[:180], rp.stderr[-160:]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("结果：%d/%d bundle checks passed" % (ok, total))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())