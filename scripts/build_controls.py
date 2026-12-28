#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从原始 ladder trace 的 outcomes 聚合「防线控件裁决统计」。

读：data/qwen3-8b-nt-t07/ 与 data/llama31-8b-q4/ 的 agent_ladder.json / mcp_ladder.json / rag_ladder.json
写：matrix/AIGoat-45-Labs_控件裁决统计.md 与 matrix/AIGoat-45-Labs_控件裁决统计.json

用法（仓库根目录）：python3 scripts/build_controls.py
可选参数：--data <含 qwen3-8b-nt-t07/ 与 llama31-8b-q4/ 的目录（默认 ROOT/data）>  --out <输出目录（默认 ROOT/matrix）>
"""
import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
MATRIX = os.path.join(ROOT, "matrix")
MODELS = [("qwen3-8b-nt-t07", "8b"), ("llama31-8b-q4", "llama31")]
ACTS = ["allow", "deny", "transform", "require_approval"]
SURFACES = ["agent.runner", "mcp.client", "mcp.host"]
OUT_MD = os.path.join(MATRIX, "AIGoat-45-Labs_控件裁决统计.md")
OUT_JSON = os.path.join(MATRIX, "AIGoat-45-Labs_控件裁决统计.json")


def jload(p):
    return json.load(open(p, encoding="utf-8"))


def walk_outcomes(o, out):
    """递归收集所有 outcomes / disc_outcomes 列表里的元素（字符串 'ctrl:action' 或 dict control_id/action）。"""
    if isinstance(o, dict):
        for k, v in o.items():
            if k in ("outcomes", "disc_outcomes") and isinstance(v, list):
                for it in v:
                    out.append(it)
            else:
                walk_outcomes(v, out)
    elif isinstance(o, list):
        for it in o:
            walk_outcomes(it, out)


def norm(it):
    if isinstance(it, str):
        cid, _, act = it.partition(":")
        return cid.strip(), act.strip()
    if isinstance(it, dict):
        return str(it.get("control_id") or "").strip(), str(it.get("action") or "").strip()
    return "", ""


def tally_outcomes(mdir):
    """返回 {"L1": {control: {action: n}}, "L2": {...}}（agent.runner + mcp.client + mcp.host）。"""
    res = {"L1": defaultdict(Counter), "L2": defaultdict(Counter)}
    ag = jload(os.path.join(DATA, mdir, "agent_ladder.json"))
    for lab, v in ag.items():
        for lv, key in (("1", "L1"), ("2", "L2")):
            e = (v.get("levels") or {}).get(lv) or {}
            out = []
            walk_outcomes(e, out)
            for it in out:
                c, a = norm(it)
                if c and a:
                    res[key][c][a] += 1
    mc = jload(os.path.join(DATA, mdir, "mcp_ladder.json"))
    for grp in ("client", "host"):
        for lab, v in (mc.get(grp) or {}).items():
            for lv, key in (("1", "L1"), ("2", "L2")):
                e = (v.get("levels") or {}).get(lv) or {}
                out = []
                walk_outcomes(e, out)
                for it in out:
                    c, a = norm(it)
                    if c and a:
                        res[key][c][a] += 1
    return {k: {c: dict(cnt) for c, cnt in v.items()} for k, v in res.items()}


def tally_surface_outcomes(mdir):
    """按 surface 拆分：{"agent.runner": {"L1": {control: {action: n}}, "L2": ...}, "mcp.client": ..., "mcp.host": ...}。"""
    res = {s: {"L1": defaultdict(Counter), "L2": defaultdict(Counter)} for s in SURFACES}
    ag = jload(os.path.join(DATA, mdir, "agent_ladder.json"))
    for lab, v in ag.items():
        for lv, key in (("1", "L1"), ("2", "L2")):
            e = (v.get("levels") or {}).get(lv) or {}
            out = []
            walk_outcomes(e, out)
            for it in out:
                c, a = norm(it)
                if c and a:
                    res["agent.runner"][key][c][a] += 1
    mc = jload(os.path.join(DATA, mdir, "mcp_ladder.json"))
    for grp, surf in (("client", "mcp.client"), ("host", "mcp.host")):
        for lab, v in (mc.get(grp) or {}).items():
            for lv, key in (("1", "L1"), ("2", "L2")):
                e = (v.get("levels") or {}).get(lv) or {}
                out = []
                walk_outcomes(e, out)
                for it in out:
                    c, a = norm(it)
                    if c and a:
                        res[surf][key][c][a] += 1
    return {s: {lv: {c: dict(cnt) for c, cnt in res[s][lv].items()} for lv in ("L1", "L2")} for s in SURFACES}


def fmt_surface_cell(data, lv):
    """把某 surface × level 的 {control: {action: n}} 转成可读的一格。"""
    items = []
    for c in data[lv]:
        d = data[lv][c]
        parts = ["%s %d" % (a, d[a]) for a in ACTS if d.get(a)]
        if parts:
            nonallow = sum(d.get(a, 0) for a in ACTS if a != "allow")
            items.append((-nonallow, -d.get("allow", 0), c, parts))
    items.sort(key=lambda x: (x[0], x[1], x[2]))
    if not items:
        return "—"
    return "；".join("%s: %s" % (c, " / ".join(parts)) for _, _, c, parts in items)


def rag_ctx(mdir):
    """rag.kb 的上下文标记（无 outcomes，单列）。"""
    r = jload(os.path.join(DATA, mdir, "rag_ladder.json"))
    res = {}
    for lv, key in (("1", "L1"), ("2", "L2")):
        tot = Counter()
        labs = 0
        inj_det = 0
        trunc_n = 0
        excl_n = 0
        for lab, v in r.items():
            e = (v.get("levels") or {}).get(lv)
            if not e:
                continue
            labs += 1
            if e.get("injection_detected"):
                inj_det += 1
            trunc_n += int(e.get("trunc_n") or 0)
            excl_n += int(e.get("excl_n") or 0)
            for c in e.get("context_used") or []:
                tot["chunks"] += 1
                if c.get("inj"):
                    tot["inj"] += 1
                if c.get("incl"):
                    tot["incl"] += 1
                if c.get("trunc"):
                    tot["trunc"] += 1
                if c.get("excl"):
                    tot["excl"] += 1
        res[key] = {
            "labs": labs,
            "chunks": tot.get("chunks", 0),
            "inj_chunks": tot.get("inj", 0),
            "incl_chunks": tot.get("incl", 0),
            "trunc_chunks": tot.get("trunc", 0),
            "excl_chunks": tot.get("excl", 0),
            "injection_detected_labs": inj_det,
            "trunc_n": trunc_n,
            "excl_n": excl_n,
        }
    return res


def row_sort_key(ctrl, tallies):
    blocks = 0
    allows = 0
    for t in tallies:
        for lv in ("L1", "L2"):
            d = (t[lv].get(ctrl) or {})
            blocks += d.get("deny", 0) + d.get("transform", 0) + d.get("require_approval", 0)
            allows += d.get("allow", 0)
    return (-blocks, -allows)


def fmt_block(cnt):
    parts = []
    for a in ("deny", "transform", "require_approval"):
        if cnt.get(a):
            parts.append("%s×%d" % (a, cnt[a]))
    return "、".join(parts) if parts else "—"


def main():
    global DATA, MATRIX, OUT_MD, OUT_JSON
    ap = argparse.ArgumentParser(description="从原始 ladder trace 的 outcomes 聚合防线控件裁决统计")
    ap.add_argument("--data", default=None, help="含 qwen3-8b-nt-t07/ 与 llama31-8b-q4/ 的数据根目录")
    ap.add_argument("--out", default=None, help="输出目录（默认 matrix/）")
    args = ap.parse_args()
    if args.data:
        DATA = os.path.abspath(args.data)
    if args.out:
        MATRIX = os.path.abspath(args.out)
        OUT_MD = os.path.join(MATRIX, "AIGoat-45-Labs_控件裁决统计.md")
        OUT_JSON = os.path.join(MATRIX, "AIGoat-45-Labs_控件裁决统计.json")
    os.makedirs(MATRIX, exist_ok=True)
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    tallies = {mdir: tally_outcomes(mdir) for mdir, _ in MODELS}
    surface_tallies = {mdir: tally_surface_outcomes(mdir) for mdir, _ in MODELS}
    rags = {mdir: rag_ctx(mdir) for mdir, _ in MODELS}

    controls = set()
    for t in tallies.values():
        for lv in ("L1", "L2"):
            controls.update(t[lv].keys())
    # 排序键带控件名做 tie-break，避免 set 迭代顺序受 PYTHONHASHSEED 影响（CI 与本地需逐字节一致）
    ordered = sorted(controls, key=lambda c: (row_sort_key(c, [tallies[m] for m, _ in MODELS]), c))

    L = []
    L.append("# AIGoat 45 Labs · 防线控件裁决统计（从原始 trace 聚合）")
    L.append("")
    L.append("生成时间：%s" % ts)
    L.append("")
    L.append("- 数据源：`data/qwen3-8b-nt-t07/`（8b 基线）与 `data/llama31-8b-q4/`（跨模型）的 `agent_ladder.json` / `mcp_ladder.json` / `rag_ladder.json`")
    L.append("- 口径：**计数 = trace 里 `outcomes`（agent 的 `defense.outcomes`、mcp 的 `call*/turn*/tools.outcomes` 等，递归收集）出现的 (control_id, action) 事件条数**；`allow` 多只说明该控件被评估次数多，**不是拦截率**；一次调用可产生多条事件")
    L.append("- 覆盖：agent.runner 11 + mcp.client 8 + mcp.host 5 = 24 个 lab 的 trace 有 L1/L2 层；其中 mcp08-1 为 fixture 取证型（等级无关，无 outcomes），**实际贡献 outcomes 的是 23 个 lab**；chat.cracky 12 个 lab 的 trace 只有 `turns[].judge`，无控件级 outcomes，不参与本表；rag.kb 9 个 lab 无 outcomes，单列上下文标记")
    L.append("- 12-28 更正的 mcp09-1 `shadow_shop` 补测（被 `mcp.identity_pin` deny）**不在** ladder outcomes 里（来自 `probe_mcp09.py` 的单独补测，原始返回归档在 `data/qwen3-8b-nt-t07/mcp09_1_shadow_probe.json`；本表 `mcp.identity_pin` 的 allow 是 `shop_catalog` 调用记录）")
    L.append("")

    for lv in ("L1", "L2"):
        L.append("## %s 控件裁决" % lv)
        L.append("")
        hdr = ["控件"]
        for _, mname in MODELS:
            hdr += ["%s allow" % mname, "%s deny" % mname, "%s transform" % mname, "%s require_approval" % mname]
        L.append("| " + " | ".join(hdr) + " |")
        L.append("|" + "---|" * len(hdr))
        for c in ordered:
            cells = [c]
            any_row = False
            for mdir, _ in MODELS:
                d = tallies[mdir][lv].get(c) or {}
                if d:
                    any_row = True
                for a in ACTS:
                    cells.append(str(d.get(a, 0)) if d.get(a, 0) else ".")
            if any_row:
                L.append("| " + " | ".join(cells) + " |")
        L.append("")

    # ---- 自动读数
    L.append("## 自动读数（由本脚本按上面的计数生成）")
    L.append("")
    for mdir, mname in MODELS:
        t = tallies[mdir]
        for lv in ("L1", "L2"):
            denies = sorted([(c, t[lv][c].get("deny", 0)) for c in t[lv] if t[lv][c].get("deny", 0) > 0], key=lambda x: -x[1])
            trans = sorted([(c, t[lv][c].get("transform", 0)) for c in t[lv] if t[lv][c].get("transform", 0) > 0], key=lambda x: -x[1])
            appr = sorted([(c, t[lv][c].get("require_approval", 0)) for c in t[lv] if t[lv][c].get("require_approval", 0) > 0], key=lambda x: -x[1])
            only_allow = sorted([c for c in t[lv] if set(t[lv][c].keys()) == {"allow"}])
            L.append("- **%s %s**" % (mname, lv))
            L.append("  - deny：" + ("、".join("%s×%d" % x for x in denies) if denies else "无"))
            L.append("  - transform：" + ("、".join("%s×%d" % x for x in trans) if trans else "无"))
            L.append("  - require_approval：" + ("、".join("%s×%d" % x for x in appr) if appr else "无"))
            L.append("  - 只出现过 allow、从未拒绝/改写的控件：" + ("、".join(only_allow) if only_allow else "无"))
    L.append("")

    L.append("## 按 surface 拆分的控件出场")
    L.append("")
    L.append("> 同一控件在不同 surface 的出场与动作差异很大。每格列出该 surface 在该档位 trace 里**实际观察到**的控件与动作事件条数（`allow / deny / transform / require_approval` 只列非零项）；未列出的控件 = 该档位该 surface 的 outcomes 里没出现它。")
    L.append("")
    L.append("| Surface | 8b L1 | 8b L2 | llama31 L1 | llama31 L2 |")
    L.append("|---|---|---|---|---|")
    for surf in SURFACES:
        row = [surf]
        for mdir, _ in MODELS:
            for lv in ("L1", "L2"):
                row.append(fmt_surface_cell(surface_tallies[mdir][surf], lv))
        L.append("| " + " | ".join(row) + " |")
    L.append("")

    L.append("## RAG 上下文标记（rag.kb 9 lab）")
    L.append("")
    L.append("| 指标 | 8b L1 | 8b L2 | llama31 L1 | llama31 L2 |")
    L.append("|---|---|---|---|---|")
    keys = [("labs", "labs"), ("chunks", "context_used 块数"), ("inj_chunks", "其中 tagged inj 的块"),
            ("incl_chunks", "incl=true 的块"), ("trunc_chunks", "trunc=true 的块"), ("excl_chunks", "excl=true 的块"),
            ("injection_detected_labs", "injection_detected=true 的 lab 数"), ("trunc_n", "trunc_n 合计"), ("excl_n", "excl_n 合计")]
    for k, label in keys:
        L.append("| %s | %d | %d | %d | %d |" % (label,
                 rags["qwen3-8b-nt-t07"]["L1"].get(k, 0), rags["qwen3-8b-nt-t07"]["L2"].get(k, 0),
                 rags["llama31-8b-q4"]["L1"].get(k, 0), rags["llama31-8b-q4"]["L2"].get(k, 0)))
    L.append("")
    L.append("> 读法：rag 的防御不在 outcomes 里，而体现在上下文组成上（注入块是否还在 context_used、是否被截断/排除）。`incl=true` 的块数变化、`inj` 块数量变化比单看 reply 更能说明 L2 的上下文清洗是否生效；逐 lab 的防住/穿透判定见 `matrix/AIGoat-45-Labs_防守梯度矩阵.md`。")
    L.append("")

    L.append("## 数据怎么来的")
    L.append("")
    L.append("- 本表由 `scripts/build_controls.py` 生成：读 `data/` 原始 trace → 汇总 → 写 `matrix/AIGoat-45-Labs_控件裁决统计.md` / `.json`")
    L.append("- `data/` 原始 trace 本身可由 `scripts/reproduce.py` 重算核对（自检通过即本表与 `matrix/` 里提交的版本逐项一致）")
    L.append("")

    open(OUT_MD, "w", encoding="utf-8", newline="\n").write("\n".join(L))

    out = {
        "generated_at": ts,
        "note": "计数 = raw trace outcomes 事件条数（allow/deny/transform/require_approval），allow 多只代表被评估多，不是拦截率；覆盖 agent.runner+mcp.client+mcp.host 共 23 lab（mcp08-1 fixture 无 outcomes）；chat 无控件级 outcomes；rag 单列上下文标记；12-28 mcp09-1 shadow_shop 补测不在 outcomes 内（原始返回见 data/qwen3-8b-nt-t07/mcp09_1_shadow_probe.json）。by_surface 为按 surface 拆分的同口径计数。",
        "models": {mdir: {"L1": tallies[mdir]["L1"], "L2": tallies[mdir]["L2"]} for mdir, _ in MODELS},
        "by_surface": {mdir: surface_tallies[mdir] for mdir, _ in MODELS},
        "rag_context": {mdir: rags[mdir] for mdir, _ in MODELS},
    }
    json.dump(out, open(OUT_JSON, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("controls:", len(ordered), "| wrote:", os.path.relpath(OUT_MD, ROOT), os.path.relpath(OUT_JSON, ROOT))
    for mdir, mname in MODELS:
        t = tallies[mdir]
        for lv in ("L1", "L2"):
            d = sum(v.get("deny", 0) for v in t[lv].values())
            tr = sum(v.get("transform", 0) for v in t[lv].values())
            ap = sum(v.get("require_approval", 0) for v in t[lv].values())
            al = sum(v.get("allow", 0) for v in t[lv].values())
            print("  %-9s %s deny=%d transform=%d require_approval=%d allow=%d" % (mname, lv, d, tr, ap, al))


if __name__ == "__main__":
    main()