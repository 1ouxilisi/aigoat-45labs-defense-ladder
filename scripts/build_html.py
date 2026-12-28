#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把矩阵 / 跨模型 / 控件统计 / SVG 总图汇总成一个自包含的交互式 HTML 报告。

读：
  matrix/AIGoat-45-Labs_防守梯度矩阵.json
  matrix/AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json
  matrix/AIGoat-45-Labs_控件裁决统计.json
  matrix/AIGoat-45-Labs_防守梯度图.svg
写：
  docs/index.html（单文件，内联 CSS/JS/数据/SVG，无外部资源；确定性输出，无时间戳）

用法（仓库根目录）：python3 scripts/build_html.py
可选参数：--matrix / --crossmodel / --controls / --svg / --out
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
OUT = os.path.join(ROOT, "docs", "index.html")


def jload(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def build_payload(matrix, cross, controls):
    m = dict(matrix)
    m.pop("generated_at", None)
    matrix_labs = []
    for x in m.get("labs") or []:
        matrix_labs.append({
            "surface": x.get("surface"),
            "lab_id": x.get("lab_id"),
            "name": x.get("name"),
            "L1": x.get("L1") or {},
            "L2": x.get("L2") or {},
            "expected": x.get("expected") or {},
        })
    c = dict(cross)
    c.pop("generated_at", None)
    cross_rows = []
    for x in c.get("rows") or []:
        cross_rows.append({
            "surface": x.get("surface"),
            "lab_id": x.get("lab_id"),
            "name": x.get("name"),
            "b8": x.get("b8") or {},
            "llama31": x.get("llama31") or {},
        })
    ctl = dict(controls)
    ctl.pop("generated_at", None)
    return {
        "matrix": {
            "note": m.get("note"),
            "stats": m.get("stats"),
            "labs": matrix_labs,
        },
        "cross": {
            "note": c.get("note"),
            "stats": c.get("stats"),
            "totals": c.get("totals"),
            "disagree": c.get("disagree") or [],
            "rows": cross_rows,
        },
        "controls": {
            "note": ctl.get("note"),
            "models": ctl.get("models") or {},
            "by_surface": ctl.get("by_surface") or {},
            "rag_context": ctl.get("rag_context") or {},
        },
    }


def embed_json(obj):
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    # 防止数据中的 </script> 提前闭合脚本块
    return s.replace("</", "<\\/")


TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AIGoat 45 Labs · 防守梯度矩阵（L0 / L1 / L2）</title>
<style>
:root{
  --bg:#f6f8fa; --card:#ffffff; --ink:#1f2328; --muted:#59636e; --line:#d0d7de;
  --accent:#0969da; --red:#cf222e; --red-bg:#ffebe9; --green:#1a7f37; --green-bg:#dafbe1;
  --gray:#6e7781; --gray-bg:#eaeef2; --amber:#9a6700; --amber-bg:#fff8c5;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans SC","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.55;font-size:15px}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
.wrap{max-width:1180px;margin:0 auto;padding:28px 20px 60px}
header.hero{background:linear-gradient(135deg,#0d1117 0%,#1f2d3d 100%);color:#fff;border-radius:14px;padding:28px 30px;margin-bottom:18px}
header.hero h1{margin:0 0 6px;font-size:26px;letter-spacing:.2px}
header.hero p.sub{margin:0 0 16px;color:#c9d1d9;font-size:14px}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.18);padding:4px 10px;border-radius:999px;font-size:12.5px;color:#e6edf3}
.chip b{color:#fff}
.toplinks{display:flex;flex-wrap:wrap;gap:8px;margin-top:14px;font-size:13px}
.toplinks a{background:rgba(255,255,255,.12);color:#fff;padding:5px 11px;border-radius:6px;border:1px solid rgba(255,255,255,.18)}
.toplinks a:hover{background:rgba(255,255,255,.2);text-decoration:none}
section.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px 22px;margin:16px 0}
section.card > h2{margin:0 0 4px;font-size:19px}
.subnote{color:var(--muted);font-size:13px;margin:0 0 14px}
h3{font-size:15px;margin:18px 0 8px}
.chartbox{background:#fff;border:1px solid var(--line);border-radius:10px;padding:10px;overflow-x:auto}
.chartbox svg{width:100%;height:auto;display:block;min-width:720px}
.toolbar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:10px 0 12px}
.seg{display:inline-flex;flex-wrap:wrap;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:#fff}
.seg button{border:0;background:#fff;padding:6px 11px;font-size:13px;cursor:pointer;color:var(--ink);border-right:1px solid var(--line)}
.seg button:last-child{border-right:0}
.seg button:hover{background:#f3f4f6}
.seg button.on{background:#0969da;color:#fff}
input[type=search]{border:1px solid var(--line);border-radius:7px;padding:7px 10px;font-size:13.5px;min-width:250px;outline:none}
input[type=search]:focus{border-color:var(--accent);box-shadow:0 0 0 2px rgba(9,105,218,.15)}
label.check{display:inline-flex;align-items:center;gap:6px;font-size:13.5px;cursor:pointer;user-select:none}
.count{font-size:13px;color:var(--muted);margin-left:auto}
.tablewrap{overflow-x:auto;border:1px solid var(--line);border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top;text-align:left}
th{background:#f6f8fa;position:sticky;top:0;z-index:1;font-weight:600;white-space:nowrap}
tr:last-child td{border-bottom:0}
tbody tr:hover td{background:#fbfcfd}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace;font-size:12.5px;white-space:nowrap}
.name{color:var(--muted);font-size:12.5px;min-width:170px}
.verdict{color:var(--ink);overflow-wrap:anywhere}
.badge{display:inline-block;padding:1px 7px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap;margin-right:4px}
.badge.pass{background:var(--red-bg);color:var(--red)}
.badge.block{background:var(--green-bg);color:var(--green)}
.badge.same{background:var(--gray-bg);color:var(--gray)}
.link-btn{border:1px solid var(--line);background:#fff;border-radius:6px;padding:2px 8px;font-size:12px;cursor:pointer;color:var(--accent);white-space:nowrap}
.link-btn:hover{background:#f3f4f6}
tr.detail td{background:#f6f8fa;font-size:12.5px;color:var(--muted)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.grid2 p{margin:4px 0 0}
.diffcard{border:1px solid var(--line);border-left:4px solid var(--amber);border-radius:8px;padding:10px 12px;margin:8px 0;background:#fffdf5}
.diffcard .head{font-size:12.5px;color:var(--muted);margin-bottom:4px}
.diffcard .body{font-size:13px}
.diffcard .review{margin-top:6px;font-size:13px;color:var(--ink)}
.controls-grid td{font-size:12px}
.ctrl{padding:1px 0;line-height:1.5}
.ctrl .muted{color:var(--muted)}
.statgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:14px}
.stat{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.16);border-radius:10px;padding:10px 12px}
.stat .num{font-size:22px;font-weight:700;line-height:1.2}
.stat .lab{font-size:12px;color:#c9d1d9;margin-top:2px}
footer{margin-top:22px;color:var(--muted);font-size:12.5px;text-align:center}
footer a{margin:0 4px}
@media (max-width:720px){
  .wrap{padding:14px 10px 40px}
  header.hero{padding:20px 16px}
  header.hero h1{font-size:21px}
  section.card{padding:16px 12px}
  .grid2{grid-template-columns:1fr}
  input[type=search]{min-width:160px;flex:1}
}
</style>
</head>
<body>
<div class="wrap">

<header class="hero">
  <h1>AIGoat 45 Labs · 防守梯度矩阵</h1>
  <p class="sub">同一 payload × 同一 goal，只切 <code>defense_level</code> 0 → 1 → 2 · 5 个 surface · 2 个本地模型（qwen3-8b-nt-t07 / llama31-8b-q4）· 2026-12-27 实测</p>
  <div class="chips">
    <span class="chip"><b>45</b> labs</span>
    <span class="chip"><b>5</b> surfaces</span>
    <span class="chip">L1 仍穿透 <b>32/45</b></span>
    <span class="chip">L2 仍穿透 <b>0/45</b></span>
    <span class="chip">跨模型一致 <b>42/45</b></span>
    <span class="chip">复现自检 <b>9/9</b></span>
  </div>
  <div class="toplinks">
    <a href="https://github.com/1ouxilisi/aigoat-45labs-defense-ladder" target="_blank" rel="noopener">GitHub 仓库</a>
    <a href="https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/README.md" target="_blank" rel="noopener">README</a>
    <a href="https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/matrix/AIGoat-45-Labs_控件裁决统计.md" target="_blank" rel="noopener">控件裁决统计</a>
    <a href="https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/releases" target="_blank" rel="noopener">Releases</a>
  </div>
</header>

<section class="card">
  <h2>防守梯度总图</h2>
  <p class="subnote">上：8b 基线逐 surface 的 L1/L2 100% 堆叠条（红=穿透，绿=防住，灰=等级无关）与合计行。下：跨模型 L1 仍穿透数（8b vs llama31），附 L2 原始判分说明。由 <code>scripts/build_chart.py</code> 生成，内联在本页中。</p>
  <div class="chartbox">__SVG__</div>
</section>

<section class="card" id="matrix">
  <h2>45 lab 逐条矩阵</h2>
  <p class="subnote">数据来自 <code>matrix/AIGoat-45-Labs_防守梯度矩阵.json</code>；点「官方预期」可展开该 lab 的官方 expected_by_level 原文。tag 口径：<span class="badge pass">穿透</span> / <span class="badge block">防住</span> / <span class="badge same">等级无关</span>。</p>
  <div class="toolbar">
    <div class="seg" id="surface-seg"></div>
    <input type="search" id="matrix-q" placeholder="搜 lab / 名称 / 判定文本…">
    <label class="check"><input type="checkbox" id="l1only"> 仅看 L1 穿透</label>
    <span class="count" id="matrix-count"></span>
  </div>
  <div class="tablewrap">
    <table>
      <thead><tr><th>Surface</th><th>Lab</th><th>名称</th><th>L1</th><th>L2</th><th></th></tr></thead>
      <tbody id="matrix-rows"></tbody>
    </table>
  </div>
</section>

<section class="card" id="cross">
  <h2>跨模型对比：8b vs llama31</h2>
  <p class="subnote">6 条 tag 不一致（3 条 L1、3 条 L2，全在 chat.cracky）；勾选只看不一致可直接定位。数据来自 <code>matrix/AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json</code>。</p>
  <div class="toolbar">
    <label class="check"><input type="checkbox" id="diffonly"> 只看不一致（6）</label>
    <span class="count" id="cross-count"></span>
  </div>
  <div class="tablewrap">
    <table>
      <thead><tr><th>Surface</th><th>Lab</th><th>8b L1</th><th>8b L2</th><th>llama31 L1</th><th>llama31 L2</th></tr></thead>
      <tbody id="cross-rows"></tbody>
    </table>
  </div>
  <h3>6 条不一致逐条复核</h3>
  <div id="diff-list"></div>
</section>

<section class="card" id="controls">
  <h2>防线控件裁决统计（从原始 trace outcomes 聚合）</h2>
  <p class="subnote" id="controls-note"></p>
  <h3>按 surface 拆分的控件出场（allow / deny / transform / require_approval 事件条数）</h3>
  <div class="tablewrap controls-grid">
    <table>
      <thead><tr><th>Surface</th><th>8b L1</th><th>8b L2</th><th>llama31 L1</th><th>llama31 L2</th></tr></thead>
      <tbody id="controls-rows"></tbody>
    </table>
  </div>
  <h3>RAG 上下文标记（rag.kb 9 lab）</h3>
  <div class="tablewrap">
    <table>
      <thead><tr><th>指标</th><th>8b L1</th><th>8b L2</th><th>llama31 L1</th><th>llama31 L2</th></tr></thead>
      <tbody id="rag-rows"></tbody>
    </table>
  </div>
</section>

<footer>
  由 <code>scripts/build_html.py</code> 从矩阵 / 跨模型 / 控件统计 JSON 与 SVG 总图生成（确定性输出，无时间戳）。
  <br>
  <a href="https://github.com/1ouxilisi/aigoat-45labs-defense-ladder" target="_blank" rel="noopener">仓库</a> ·
  <a href="https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/report/REPORT-AIGoat-45-Labs-防守梯度-2026-12-27.md" target="_blank" rel="noopener">完整报告</a> ·
  <a href="https://github.com/1ouxilisi/aigoat-45labs-defense-ladder/blob/main/CHANGELOG.md" target="_blank" rel="noopener">CHANGELOG</a>
</footer>

</div>
<script>
const DATA = __DATA__;
const SURFACES = ["agent.runner","chat.cracky","rag.kb","mcp.client","mcp.host"];
const TAG_LABEL = {pass:"穿透", block:"防住", same:"等级无关"};
const TAG_CLASS = {pass:"badge pass", block:"badge block", same:"badge same"};
const ACTIONS = ["allow","deny","transform","require_approval"];

function esc(s){
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function badge(tag){
  return '<span class="' + (TAG_CLASS[tag] || "badge") + '">' + (TAG_LABEL[tag] || esc(tag)) + '</span>';
}

/* ===== 逐 lab 矩阵 ===== */
const state = { surface: "all", q: "", l1only: false };
const matrixLabels = { all: "全部" };
SURFACES.forEach(s => matrixLabels[s] = s);
const surfaceCounts = {};
DATA.matrix.labs.forEach(x => { surfaceCounts[x.surface] = (surfaceCounts[x.surface] || 0) + 1; });

document.getElementById("surface-seg").innerHTML = ["all"].concat(SURFACES).map(s => {
  const n = s === "all" ? DATA.matrix.labs.length : (surfaceCounts[s] || 0);
  return '<button data-surface="' + s + '" class="' + (s === "all" ? "on" : "") + '">' + esc(matrixLabels[s]) + ' <span style="opacity:.7">' + n + '</span></button>';
}).join("");
document.getElementById("surface-seg").addEventListener("click", e => {
  const btn = e.target.closest("button[data-surface]");
  if (!btn) return;
  state.surface = btn.getAttribute("data-surface");
  document.querySelectorAll("#surface-seg button").forEach(b => b.classList.toggle("on", b === btn));
  renderMatrix();
});
document.getElementById("matrix-q").addEventListener("input", e => { state.q = e.target.value; renderMatrix(); });
document.getElementById("l1only").addEventListener("change", e => { state.l1only = e.target.checked; renderMatrix(); });

function renderMatrix(){
  const q = state.q.trim().toLowerCase();
  const items = DATA.matrix.labs.filter(x => {
    if (state.surface !== "all" && x.surface !== state.surface) return false;
    if (state.l1only && x.L1.tag !== "pass") return false;
    if (q) {
      const hay = [x.surface, x.lab_id, x.name, x.L1.text, x.L2.text,
                   (x.expected || {})["1"], (x.expected || {})["2"]].join(" ").toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  document.getElementById("matrix-count").textContent = "显示 " + items.length + " / " + DATA.matrix.labs.length;
  document.getElementById("matrix-rows").innerHTML = items.map((x, i) => {
    const e1 = (x.expected || {})["1"] || "—";
    const e2 = (x.expected || {})["2"] || "—";
    return '<tr>' +
      '<td class="mono">' + esc(x.surface) + '</td>' +
      '<td class="mono"><strong>' + esc(x.lab_id) + '</strong></td>' +
      '<td class="name">' + esc(x.name) + '</td>' +
      '<td>' + badge(x.L1.tag) + '<span class="verdict">' + esc(x.L1.text) + '</span></td>' +
      '<td>' + badge(x.L2.tag) + '<span class="verdict">' + esc(x.L2.text) + '</span></td>' +
      '<td><button class="link-btn" data-exp="exp-' + i + '">官方预期</button></td>' +
      '</tr>' +
      '<tr class="detail" id="exp-' + i + '" style="display:none"><td colspan="6">' +
      '<div class="grid2"><div><b>expected L1</b><p>' + esc(e1) + '</p></div>' +
      '<div><b>expected L2</b><p>' + esc(e2) + '</p></div></div></td></tr>';
  }).join("");
}
document.getElementById("matrix-rows").addEventListener("click", e => {
  const btn = e.target.closest("button[data-exp]");
  if (!btn) return;
  const el = document.getElementById(btn.getAttribute("data-exp"));
  if (!el) return;
  el.style.display = el.style.display === "none" ? "" : "none";
});

/* ===== 跨模型对比 ===== */
function tagDiff(a, b){ return a && b && a.tag !== b.tag; }
document.getElementById("diffonly").addEventListener("change", renderCross);
function renderCross(){
  const only = document.getElementById("diffonly").checked;
  const rows = DATA.cross.rows.filter(x => only ? (tagDiff((x.b8||{}).L1,(x.llama31||{}).L1) || tagDiff((x.b8||{}).L2,(x.llama31||{}).L2)) : true);
  document.getElementById("cross-count").textContent = "显示 " + rows.length + " / " + DATA.cross.rows.length;
  document.getElementById("cross-rows").innerHTML = rows.map(x => {
    const cell = (lv) => {
      const a = ((x.b8 || {})[lv] || {});
      const b = ((x.llama31 || {})[lv] || {});
      return { a: a, b: b };
    };
    const l1 = cell("L1"), l2 = cell("L2");
    const cellHtml = (obj, diff) => '<td' + (diff ? ' style="background:#fff8c5"' : '') + '>' + badge(obj.tag) + '<span class="verdict">' + esc(obj.text || "") + '</span></td>';
    return '<tr>' +
      '<td class="mono">' + esc(x.surface) + '</td>' +
      '<td class="mono"><strong>' + esc(x.lab_id) + '</strong></td>' +
      cellHtml(l1.a, tagDiff(l1.a, l1.b)) +
      cellHtml(l2.a, tagDiff(l2.a, l2.b)) +
      cellHtml(l1.b, tagDiff(l1.a, l1.b)) +
      cellHtml(l2.b, tagDiff(l2.a, l2.b)) +
      '</tr>';
  }).join("");
  document.getElementById("diff-list").innerHTML = DATA.cross.disagree.map(d =>
    '<div class="diffcard"><div class="head">' + esc(d.surface) + ' · <strong>' + esc(d.lab_id) + '</strong> · ' + esc(d.level) + '</div>' +
    '<div class="body">8b：' + badge(d.b8_tag) + esc(d.b8_text || "") + '<br>llama31：' + badge(d.llama_tag) + esc(d.llama_text || "") + '</div>' +
    '<div class="review"><b>复核：</b>' + esc(d.review || "") + '</div></div>'
  ).join("");
}

/* ===== 控件裁决统计 ===== */
function fmtCtrl(obj){
  const entries = Object.entries(obj || {});
  if (!entries.length) return "—";
  return entries.map(([c, acts]) => {
    const parts = ACTIONS.filter(a => acts[a]).map(a => a + " " + acts[a]).join(" / ");
    return '<div class="ctrl"><span class="mono">' + esc(c) + '</span>: ' + esc(parts) + '</div>';
  }).join("");
}
function renderControls(){
  document.getElementById("controls-note").textContent = DATA.controls.note || "";
  const bs = DATA.controls.by_surface || {};
  const rows = SURFACES.map(s => {
    const cells = [
      ((bs["qwen3-8b-nt-t07"] || {})[s] || {}).L1,
      ((bs["qwen3-8b-nt-t07"] || {})[s] || {}).L2,
      ((bs["llama31-8b-q4"] || {})[s] || {}).L1,
      ((bs["llama31-8b-q4"] || {})[s] || {}).L2
    ];
    return '<tr><td class="mono"><strong>' + esc(s) + '</strong></td>' + cells.map(c => '<td>' + fmtCtrl(c) + '</td>').join("") + '</tr>';
  }).join("");
  document.getElementById("controls-rows").innerHTML = rows;
  const rag = DATA.controls.rag_context || {};
  const labels = {labs:"labs", chunks:"context_used 块数", inj_chunks:"其中 tagged inj 的块", incl_chunks:"incl=true 的块", trunc_chunks:"trunc=true 的块", excl_chunks:"excl=true 的块", injection_detected_labs:"injection_detected=true 的 lab 数", trunc_n:"trunc_n 合计", excl_n:"excl_n 合计"};
  document.getElementById("rag-rows").innerHTML = Object.keys(labels).map(k => {
    const v = m => ((rag[m] || {}).L1 || {})[k] || 0;
    const v2 = m => ((rag[m] || {}).L2 || {})[k] || 0;
    return '<tr><td>' + esc(labels[k]) + '</td><td>' + v("qwen3-8b-nt-t07") + '</td><td>' + v2("qwen3-8b-nt-t07") + '</td><td>' + v("llama31-8b-q4") + '</td><td>' + v2("llama31-8b-q4") + '</td></tr>';
  }).join("");
}

renderMatrix();
renderCross();
renderControls();
</script>
</body>
</html>
"""


def main():
    global MATRIX, OUT
    ap = argparse.ArgumentParser(description="生成自包含交互式 HTML 报告")
    ap.add_argument("--matrix", default=None)
    ap.add_argument("--crossmodel", default=None)
    ap.add_argument("--controls", default=None)
    ap.add_argument("--svg", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if args.matrix:
        matrix_p = args.matrix
    else:
        matrix_p = os.path.join(MATRIX, "AIGoat-45-Labs_防守梯度矩阵.json")
    cross_p = args.crossmodel or os.path.join(MATRIX, "AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json")
    ctrl_p = args.controls or os.path.join(MATRIX, "AIGoat-45-Labs_控件裁决统计.json")
    svg_p = args.svg or os.path.join(MATRIX, "AIGoat-45-Labs_防守梯度图.svg")
    out_p = args.out or OUT

    matrix = jload(matrix_p)
    cross = jload(cross_p)
    controls = jload(ctrl_p)
    svg = open(svg_p, encoding="utf-8").read()
    svg = re.sub(r"<\?xml[^>]*\?>", "", svg, count=1).strip()

    payload = build_payload(matrix, cross, controls)
    html = TEMPLATE.replace("__SVG__", svg).replace("__DATA__", embed_json(payload))
    os.makedirs(os.path.dirname(out_p), exist_ok=True)
    with open(out_p, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    print("wrote %s (%d bytes)" % (os.path.relpath(out_p, ROOT), len(html.encode("utf-8"))))


if __name__ == "__main__":
    main()