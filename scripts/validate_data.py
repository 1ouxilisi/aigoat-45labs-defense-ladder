#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据完整性 + SHA256 溯源校验（纯标准库，Windows / Linux 通用）。

校验内容：
  1. 8b（qwen3-8b-nt-t07）原始 trace：5 个 surface 的 lab 数 = 11/12/9/8/5（合计 45），每个 lab 都有 levels 1、2；
  2. llama31（llama31-8b-q4）原始 trace：45 个 lab 且 lab 集合与 8b 完全一致，每个 lab 都有 levels 0、1、2；
  3. 8b 矩阵 JSON：45 个 lab 的 (surface, lab_id) 与原始 trace 一致，L1/L2 tag 合法，stats 与逐 lab 统计一致；
  4. 跨模型对比 JSON：45 行且 lab 集合一致，disagree 条数与逐行 tag 差异一致，totals 与 stats 合计一致；
  5. data/ 下所有 JSON 的 SHA256 与 data/SHA256SUMS 逐项一致（按 LF 规范化后的字节计算，跨平台稳定）；
     清单外的新增/缺失文件也会报错。

用法（在仓库根目录）：
    python3 scripts/validate_data.py                 # 校验
    python3 scripts/validate_data.py --write-manifest  # 重新生成 data/SHA256SUMS 后再校验
    python3 scripts/validate_data.py --root <repo>   # 指定仓库根目录
"""
import argparse
import hashlib
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SURFACE_LABS = [
    ("agent.runner", 11),
    ("chat.cracky", 12),
    ("rag.kb", 9),
    ("mcp.client", 8),
    ("mcp.host", 5),
]
TOTAL = sum(n for _, n in SURFACE_LABS)
TAGS = {"pass", "block", "same"}
MANIFEST_REL = "data/SHA256SUMS"


def jload(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def sha256_lf(path):
    """按 LF 规范化后的字节计算 SHA256（CRLF → LF），避免 Windows/Linux checkout 行尾差异。"""
    b = open(path, "rb").read().replace(b"\r\n", b"\n")
    return hashlib.sha256(b).hexdigest()


def data_json_files(root):
    out = []
    base = os.path.join(root, "data")
    for dirpath, _dirs, files in os.walk(base):
        for fn in files:
            if fn.endswith(".json"):
                full = os.path.join(dirpath, fn)
                out.append(os.path.relpath(full, root).replace(os.sep, "/"))
    return sorted(out)


def manifest_text(root):
    lines = []
    for rel in data_json_files(root):
        lines.append("%s  %s" % (sha256_lf(os.path.join(root, rel)), rel))
    return "\n".join(lines) + "\n"


def raw_ids(root, mdir):
    """返回 ({(surface, lab_id): 是否有 L0/L1/L2}, 错误列表)。"""
    base = os.path.join(root, "data", mdir)
    items = {}
    errs = []
    specs = [
        ("agent.runner", "agent_ladder.json"),
        ("chat.cracky", "chat_ladder.json"),
        ("rag.kb", "rag_ladder.json"),
    ]
    for surface, fn in specs:
        d = jload(os.path.join(base, fn))
        for lab, v in d.items():
            items[(surface, lab)] = set((v.get("levels") or {}).keys())
    mc = jload(os.path.join(base, "mcp_ladder.json"))
    for grp, surface in (("client", "mcp.client"), ("host", "mcp.host")):
        for lab, v in (mc.get(grp) or {}).items():
            items[(surface, lab)] = set((v.get("levels") or {}).keys())
    return items, errs


def validate_raw(root):
    errs = []
    items8, _ = raw_ids(root, "qwen3-8b-nt-t07")
    itemsl, _ = raw_ids(root, "llama31-8b-q4")
    expected_pairs = set()
    for surface, n in SURFACE_LABS:
        got = sorted(lab for (s, lab) in items8 if s == surface)
        if len(got) != n:
            errs.append("8b %s 数量 %d != %d" % (surface, len(got), n))
        for lab in got:
            lv = items8[(surface, lab)]
            if not {"1", "2"}.issubset(lv):
                errs.append("8b %s/%s 缺少 L1/L2（levels=%s）" % (surface, lab, sorted(lv)))
        expected_pairs.update((surface, lab) for lab in got)
    if set(items8) != expected_pairs or len(items8) != TOTAL:
        errs.append("8b 总 lab 数 %d != %d" % (len(items8), TOTAL))
    if set(itemsl) != set(items8):
        errs.append("llama31 lab 集合与 8b 不一致：多 %s / 少 %s" % (
            sorted(set(itemsl) - set(items8))[:3], sorted(set(items8) - set(itemsl))[:3]))
    for (surface, lab), lv in sorted(itemsl.items()):
        if not {"0", "1", "2"}.issubset(lv):
            errs.append("llama31 %s/%s 缺少 L0/L1/L2（levels=%s）" % (surface, lab, sorted(lv)))
    return items8, errs


def validate_matrix(root, expected_pairs):
    errs = []
    p = os.path.join(root, "matrix", "AIGoat-45-Labs_防守梯度矩阵.json")
    m = jload(p)
    labs = m.get("labs") or []
    pairs = [(x.get("surface"), x.get("lab_id")) for x in labs]
    if len(pairs) != TOTAL or len(set(pairs)) != TOTAL:
        errs.append("矩阵 lab 行数 %d（去重 %d）!= %d" % (len(pairs), len(set(pairs)), TOTAL))
    if set(pairs) != expected_pairs:
        errs.append("矩阵 lab 集合与原始 trace 不一致")
    for x in labs:
        for lv in ("L1", "L2"):
            t = (x.get(lv) or {}).get("tag")
            if t not in TAGS:
                errs.append("矩阵 %s/%s %s tag 非法：%r" % (x.get("surface"), x.get("lab_id"), lv, t))
    stats = m.get("stats") or {}
    if set(stats) != {s for s, _ in SURFACE_LABS}:
        errs.append("矩阵 stats surface 集合不符：%s" % sorted(stats))
    for surface, n in SURFACE_LABS:
        st = stats.get(surface) or {}
        sub = [x for x in labs if x.get("surface") == surface]
        c1 = sum(1 for x in sub if x["L1"].get("tag") == "pass")
        b1 = sum(1 for x in sub if x["L1"].get("tag") == "block")
        c2 = sum(1 for x in sub if x["L2"].get("tag") == "pass")
        b2 = sum(1 for x in sub if x["L2"].get("tag") == "block")
        o2 = sum(1 for x in sub if x["L2"].get("tag") == "same")
        if st.get("n") != n or len(sub) != n:
            errs.append("矩阵 %s n=%r，逐 lab=%d，期望 %d" % (surface, st.get("n"), len(sub), n))
        if st.get("L1_pass") != c1 or st.get("L1_block") != b1:
            errs.append("矩阵 %s L1 stats 与逐 lab 不符" % surface)
        if st.get("L2_pass") != c2 or st.get("L2_block") != b2 or st.get("L2_other") != o2:
            errs.append("矩阵 %s L2 stats 与逐 lab 不符" % surface)
    return errs


def validate_cross(root, expected_pairs):
    errs = []
    p = os.path.join(root, "matrix", "AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json")
    c = jload(p)
    rows = c.get("rows") or []
    pairs = [(x.get("surface"), x.get("lab_id")) for x in rows]
    if len(pairs) != TOTAL or len(set(pairs)) != TOTAL:
        errs.append("跨模型 rows 行数 %d（去重 %d）!= %d" % (len(pairs), len(set(pairs)), TOTAL))
    if set(pairs) != expected_pairs:
        errs.append("跨模型 rows lab 集合与原始 trace 不一致")
    diffs = []
    for x in rows:
        for lv in ("L1", "L2"):
            a = ((x.get("b8") or {}).get(lv) or {}).get("tag")
            b = ((x.get("llama31") or {}).get(lv) or {}).get("tag")
            if a != b:
                diffs.append((x.get("surface"), x.get("lab_id"), lv, a, b))
    dis = c.get("disagree") or []
    if len(diffs) != len(dis):
        errs.append("跨模型逐行 tag 差异 %d 条 != disagree %d 条" % (len(diffs), len(dis)))
    dis_keys = {(d.get("surface"), d.get("lab_id"), d.get("level")) for d in dis}
    if dis_keys != {(s, l, lv) for s, l, lv, _, _ in diffs}:
        errs.append("跨模型 disagree 条目的 (surface, lab, level) 与逐行差异不一致")
    totals = c.get("totals") or {}
    stats = c.get("stats") or {}
    if totals.get("n") != TOTAL:
        errs.append("跨模型 totals.n=%r != %d" % (totals.get("n"), TOTAL))
    sum_keys = ["L0_done", "L0_pass", "cov1", "b8p1", "llp1", "ag1", "cov2", "b8p2", "llp2", "ag2"]
    for k in sum_keys:
        s = sum((v or {}).get(k, 0) for v in stats.values())
        if totals.get(k) != s:
            errs.append("跨模型 totals.%s=%r != stats 合计 %d" % (k, totals.get(k), s))
    return len(diffs), errs


def validate_manifest(root, write=False):
    errs = []
    mp = os.path.join(root, MANIFEST_REL)
    if write:
        os.makedirs(os.path.dirname(mp), exist_ok=True)
        open(mp, "w", encoding="utf-8", newline="\n").write(manifest_text(root))
    if not os.path.isfile(mp):
        return ["缺少 data/SHA256SUMS（可加 --write-manifest 生成）"]
    listed = {}
    for line in open(mp, encoding="utf-8").read().splitlines():
        if not line.strip():
            continue
        h, _, rel = line.partition("  ")
        listed[rel.strip()] = h.strip()
    actual = set(data_json_files(root))
    if set(listed) != actual:
        errs.append("SHA256SUMS 文件清单不一致：多 %s / 少 %s" % (
            sorted(set(listed) - actual)[:3], sorted(actual - set(listed))[:3]))
    for rel in sorted(set(listed) & actual):
        h = sha256_lf(os.path.join(root, rel))
        if listed[rel] != h:
            errs.append("SHA256 不匹配：%s" % rel)
    return errs


def main():
    ap = argparse.ArgumentParser(description="数据完整性 + SHA256 溯源校验")
    ap.add_argument("--root", default=ROOT, help="仓库根目录（默认脚本上一级）")
    ap.add_argument("--write-manifest", action="store_true", help="重新生成 data/SHA256SUMS 后再校验")
    args = ap.parse_args()
    root = os.path.abspath(args.root)

    items8, e1 = validate_raw(root)
    pairs = set(items8)
    e3 = validate_matrix(root, pairs)
    ndiff, e4 = validate_cross(root, pairs)
    e5 = validate_manifest(root, write=args.write_manifest)
    errs = e1 + e3 + e4 + e5

    print("[1/4] 原始 trace：8b %d lab / llama31 %d lab，levels 齐全性与 lab 集合：%s" % (
        len(items8), TOTAL, "OK" if not e1 else "FAIL"))
    print("[2/4] 8b 矩阵：%d lab，tag 合法性与 stats 一致性：%s" % (TOTAL, "OK" if not e3 else "FAIL"))
    print("[3/4] 跨模型对比：%d lab，逐行差异 %d 条 = disagree，totals：%s" % (
        TOTAL, ndiff, "OK" if not e4 else "FAIL"))
    print("[4/4] SHA256 清单：%d 个 data JSON ↔ data/SHA256SUMS：%s" % (
        len(data_json_files(root)), "OK" if not e5 else "FAIL"))
    if errs:
        for e in errs:
            print("  - " + e)
        print("结果：FAIL（%d 项问题）" % len(errs))
        return 1
    print("结果：数据完整性 + SHA256 校验全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())