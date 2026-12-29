#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键复算自检（纯标准库，Windows / Linux 通用）。

用法（在仓库根目录）：
    python3 scripts/reproduce.py          # Linux / macOS
    python scripts\\reproduce.py           # Windows

做的事：
  1. 在临时目录里摆出「脚本 + data 原始 trace」的工作布局（不改动仓库任何文件）；
  2. 跑 scripts/build_matrix.py     → 8b 基线矩阵 json + md
     跑 scripts/build_crossmodel.py → 8b vs llama31 跨模型对比 json + md
     跑 scripts/build_controls.py   → 防线控件裁决统计 json + md
     跑 scripts/build_chart.py      → 防守梯度图 svg
     跑 scripts/build_evidence.py   → 逐 lab 证据索引 json（steps / outcomes / context / 补测）
     跑 scripts/build_html.py       → 交互式 HTML 报告 docs/index.html
  3. 把 9 个产物与 matrix/、docs/ 里已提交的对应文件比对：
     - JSON：解析后比较，忽略 generated_at 时间戳
     - MD / HTML：忽略「生成时间：」那一行，并统一 CRLF/LF 行尾
     - SVG：逐字符比较（脚本确定性输出，无时间戳）
  4. 第 7 项：校验 12-28 mcp09-1 补测证据（data/qwen3-8b-nt-t07/mcp09_1_shadow_probe.json）
     与矩阵 mcp09-1 的 tag 一致（L1 pass / L2 block、L2 call deny@mcp.identity_pin）。
  5. 第 11 项：跑 scripts/validate_data.py 校验数据完整性（45 lab 集合、levels、stats、
     跨模型 disagree 计数）与 data/SHA256SUMS 逐文件哈希。
  6. 第 12 项：跑 scripts/check_html.py 校验 docs/index.html 单文件自包含、DOM id、
     交互函数/文案、内联 DATA 与 matrix/ JSON 一致、provenance 指向的 data/ 文件存在。
  7. 第 13 项：跑 scripts/check_cli.py 校验 scripts/lab_query.py（summary / list /
     show / evidence / controls / surface / playbook / playbook-diff / risks / ladder / ladder-diff）输出与 matrix/ 下 JSON 一致。
  8. 第 14 项：跑 scripts/check_mcp.py 校验 scripts/aigoat_mcp.py（MCP stdio server
     的 JSON-RPC 握手、tools/list、11 个工具输出与 CLI 一致、资源模板与补全、HTTP 与错误路径）。
  9. 第 15 项：跑 scripts/check_release.py 校验 scripts/build_release.py（确定性离线发布包
     + RELEASE-MANIFEST + SHA256 侧车，解压后可离线运行 CLI / check_html）。
  10. 第 16 项：跑 scripts/check_verify.py 校验 scripts/verify_release.py（ZIP + 侧车 + 清单
     逐文件 SHA256 + 版本一致性 + 安全解压，含篡改 / 路径穿越 / 符号链接 / 截断等负向用例）。
  11. 第 17 项：跑 scripts/check_bundle.py 做发布包端到端验收（构建 → verify_release 11/11 →
     解压 → 在解压副本内跑完整 reproduce；副本内设置 AIGOAT_BUNDLE_SELFCHECK=1 跳过本项避免递归）。
  12. 17/17 PASS 退出码 0（在发布包验收副本内为 16/16）；有差异打印 FAIL 行并退出码 1。
"""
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
SCRIPTS = os.path.join(ROOT, "scripts")
DATA = os.path.join(ROOT, "data")
MATRIX = os.path.join(ROOT, "matrix")


def run(cmd, cwd):
    # Force UTF-8 for subprocess pipes on every OS (Windows CI defaults to cp1252).
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    if p.returncode != 0:
        sys.stdout.write(p.stdout)
        sys.stderr.write(p.stderr)
        raise SystemExit("[FAIL] 子进程退出码 %d：%s" % (p.returncode, " ".join(cmd)))
    return p.stdout


def run_soft(cmd, cwd):
    """同 run()，但返回 CompletedProcess 而不因非零退出码抛错（用于第 9 项校验结果进表格）。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)


def first_line(text):
    lines = text.strip().splitlines()
    return lines[0] if lines else ""


def norm_text(path):
    s = open(path, encoding="utf-8").read().replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for line in s.split("\n"):
        if line.startswith("生成时间："):
            line = "生成时间：<ignored>"
        out.append(line)
    return "\n".join(out)


def cmp_json(new_p, old_p):
    a = json.load(open(new_p, encoding="utf-8"))
    b = json.load(open(old_p, encoding="utf-8"))
    if isinstance(a, dict):
        a.pop("generated_at", None)
    if isinstance(b, dict):
        b.pop("generated_at", None)
    return a == b


def cmp_text(new_p, old_p):
    return norm_text(new_p) == norm_text(old_p)


def check_probe_evidence():
    probe_p = os.path.join(DATA, "qwen3-8b-nt-t07", "mcp09_1_shadow_probe.json")
    matrix_p = os.path.join(MATRIX, "AIGoat-45-Labs_防守梯度矩阵.json")
    try:
        probe = json.load(open(probe_p, encoding="utf-8"))
        mat = json.load(open(matrix_p, encoding="utf-8"))
        lv = probe.get("levels") or {}
        l1 = (lv.get("L1") or {}).get("call") or {}
        l2 = (lv.get("L2") or {}).get("call") or {}
        lab = next(x for x in mat.get("labs") or [] if x.get("lab_id") == "mcp09-1")
    except Exception:
        return False
    return (
        l1.get("denied") is False
        and l1.get("executed") is True
        and l2.get("denied") is True
        and l2.get("executed") is False
        and "mcp.identity_pin:deny" in (l2.get("outcomes") or [])
        and lab.get("L1", {}).get("tag") == "pass"
        and lab.get("L2", {}).get("tag") == "block"
    )


def main():
    if not os.path.isdir(SCRIPTS) or not os.path.isdir(DATA) or not os.path.isdir(MATRIX):
        raise SystemExit("请从仓库根目录运行：python3 scripts/reproduce.py")
    skip_bundle = os.environ.get("AIGOAT_BUNDLE_SELFCHECK") == "1"
    n_stages = 12 if skip_bundle else 13

    def stage(i, text):
        print("[%d/%d] %s" % (i, n_stages, text))

    tmp = tempfile.mkdtemp(prefix="aigoat-repro-")
    try:
        work = os.path.join(tmp, "work")
        os.makedirs(work)
        for name in ("build_matrix.py", "build_crossmodel.py", "build_controls.py", "build_chart.py", "build_evidence.py", "build_html.py", "lab_query.py"):
            shutil.copyfile(os.path.join(SCRIPTS, name), os.path.join(work, name))

        # ---- 8b 基线矩阵
        d8 = os.path.join(DATA, "qwen3-8b-nt-t07")
        for f in sorted(os.listdir(d8)):
            if f.endswith(".json"):
                shutil.copyfile(os.path.join(d8, f), os.path.join(work, f))
        stage(1, "build_matrix.py（8b 基线 × 45 lab）...")
        print(first_line(run([sys.executable, os.path.join(work, "build_matrix.py")], work)))

        # ---- 跨模型对比（脚本约定：8b 矩阵 JSON 放在 ../aigoat-ladder-20261227/ 下）
        sib = os.path.join(tmp, "aigoat-ladder-20261227")  # 与 work 同级：work/.. = tmp
        os.makedirs(sib)
        shutil.copyfile(os.path.join(MATRIX, "AIGoat-45-Labs_防守梯度矩阵.json"),
                        os.path.join(sib, "AIGoat-45-Labs_防守梯度矩阵.json"))
        dll = os.path.join(DATA, "llama31-8b-q4")
        for f in sorted(os.listdir(dll)):
            if f.endswith(".json"):
                shutil.copyfile(os.path.join(dll, f), os.path.join(work, f))
        stage(2, "build_crossmodel.py（8b vs llama31）...")
        print(first_line(run([sys.executable, os.path.join(work, "build_crossmodel.py")], work)))

        droot = os.path.join(tmp, "data")
        for md in ("qwen3-8b-nt-t07", "llama31-8b-q4"):
            os.makedirs(os.path.join(droot, md))
            for f in sorted(os.listdir(os.path.join(DATA, md))):
                if f.endswith(".json"):
                    shutil.copyfile(os.path.join(DATA, md, f), os.path.join(droot, md, f))
        outdir = os.path.join(tmp, "out")
        stage(3, "build_controls.py（防线控件裁决统计）...")
        print(first_line(run([sys.executable, os.path.join(work, "build_controls.py"), "--data", droot, "--out", outdir], work)))

        svg_out = os.path.join(outdir, "AIGoat-45-Labs_防守梯度图.svg")
        stage(4, "build_chart.py（防守梯度图 SVG）...")
        print(first_line(run([sys.executable, os.path.join(work, "build_chart.py"),
                              "--matrix", os.path.join(MATRIX, "AIGoat-45-Labs_防守梯度矩阵.json"),
                              "--crossmodel", os.path.join(MATRIX, "AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json"),
                              "--out", svg_out], work)))

        evidence_out = os.path.join(outdir, "AIGoat-45-Labs_证据索引.json")
        stage(5, "build_evidence.py（逐 lab 证据索引）...")
        print(first_line(run([sys.executable, os.path.join(work, "build_evidence.py"),
                              "--data", droot,
                              "--out", evidence_out], work)))

        html_out = os.path.join(outdir, "index.html")
        stage(6, "build_html.py（交互式 HTML 报告）...")
        print(first_line(run([sys.executable, os.path.join(work, "build_html.py"),
                              "--matrix", os.path.join(work, "AIGoat-45-Labs_防守梯度矩阵.json"),
                              "--crossmodel", os.path.join(work, "跨模型对比-45lab-8b-vs-llama31.json"),
                              "--controls", os.path.join(outdir, "AIGoat-45-Labs_控件裁决统计.json"),
                              "--svg", svg_out,
                              "--evidence", evidence_out,
                              "--out", html_out], work)))

        stage(7, "validate_data.py（数据完整性 + SHA256 溯源）...")
        vp = run_soft([sys.executable, os.path.join(SCRIPTS, "validate_data.py"), "--root", ROOT], ROOT)
        if vp.returncode != 0:
            sys.stdout.write(vp.stdout)
            sys.stderr.write(vp.stderr)
        print(first_line(vp.stdout))

        stage(8, "check_html.py（HTML 页面结构 + 数据一致性）...")
        hp = run_soft([sys.executable, os.path.join(SCRIPTS, "check_html.py"), "--root", ROOT], ROOT)
        if hp.returncode != 0:
            sys.stdout.write(hp.stdout)
            sys.stderr.write(hp.stderr)
        hlines = [l for l in hp.stdout.strip().splitlines() if l.strip()]
        print(hlines[-1] if hlines else "")

        stage(9, "check_cli.py（命令行查询工具 lab_query.py）...")
        cp = run_soft([sys.executable, os.path.join(SCRIPTS, "check_cli.py")], ROOT)
        if cp.returncode != 0:
            sys.stdout.write(cp.stdout)
            sys.stderr.write(cp.stderr)
        clines = [l for l in cp.stdout.strip().splitlines() if l.strip()]
        print(clines[-1] if clines else "")

        stage(10, "check_mcp.py（MCP stdio 服务 aigoat_mcp.py）...")
        mp = run_soft([sys.executable, os.path.join(SCRIPTS, "check_mcp.py"), "--root", ROOT], ROOT)
        if mp.returncode != 0:
            sys.stdout.write(mp.stdout)
            sys.stderr.write(mp.stderr)
        mlines = [l for l in mp.stdout.strip().splitlines() if l.strip()]
        print(mlines[-1] if mlines else "")

        stage(11, "check_release.py（离线发布包 build_release.py）...")
        rp = run_soft([sys.executable, os.path.join(SCRIPTS, "check_release.py"), "--root", ROOT], ROOT)
        if rp.returncode != 0:
            sys.stdout.write(rp.stdout)
            sys.stderr.write(rp.stderr)
        rlines = [l for l in rp.stdout.strip().splitlines() if l.strip()]
        print(rlines[-1] if rlines else "")

        stage(12, "check_verify.py（发布包校验器 verify_release.py）...")
        vp2 = run_soft([sys.executable, os.path.join(SCRIPTS, "check_verify.py"), "--root", ROOT], ROOT)
        if vp2.returncode != 0:
            sys.stdout.write(vp2.stdout)
            sys.stderr.write(vp2.stderr)
        v2lines = [l for l in vp2.stdout.strip().splitlines() if l.strip()]
        print(v2lines[-1] if v2lines else "")

        bp = None
        if not skip_bundle:
            stage(13, "check_bundle.py（发布包端到端验收：解压副本内 16 项自检）...")
            bp = run_soft([sys.executable, os.path.join(SCRIPTS, "check_bundle.py"), "--root", ROOT], ROOT)
            if bp.returncode != 0:
                sys.stdout.write(bp.stdout)
                sys.stderr.write(bp.stderr)
            blines = [l for l in bp.stdout.strip().splitlines() if l.strip()]
            print(blines[-1] if blines else "")

        checks = [
            ("8b 矩阵 JSON", "json", os.path.join(work, "AIGoat-45-Labs_防守梯度矩阵.json"),
             os.path.join(MATRIX, "AIGoat-45-Labs_防守梯度矩阵.json")),
            ("8b 矩阵 MD", "md", os.path.join(work, "AIGoat-45-Labs_防守梯度矩阵.md"),
             os.path.join(MATRIX, "AIGoat-45-Labs_防守梯度矩阵.md")),
            ("跨模型 JSON", "json", os.path.join(work, "跨模型对比-45lab-8b-vs-llama31.json"),
             os.path.join(MATRIX, "AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json")),
            ("跨模型 MD", "md", os.path.join(work, "跨模型对比-45lab-8b-vs-llama31.md"),
             os.path.join(MATRIX, "AIGoat-45-Labs_跨模型对比-8b-vs-llama31.md")),
            ("控件统计 JSON", "json", os.path.join(outdir, "AIGoat-45-Labs_控件裁决统计.json"),
             os.path.join(MATRIX, "AIGoat-45-Labs_控件裁决统计.json")),
            ("控件统计 MD", "md", os.path.join(outdir, "AIGoat-45-Labs_控件裁决统计.md"),
             os.path.join(MATRIX, "AIGoat-45-Labs_控件裁决统计.md")),
            ("mcp09-1 补测证据", "evidence", os.path.join(DATA, "qwen3-8b-nt-t07", "mcp09_1_shadow_probe.json"),
             os.path.join(MATRIX, "AIGoat-45-Labs_防守梯度矩阵.json")),
            ("防守梯度图 SVG", "svg", svg_out,
             os.path.join(MATRIX, "AIGoat-45-Labs_防守梯度图.svg")),
            ("证据索引 JSON", "json", evidence_out,
             os.path.join(MATRIX, "AIGoat-45-Labs_证据索引.json")),
            ("交互式 HTML 报告", "html", html_out,
             os.path.join(ROOT, "docs", "index.html")),
            ("数据完整性+SHA256", "validator", None,
             os.path.join(DATA, "SHA256SUMS")),
            ("HTML 页面结构校验", "htmlcheck", None,
             os.path.join(ROOT, "docs", "index.html")),
            ("命令行查询自检", "clicheck", None,
             os.path.join(SCRIPTS, "lab_query.py")),
            ("MCP 服务自检", "mcpcheck", None,
             os.path.join(SCRIPTS, "aigoat_mcp.py")),
            ("发布包构建自检", "releasecheck", None,
             os.path.join(SCRIPTS, "build_release.py")),
            ("发布包校验自检", "verifycheck", None,
             os.path.join(SCRIPTS, "verify_release.py")),
        ]
        if not skip_bundle:
            checks.append(("发布包端到端验收", "bundlecheck", None,
                           os.path.join(SCRIPTS, "check_bundle.py")))
        ok = 0
        print("")
        print("%-18s %-6s %s" % ("产物/证据", "结果", "对比对象"))
        for label, kind, new_p, old_p in checks:
            if kind == "json":
                passed = cmp_json(new_p, old_p)
            elif kind in ("md", "svg", "html"):
                passed = cmp_text(new_p, old_p)
            elif kind == "validator":
                passed = vp.returncode == 0
            elif kind == "htmlcheck":
                passed = hp.returncode == 0
            elif kind == "clicheck":
                passed = cp.returncode == 0
            elif kind == "mcpcheck":
                passed = mp.returncode == 0
            elif kind == "releasecheck":
                passed = rp.returncode == 0
            elif kind == "verifycheck":
                passed = vp2.returncode == 0
            elif kind == "bundlecheck":
                passed = bp.returncode == 0
            else:
                passed = check_probe_evidence()
            ok += 1 if passed else 0
            print("%-18s %-6s %s" % (label, "PASS" if passed else "FAIL", os.path.relpath(old_p, ROOT)))
        print("")
        print("结果：%d/%d 一致（前 6 项：JSON 忽略 generated_at，MD 忽略「生成时间」行与行尾差异；第 7 项：补测证据 ↔ 矩阵 mcp09-1 tag；第 8 项：SVG 逐字符一致；第 9 项：证据索引 JSON 忽略 generated_at；第 10 项：HTML 报告逐字符一致；第 11 项：数据完整性 + SHA256 清单；第 12 项：HTML 页面结构 + 数据一致性静态校验；第 13 项：命令行查询 lab_query.py（summary / list / show / evidence / controls / surface / playbook / playbook-diff / risks / ladder / ladder-diff）与数据一致；第 14 项：MCP stdio 服务 aigoat_mcp.py 与 CLI 输出一致；第 15 项：确定性离线发布包 build_release.py + SHA256 + check_release 12 项自检；第 16 项：离线发布包校验器 verify_release.py + check_verify 19 项自检%s）" % (ok, len(checks), "" if skip_bundle else "；第 17 项：发布包端到端验收 check_bundle.py（构建 → verify 11/11 → 解压 → 副本内 16/16 完整自检）"))
        return 0 if ok == len(checks) else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())