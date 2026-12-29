#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""docs/index.html 静态结构与数据一致性校验（纯标准库）。

用法（仓库根目录）：
    python3 scripts/check_html.py
    python3 scripts/check_html.py --html docs/index.html --root .

校验：
  1. 单文件自包含：无外链 <script src> / <link> / @import / url(http…) / <img src=http…>
  2. 内联 DATA JSON 可解析，且与 matrix/ 下的矩阵 / 跨模型 / 控件统计 / 证据索引 JSON 一致
     （45 lab 集合、cross 45 行、disagree 6 条、evidence 45 lab、L0 覆盖 32 lab、provenance 5 surface）
  3. 页面必备 DOM id、交互函数与文案（筛选 / 表头排序 / 跨模型不一致 / 搜索高亮 / CSV·MD 导出 /
     URL 筛选排序同步与重置 / 打印样式 / 证据弹窗与复制证据 JSON / 溯源与复现 / MCP 11 工具 + 10 静态资源（控件统计 / 报告 / 总览 / SVG）+ 注解与结构化输出 + Prompts + Completions + Streamable HTTP（Origin / Bearer）与复制启动命令 / 防守选型建议 / 残余风险登记册与双模型证据对照）
  4. 报告正文卡片：页内目录 12 锚点、官方偏差 10 行、边角 5 行、meta description + Open Graph 标签、@media print
  5. 无未替换占位符（__DATA__ / __SVG__ / __PLAYBOOK__），内联 SVG 存在；防守选型区块含 8b 基线关键内容、
     模型/surface 切换器与逐 lab 证据按钮；内联 12 份 playbook 与 lab_query.build_playbook 同源、6 份 playbook_diff 与 lab_query.build_playbook_diff 同源、
     6 份 risks 与 lab_query.build_risks 同源；内联 ladder 与 lab_query.build_ladder 同源；内联 ladder_diff 与 lab_query.build_ladder_diff 同源；跨模型差异视图 / 复制 Markdown / URL 参数；残余风险区块与双模型证据对照弹窗；
     防守阶梯区块含两模型首次不再穿透档位 / 控件级归因 / 阶梯差异筛选与阶梯证据对照；阶梯差异审计区块含防御相关 / 判据误伤 / 模型差异 / L0 未照做分类筛选；溯源元数据指向的 data/ 文件真实存在

作为 reproduce.py 第 12 项运行：全部 PASS 退出码 0，否则打印 [FAIL] 行并退出码 1。
"""
import argparse
import json
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATRIX = os.path.join(ROOT, "matrix")
DOCS = os.path.join(ROOT, "docs", "index.html")

SURFACES = ["agent.runner", "chat.cracky", "rag.kb", "mcp.client", "mcp.host"]
MODELS = ["qwen3-8b-nt-t07", "llama31-8b-q4"]

REQUIRED_IDS = [
    "chart", "takeaways", "playbook", "matrix", "cross", "controls", "deviations", "notes", "repro",
    "repro-copy", "repro-tip", "mcp-copy", "mcp-tip",
    "surface-seg", "matrix-q", "l1only", "crossonly", "crossonly-n",
    "export-csv", "copy-md", "export-tip", "matrix-count", "matrix-rows", "matrix-sort",
    "copy-view", "view-tip", "reset-filters", "print-page",
    "diffonly", "cross-count", "cross-rows", "diff-list",
    "controls-note", "controls-rows", "rag-rows",
    "ev-modal", "ev-title", "ev-sub", "ev-close", "ev-model-seg", "ev-level-seg",
    "ev-link", "ev-copy-json", "ev-copy-tip", "ev-body", "ev-copy-cmd", "ev-cmd-tip",
    "pb-model-seg", "pb-surface-seg", "pb-count", "pb-body", "pb-copy-md", "pb-tip",
    "risks", "risk-scope-seg", "risk-cat-seg", "risk-count", "risk-summary", "risk-body", "risk-limits",
    "ladder", "ladder-surface-seg", "ladder-delta-seg", "ladder-count", "ladder-summary", "ladder-body", "ladder-note",
    "ladder-audit", "audit-surface-seg", "audit-cat-seg", "audit-count", "audit-summary", "audit-body", "audit-note",
    "cmp-modal", "cmp-title", "cmp-sub", "cmp-body", "cmp-close",
]

REQUIRED_CODE = [
    "function hl(",
    "function crossDisagree(",
    "function filteredMatrix(",
    "function exportFilteredCsv(",
    "function copyFilteredMarkdown(",
    "function openEvidence(",
    "function provSection(",
    "function provSourceHtml(",
    "EV_LEVELS = [\"L0\", \"L1\", \"L2\"]",
    "const DATA = ",
    "function bindCopyButton(",
    "function stateToQuery(",
    "const SORT_KEYS = ",
    "function sortMatrix(",
    "function syncSortIndicators(",
    "function syncUrlFromState(",
    "function initStateFromUrl(",
    "function applyStateToControls(",
    "new URLSearchParams(location.search)",
    "window.print()",
    "function renderPlaybook(",
    "function renderPlaybookDiff(",
    "function currentPlaybookMarkdown(",
    "DATA.playbooks",
    "DATA.playbook_diff",
    "DATA.risks",
    "DATA.ladder",
    "DATA.ladder_diff",
    "data-pb-lab",
    "function renderRisks(",
    "function openRiskCompare(",
    "function renderLadder(",
    "function openLadderCompare(",
    "function ladderProfileCell(",
    "function renderAudit(",
    "function auditBadgeCls(",
    "AUDIT_CAT_KEYS",
    "function renderEvidencePane(",
    "function closeRiskCompare(",
    'pbState.model !== "8b"',
    'pbm',
    'pbs',
    'p.set("rks"',
    'p.set("rkc"',
    'p.set("lds"',
    'p.set("ldd"',
    'p.set("las"',
    'p.set("lac"',
]

REQUIRED_TEXT = [
    "导出筛选 CSV",
    "复制筛选 Markdown",
    "仅看跨模型不一致",
    "溯源与复现（原始数据文件 / 实验脚本 / 重建命令）",
    "在 GitHub 打开",
    "复制实验命令",
    "复现自检 <b>17/17</b>",
    "溯源 + 复现 <b>45</b> labs",
    "核心结论与防守启示",
    "与官方 expected_by_level 的 10 条偏差",
    "值得记住的 5 个边角",
    "方法坑（复现必看）",
    "诚实边界（Limits）",
    "怎么复跑",
    "命令行速查（可选）",
    "scripts/lab_query.py",
    "复制筛选链接",
    "重置筛选",
    "打印 / 导出 PDF",
    "复制原始证据 JSON",
    "筛选与排序同步到地址栏",
    "MCP 接入（可选）",
    "复制启动命令",
    "scripts/aigoat_mcp.py",
    "aigoat_summary",
    "aigoat_evidence",
    "点击表头可排序",
    "穿透 → 防住 → 等级无关",
    "resources/list",
    "aigoat://dataset/summary",
    "prompts/list",
    "l1_bypass_review",
    "completion/complete",
    "ref/prompt",
    "--http 127.0.0.1:8787",
    "POST /mcp",
    "--http-token",
    "Origin",
    "annotations",
    "structuredContent",
    "aigoat_controls",
    "aigoat_surface",
    "aigoat_playbook",
    "lab_query.py playbook",
    "防守选型建议（部署清单）",
    "不是单控件消融实验",
    "lab_query.py surface",
    "aigoat://surface/{surface}",
    "aigoat://dataset/controls",
    "aigoat://report/defense-ladder",
    "aigoat://overview/defense-ladder",
    "aigoat://chart/defense-ladder",
    "离线发布包（可选）",
    "build_release.py",
    "check_release.py",
    "RELEASE-MANIFEST.json",
    "校验发布包（可选）",
    "verify_release.py",
    "check_verify.py",
    "--extract DIR",
    "端到端验收发布包（可选）",
    "check_bundle.py",
    "AIGOAT_BUNDLE_SELFCHECK",
    "12 份单模型视图 + 6 份差异视图",
    "含逐控件归因 labs",
    "qwen3-8b-nt-t07（8b 基线）",
    "llama31-8b-q4",
    "跨模型差异",
    "复制当前视图 Markdown",
    "11 个只读工具",
    "aigoat_playbook_diff",
    "aigoat_risks",
    "aigoat_ladder",
    "aigoat_ladder_diff",
    "残余风险登记册",
    "防守阶梯剖面",
    "首次不再穿透",
    "阶梯对照",
    "无控件级归因",
    "llama31 更早",
    "对照证据",
    "真穿透",
    "判据误伤",
    "模型差异",
    "边界与口径（5 项）",
    "非单控件消融",
]


def jload(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def extract_embedded_data(html):
    marker = "const DATA = "
    start = html.index(marker) + len(marker)
    end = html.index(";\nconst SURFACES", start)
    return json.loads(html[start:end])


def main():
    ap = argparse.ArgumentParser(description="docs/index.html 静态结构与数据一致性校验")
    ap.add_argument("--html", default=None)
    ap.add_argument("--root", default=None)
    args = ap.parse_args()
    root = os.path.abspath(args.root or ROOT)
    html_p = args.html or os.path.join(root, "docs", "index.html")
    matrix_p = os.path.join(root, "matrix", "AIGoat-45-Labs_防守梯度矩阵.json")
    cross_p = os.path.join(root, "matrix", "AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json")
    ctrl_p = os.path.join(root, "matrix", "AIGoat-45-Labs_控件裁决统计.json")
    ev_p = os.path.join(root, "matrix", "AIGoat-45-Labs_证据索引.json")

    html = open(html_p, encoding="utf-8").read()
    matrix = jload(matrix_p)
    cross = jload(cross_p)
    controls = jload(ctrl_p)
    index = jload(ev_p)

    fails = []
    passes = []

    def check(ok, name, detail=""):
        if ok:
            passes.append("[PASS] " + name)
        else:
            fails.append("[FAIL] " + name + ("：" + detail if detail else ""))

    # ---- 1. 单文件自包含 & 无占位符 & 内联 SVG
    ext = []
    if re.search(r"<script\b[^>]*\bsrc\s*=", html, re.I):
        ext.append("<script src>")
    if re.search(r"<link\b", html, re.I):
        ext.append("<link>")
    if re.search(r"@import\b", html, re.I):
        ext.append("@import")
    if re.search(r"url\(\s*['\"]?https?:", html, re.I):
        ext.append("url(http)")
    if re.search(r"<img\b[^>]*\bsrc\s*=\s*['\"]https?:", html, re.I):
        ext.append("<img src=http>")
    check(not ext, "单文件自包含（无外链脚本 / 样式 / 资源）", ", ".join(ext))
    check("__DATA__" not in html and "__SVG__" not in html and "__PLAYBOOK__" not in html,
          "占位符已全部替换（__DATA__ / __SVG__ / __PLAYBOOK__）")
    check(html.count("<svg") >= 1 and html.count("</svg>") >= 1, "内联防守梯度 SVG 存在")

    # ---- 2. 内联 DATA 可解析且与 matrix/ 文件一致
    data = None
    try:
        data = extract_embedded_data(html)
        check(True, "内联 DATA JSON 可解析（%d labs / %d evidence labs）" % (
            len(data.get("matrix", {}).get("labs") or []),
            len(data.get("evidence", {}).get("labs") or [])))
    except Exception as e:  # noqa
        check(False, "内联 DATA JSON 可解析", repr(e))

    if data is not None:
        emb_keys = [(x.get("surface"), x.get("lab_id")) for x in data["matrix"]["labs"]]
        mat_keys = [(x.get("surface"), x.get("lab_id")) for x in matrix.get("labs") or []]
        check(emb_keys == mat_keys and len(mat_keys) == 45,
              "矩阵 45 lab 集合 / 顺序与矩阵 JSON 一致", "embedded=%d file=%d" % (len(emb_keys), len(mat_keys)))

        cross_rows = data["cross"].get("rows") or []
        check(len(cross_rows) == len(cross.get("rows") or []) == 45
              and len(data["cross"].get("disagree") or []) == len(cross.get("disagree") or []) == 6,
              "跨模型 45 行 + 6 条不一致与跨模型 JSON 一致")

        ev_keys = [(x.get("surface"), x.get("lab_id")) for x in data["evidence"]["labs"]]
        check(set(ev_keys) == set(mat_keys) and len(ev_keys) == 45,
              "证据索引 45 lab 与矩阵集合一致（集合，不要求顺序）")
        check(data["evidence"]["labs"] == index.get("labs"),
              "内联证据索引 labs 与 matrix/AIGoat-45-Labs_证据索引.json 逐字段一致")
        check(data["evidence"].get("provenance") == index.get("provenance"),
              "内联 provenance 与证据索引 provenance 一致")

        l0_counts = index.get("l0_counts") or {}
        l0_total = 0
        l0_by_surface = {}
        for lab in data["evidence"]["labs"]:
            if isinstance((lab.get(MODELS[0]) or {}).get("L0"), dict):
                l0_total += 1
                l0_by_surface[lab["surface"]] = l0_by_surface.get(lab["surface"], 0) + 1
        check(l0_total == sum(l0_counts.values()) == 32
              and all(l0_counts.get(s, 0) == l0_by_surface.get(s, 0) for s in SURFACES),
              "L0 原始摘要覆盖 32 lab（11+12+9）且与 l0_counts 一致", "l0=%d %s" % (l0_total, l0_by_surface))
        check(MODELS[0] in (data["controls"].get("models") or {}) and MODELS[1] in (data["controls"].get("models") or {}),
              "控件统计包含两个模型")
        try:
            sc_dir = os.path.join(root, "scripts")
            if sc_dir not in sys.path:
                sys.path.insert(0, sc_dir)
            import lab_query as lq
            pbs = data.get("playbooks") or {}
            exp8 = lq.build_playbook(matrix, cross, controls, None, "8b")
            expl = lq.build_playbook(matrix, cross, controls, "agent.runner", "llama31")
            pb_ok = (sorted(pbs.keys()) == ["8b", "llama31"]
                     and all(sorted((pbs.get(m) or {}).keys()) == sorted(["all"] + SURFACES) for m in ("8b", "llama31"))
                     and sum(len(pbs.get(m) or {}) for m in pbs) == 12
                     and pbs.get("8b", {}).get("all") == exp8
                     and pbs.get("llama31", {}).get("agent.runner") == expl
                     and len(((pbs.get("8b", {}).get("all") or {}).get("recommended_stack") or [{}])[0].get("labs") or []) == 9)
            check(pb_ok, "内联 12 份 playbook 与 lab_query.build_playbook 同源（8b 全量 / llama31 agent.runner + 首项 9 labs）")
            pbd = data.get("playbook_diff") or {}
            exd = lq.build_playbook_diff(matrix, cross, controls, None)
            exc = lq.build_playbook_diff(matrix, cross, controls, "chat.cracky")
            pbd_ok = (sorted(pbd.keys()) == sorted(["all"] + SURFACES) and len(pbd) == 6
                      and pbd.get("all") == exd and pbd.get("chat.cracky") == exc
                      and exd["summary"]["model_sensitive_controls"] == 2
                      and exd["summary"]["cross_disagree"] == 6
                      and exc["stack"] == [])
            check(pbd_ok, "内联 6 份 playbook_diff 与 lab_query.build_playbook_diff 同源（all 敏感控件 2 / chat 6 条不一致 / stack=[]）")
            risks = data.get("risks") or {}
            exr = lq.build_risks(matrix, cross, controls, index, None)
            excr = lq.build_risks(matrix, cross, controls, index, "chat.cracky")
            risks_ok = (sorted(risks.keys()) == sorted(["all"] + SURFACES) and len(risks) == 6
                        and risks.get("all") == exr and risks.get("chat.cracky") == excr
                        and exr["summary"]["disagreements"] == 6
                        and exr["summary"]["l2_residual_risk"] == 2
                        and exr["summary"]["l0_covered"] == 32
                        and len(exr["items"]) == 6 and len(exr["limits"]) == 5)
            check(risks_ok, "内联 6 份 risks 与 lab_query.build_risks 同源（6 条不一致 / L2 残余 2 / L0 32/45 / 5 条边界）")
            ladder = data.get("ladder") or {}
            exl = lq.build_ladder(matrix, cross, index)
            ladder_ok = (ladder == exl
                         and ladder.get("summary", {}).get("labs") == 45
                         and ladder.get("summary", {}).get("profile_same") == 35
                         and ladder.get("summary", {}).get("profile_different") == 10
                         and ladder.get("summary", {}).get("llama31_earlier") == 7
                         and ladder.get("summary", {}).get("llama31_residual_only") == 3
                         and ladder.get("summary", {}).get("b8", {}).get("L0") == 0 and ladder.get("summary", {}).get("b8", {}).get("L2") == 32
                         and ladder.get("summary", {}).get("llama31", {}).get("L0") == 6 and ladder.get("summary", {}).get("llama31", {}).get("residual") == 3
                         and len(ladder.get("items", [])) == 45)
            check(ladder_ok, "内联 ladder 与 lab_query.build_ladder 同源（45 lab / 阶梯一致 35 / llama31 更早 7 / 仅残余 3）")
            ld = data.get("ladder_diff") or {}
            exld_all = lq.build_ladder_diff(matrix, cross, index)
            exld_chat = lq.build_ladder_diff(matrix, cross, index, "chat.cracky")
            ladder_diff_ok = (sorted(ld.keys()) == sorted(["all"] + SURFACES) and len(ld) == 6
                              and ld.get("all") == exld_all and ld.get("chat.cracky") == exld_chat
                              and exld_all["summary"]["deltas"] == 10
                              and exld_all["summary"]["defense_relevant"] == 2
                              and exld_all["summary"]["not_defense_relevant"] == 8
                              and exld_all["summary"]["by_category"] == {"true_exploit": 1, "half_true": 1,
                                                                          "judge_false_positive": 1, "model_difference": 3,
                                                                          "l0_noncompliance": 4, "other": 0}
                              and exld_chat["summary"]["deltas"] == 6 and exld_chat["summary"]["defense_relevant"] == 2)
            check(ladder_diff_ok, "内联 6 份 ladder_diff 与 lab_query.build_ladder_diff 同源（10 条差异 / 防御相关 2 / 判据误伤 1 / 模型差异 3 / L0 未照做 4）")
        except Exception as e:  # noqa
            check(False, "内联 12 份 playbook 与 lab_query.build_playbook 同源", repr(e))

    # ---- 3. DOM id / 交互函数 / 文案标记
    missing_ids = [i for i in REQUIRED_IDS if ('id="%s"' % i) not in html]
    check(not missing_ids, "必备 DOM id（%d 个）" % len(REQUIRED_IDS), ", ".join(missing_ids))
    missing_code = [c for c in REQUIRED_CODE if c not in html]
    check(not missing_code, "交互函数 / 常量标记（%d 项）" % len(REQUIRED_CODE), ", ".join(missing_code))
    missing_text = [t for t in REQUIRED_TEXT if t not in html]
    check(not missing_text, "功能文案标记（%d 项）" % len(REQUIRED_TEXT), ", ".join(missing_text))

    # ---- 3b. 页内目录 / 报告正文卡片 / 分享元信息
    toc_targets = ["chart", "takeaways", "playbook", "matrix", "cross", "controls", "risks", "ladder", "ladder-audit", "deviations", "notes", "repro"]
    missing_toc = [t for t in toc_targets if ('href="#%s"' % t) not in html]
    check(not missing_toc, "页内目录 12 个锚点齐全", ", ".join(missing_toc))
    pb_start = html.find('<section class="card" id="playbook">')
    pb_end = html.find("</section>", pb_start)
    pb_html = html[pb_start:pb_end] if pb_start >= 0 and pb_end > pb_start else ""
    check(pb_start >= 0 and all(k in pb_html for k in ["防守选型建议", "rag.context_sanitisation", "tool.approval", "L1 仍穿透"])
          and 'data-pb-model="llama31"' in pb_html and 'data-pb-surface="rag.kb"' in pb_html
          and 'class="link-btn pb-lab"' in pb_html and "pb-model-seg" in pb_html
          and 'data-pb-model="diff"' in pb_html and 'id="pb-copy-md"' in pb_html,
          "防守选型区块含 8b 基线关键内容 + 模型/surface 切换器 + lab 证据按钮")
    rk_start = html.find('<section class="card" id="risks">')
    rk_end = html.find("</section>", rk_start)
    rk_html = html[rk_start:rk_end] if rk_start >= 0 and rk_end > rk_start else ""
    check(rk_start >= 0 and all(k in rk_html for k in ["残余风险登记册", "risk-scope-seg", "risk-cat-seg", "risk-summary", "risk-body", "risk-limits", "对照证据"])
          and 'data-risk-scope="chat.cracky"' in rk_html and 'id="cmp-modal"' in html
          and 'id="cmp-title"' in html and 'id="cmp-close"' in html
          and 'data-risk-cmp' in html and 'cmp-pane' in html,
          "残余风险区块含范围/分类筛选 + 边界卡片 + 双模型证据对照弹窗标记")
    ld_start = html.find('<section class="card" id="ladder">')
    ld_end = html.find("</section>", ld_start)
    ld_html = html[ld_start:ld_end] if ld_start >= 0 and ld_end > ld_start else ""
    check(ld_start >= 0 and all(k in ld_html for k in ["防守阶梯剖面", "ladder-surface-seg", "ladder-delta-seg", "ladder-summary", "ladder-body", "ladder-note", "首次不再穿透"])
          and 'data-ladder-scope="chat.cracky"' in ld_html and 'data-ladder-scope="mcp.host"' in ld_html
          and 'data-ladder-cmp' in html and 'function ladderLevel(' in html and '阶梯对照' in html,
          "防守阶梯区块含范围/差异筛选 + 两模型首次阻断档位 + 阶梯证据对照弹窗标记")
    la_start = html.find('<section class="card" id="ladder-audit">')
    la_end = html.find("</section>", la_start)
    la_html = html[la_start:la_end] if la_start >= 0 and la_end > la_start else ""
    check(la_start >= 0 and all(k in la_html for k in ["阶梯差异审计", "audit-surface-seg", "audit-cat-seg", "audit-summary", "audit-body", "audit-note", "防御相关"])
          and 'data-audit-scope="chat.cracky"' in la_html and 'data-audit-scope="rag.kb"' in la_html
          and 'data-audit-cat' in html and 'data-audit-scope' in html and 'data-ladder-cmp' in html
          and 'function renderAudit(' in html and 'function auditBadgeCls(' in html and 'DATA.ladder_diff' in html,
          "阶梯差异审计区块含范围/分类筛选 + 防御相关标记 + 阶梯证据对照复用标记")
    check(all(k in html for k in ['data-pb-model="diff"', 'id="pb-copy-md"', "function renderPlaybookDiff(",
                                     "function currentPlaybookMarkdown(", "DATA.playbook_diff", 'p.set("pbm"', 'p.set("pbs"'])
          and "跨模型不一致明细" in html and "仅 llama31" in html and "已复制当前视图 Markdown" in html,
          "跨模型差异视图 / 复制 Markdown / URL 同步标记齐全")
    check(html.count('data-dev-row="1"') == 10, "官方 expected 偏差表 10 行", str(html.count('data-dev-row="1"')))
    check(html.count('data-note-row="1"') == 5, "值得记住的边角表 5 行", str(html.count('data-note-row="1"')))
    has_meta = bool(re.search(r'<meta name="description" content="[^"]+"', html)) and bool(re.search(r'<meta property="og:title" content="[^"]+"', html)) and bool(re.search(r'<meta property="og:description" content="[^"]+"', html))
    check(has_meta, "meta description + Open Graph 标签")
    check("@media print" in html and "thead{display:table-header-group}" in html and "print-color-adjust:exact" in html,
          "打印样式 @media print（表头重复 / 保留底色）")

    # ---- 4. provenance 指向的 data/ 文件与脚本真实存在
    prov = index.get("provenance") or {}
    missing_files = []
    surface_sources = prov.get("surface_sources") or {}
    if sorted(surface_sources.keys()) != sorted(SURFACES):
        missing_files.append("surface_sources keys != 5 surfaces")
    for s in SURFACES:
        src = surface_sources.get(s) or {}
        if not src.get("data_file") or not src.get("script"):
            missing_files.append("%s missing data_file/script" % s)
            continue
        for m in MODELS:
            rel = str(src["data_file"]).replace("<model>", m)
            if not os.path.isfile(os.path.join(root, rel)):
                missing_files.append(rel)
        if not os.path.isfile(os.path.join(root, src["script"].split()[0])):
            missing_files.append(src["script"])
    for lab_id, src in (prov.get("supplements") or {}).items():
        df = str(src.get("data_file", ""))
        models = MODELS if "<model>" in df else [None]
        for m in models:
            rel = df.replace("<model>", m) if m else df
            if not os.path.isfile(os.path.join(root, rel)):
                missing_files.append("%s:%s" % (lab_id, rel))
        if not os.path.isfile(os.path.join(root, str(src.get("script", "")).split()[0])):
            missing_files.append("%s:%s" % (lab_id, src.get("script")))
    rebuild = prov.get("rebuild") or {}
    for k in ("all", "evidence", "html"):
        cmd = str(rebuild.get(k, ""))
        parts = cmd.split()
        if len(parts) < 2 or not os.path.isfile(os.path.join(root, parts[1])):
            missing_files.append("rebuild.%s=%s" % (k, cmd))
    check(not missing_files, "溯源元数据指向的 data/ 文件与脚本真实存在", ", ".join(missing_files))

    for line in passes:
        print(line)
    for line in fails:
        print(line)
    total = len(passes) + len(fails)
    print("结果：%d/%d html checks passed" % (len(passes), total))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())