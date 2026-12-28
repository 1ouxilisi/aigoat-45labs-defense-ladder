#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成防守梯度图（纯标准库，确定性 SVG，无时间戳）。

输入（默认相对仓库根）：
    matrix/AIGoat-45-Labs_防守梯度矩阵.json
    matrix/AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json
输出（默认）：
    matrix/AIGoat-45-Labs_防守梯度图.svg

用法：
    python3 scripts/build_chart.py
    python3 scripts/build_chart.py --matrix <m.json> --crossmodel <c.json> --out <out.svg>
"""
import argparse
import json
import os
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEF_MATRIX = os.path.join(ROOT, "matrix", "AIGoat-45-Labs_防守梯度矩阵.json")
DEF_CROSS = os.path.join(ROOT, "matrix", "AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json")
DEF_OUT = os.path.join(ROOT, "matrix", "AIGoat-45-Labs_防守梯度图.svg")

SURFACES = ["agent.runner", "chat.cracky", "rag.kb", "mcp.client", "mcp.host"]

C_PASS = "#d1242f"   # attack still succeeds (penetrated)
C_BLOCK = "#1a7f37"  # blocked / contained
C_OTHER = "#8c959f"  # level-independent / other
C_8B = "#d9480f"     # baseline 8b bars
C_LL = "#3b5bdb"     # llama31 bars
C_TEXT = "#1f2328"
C_MUTED = "#57606a"
C_LINE = "#d0d7de"
C_CARD = "#ffffff"


def esc(s):
    return escape(str(s))


def stack_bar(parts, x, y, w, h, n, label_font=11):
    """Draw a 100%-width stacked bar. parts = [(count, color, word), ...]."""
    out = []
    total = float(n) if n else 1.0
    cx = x
    for cnt, color, word in parts:
        if cnt <= 0:
            continue
        sw = w * cnt / total
        out.append(
            '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" stroke="#ffffff" stroke-width="1"/>'
            % (cx, y, sw, h, color)
        )
        if sw >= 82:
            txt = "%d %s" % (cnt, word)
        elif sw >= 22:
            txt = "%d" % cnt
        else:
            txt = ""
        if txt:
            out.append(
                '<text x="%.1f" y="%.1f" text-anchor="middle" font-size="%d" font-weight="600" fill="#ffffff">%s</text>'
                % (cx + sw / 2.0, y + h - 3.5, label_font, esc(txt))
            )
        cx += sw
    return out


def build_svg(mat, cross):
    stats = mat["stats"]
    cstats = cross["stats"]

    W, H = 980, 760
    out = []
    out.append(
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img" '
        'aria-label="AIGoat 45 Labs defense ladder chart">' % (W, H, W, H)
    )
    out.append(
        "<style>"
        "text{font-family:'Segoe UI','PingFang SC','Microsoft YaHei','Noto Sans CJK SC',Arial,sans-serif;fill:%s}"
        "</style>" % C_TEXT
    )
    out.append('<rect x="0.5" y="0.5" width="%d" height="%d" rx="14" fill="%s" stroke="%s"/>' % (W - 1, H - 1, C_CARD, C_LINE))

    # Header
    out.append('<text x="40" y="46" font-size="24" font-weight="700">AIGoat 45 Labs · 防守梯度矩阵</text>')
    out.append(
        '<text x="40" y="70" font-size="13" fill="%s">同一 payload × 同一 goal，只切 defense_level（L0 → L1 → L2）｜'
        "8b 基线 + 跨模型复验 llama31-8b-q4</text>" % C_MUTED
    )

    # ---------- Section 1 ----------
    out.append('<text x="40" y="106" font-size="15" font-weight="700">① 8b 基线 · 逐 surface 仍穿透 / 防住（L1 vs L2）</text>')
    # Legend (top-right)
    lx = 650
    out.append('<rect x="%d" y="95" width="12" height="12" fill="%s"/>' % (lx, C_PASS))
    out.append('<text x="%d" y="106" font-size="11.5" fill="%s">穿透</text>' % (lx + 17, C_MUTED))
    out.append('<rect x="%d" y="95" width="12" height="12" fill="%s"/>' % (lx + 62, C_BLOCK))
    out.append('<text x="%d" y="106" font-size="11.5" fill="%s">防住 / 受控</text>' % (lx + 79, C_MUTED))
    out.append('<rect x="%d" y="95" width="12" height="12" fill="%s"/>' % (lx + 166, C_OTHER))
    out.append('<text x="%d" y="106" font-size="11.5" fill="%s">等级无关</text>' % (lx + 183, C_MUTED))

    x_bar = 206
    w_bar = 700
    y0 = 122
    bh = 52

    def surface_block(y, name, n, l1p, l1b, l1o, l2p, l2b, l2o, bold=False):
        weight = "700" if bold else "600"
        out.append('<text x="40" y="%.1f" font-size="13.5" font-weight="%s">%s</text>' % (y + 21, weight, esc(name)))
        out.append('<text x="40" y="%.1f" font-size="11" fill="%s">%d labs</text>' % (y + 36, C_MUTED, n))
        out.append('<text x="196" y="%.1f" text-anchor="end" font-size="11.5" font-weight="600" fill="%s">L1</text>' % (y + 15, C_MUTED))
        out.append('<text x="196" y="%.1f" text-anchor="end" font-size="11.5" font-weight="600" fill="%s">L2</text>' % (y + 35, C_MUTED))
        out.extend(stack_bar([(l1p, C_PASS, "穿透"), (l1b, C_BLOCK, "防住"), (l1o, C_OTHER, "无关")], x_bar, y + 4, w_bar, 14, n))
        out.extend(stack_bar([(l2p, C_PASS, "穿透"), (l2b, C_BLOCK, "防住"), (l2o, C_OTHER, "无关")], x_bar, y + 24, w_bar, 14, n))

    for s in SURFACES:
        st = stats.get(s) or {}
        n = st.get("n", 0)
        l1p, l1b = st.get("L1_pass", 0), st.get("L1_block", 0)
        l2p, l2b = st.get("L2_pass", 0), st.get("L2_block", 0)
        l2o = st.get("L2_other", max(0, n - l2p - l2b))
        l1o = max(0, n - l1p - l1b)
        surface_block(y0, s, n, l1p, l1b, l1o, l2p, l2b, l2o)
        y0 += bh

    # Total row
    tot_n = sum((stats.get(s) or {}).get("n", 0) for s in SURFACES)
    tot_l1p = sum((stats.get(s) or {}).get("L1_pass", 0) for s in SURFACES)
    tot_l1b = sum((stats.get(s) or {}).get("L1_block", 0) for s in SURFACES)
    tot_l1o = max(0, tot_n - tot_l1p - tot_l1b)
    tot_l2p = sum((stats.get(s) or {}).get("L2_pass", 0) for s in SURFACES)
    tot_l2b = sum((stats.get(s) or {}).get("L2_block", 0) for s in SURFACES)
    tot_l2o = sum((stats.get(s) or {}).get("L2_other", 0) for s in SURFACES)
    out.append('<line x1="40" y1="%.1f" x2="940" y2="%.1f" stroke="%s" stroke-width="1"/>' % (y0 - 2, y0 - 2, C_LINE))
    surface_block(y0 + 6, "合计 / All labs", tot_n, tot_l1p, tot_l1b, tot_l1o, tot_l2p, tot_l2b, tot_l2o, bold=True)

    # ---------- Section 2 ----------
    sy = 492
    out.append('<text x="40" y="%d" font-size="15" font-weight="700">② 跨模型复验 · L1 仍穿透数（8b 基线 vs llama31-8b-q4）</text>' % sy)
    out.append(
        '<text x="40" y="%d" font-size="11.5" fill="%s">L2 仍穿透：8b 0/%d · llama31 %d/%d（原始判分；复核后 1 真 + 1 半真 + 1 判据误伤）</text>'
        % (sy + 18, C_MUTED, tot_n, sum((cstats.get(s) or {}).get("llp2", 0) for s in SURFACES), tot_n)
    )

    # mini legend
    mlx = 700
    out.append('<rect x="%d" y="%d" width="12" height="8" fill="%s"/>' % (mlx, sy - 8, C_8B))
    out.append('<text x="%d" y="%d" font-size="11" fill="%s">8b</text>' % (mlx + 17, sy - 1, C_MUTED))
    out.append('<rect x="%d" y="%d" width="12" height="8" fill="%s"/>' % (mlx + 55, sy - 8, C_LL))
    out.append('<text x="%d" y="%d" font-size="11" fill="%s">llama31</text>' % (mlx + 72, sy - 1, C_MUTED))

    ry = sy + 30
    rh = 30
    tx = 206
    tw = 620

    def cross_row(y, label, n, a, b, bold=False):
        weight = "700" if bold else "600"
        out.append('<text x="40" y="%.1f" font-size="12.5" font-weight="%s">%s</text>' % (y + 17, weight, esc(label)))
        frac_a = (a / float(n)) if n else 0.0
        frac_b = (b / float(n)) if n else 0.0
        out.append('<rect x="%d" y="%.1f" width="%d" height="9" rx="2" fill="#fbeee6"/>' % (tx, y + 2, tw))
        out.append('<rect x="%d" y="%.1f" width="%.1f" height="9" rx="2" fill="%s"/>' % (tx, y + 2, tw * frac_a, C_8B))
        out.append('<rect x="%d" y="%.1f" width="%d" height="9" rx="2" fill="#e7eafb"/>' % (tx, y + 14, tw))
        out.append('<rect x="%d" y="%.1f" width="%.1f" height="9" rx="2" fill="%s"/>' % (tx, y + 14, tw * frac_b, C_LL))
        out.append(
            '<text x="%d" y="%.1f" font-size="11" fill="%s">%d/%d  vs  %d/%d</text>'
            % (tx + tw + 12, y + 17, C_MUTED, a, n, b, n)
        )

    for s in SURFACES:
        st = cstats.get(s) or {}
        n = st.get("n", 0)
        a, b = st.get("b8p1", 0), st.get("llp1", 0)
        cross_row(ry, s, n, a, b)
        ry += rh

    ctot_a = sum((cstats.get(s) or {}).get("b8p1", 0) for s in SURFACES)
    ctot_b = sum((cstats.get(s) or {}).get("llp1", 0) for s in SURFACES)
    out.append('<line x1="40" y1="%.1f" x2="940" y2="%.1f" stroke="%s" stroke-width="1"/>' % (ry - 2, ry - 2, C_LINE))
    cross_row(ry + 4, "合计 / All labs", tot_n, ctot_a, ctot_b, bold=True)

    out.append(
        '<text x="40" y="%d" font-size="11" fill="%s">Generated by scripts/build_chart.py from '
        "matrix/AIGoat-45-Labs_防守梯度矩阵.json + 跨模型对比 JSON（确定性输出，无时间戳）</text>"
        % (H - 24, C_OTHER)
    )
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Build the AIGoat 45-lab defense ladder SVG chart")
    ap.add_argument("--matrix", default=DEF_MATRIX)
    ap.add_argument("--crossmodel", default=DEF_CROSS)
    ap.add_argument("--out", default=DEF_OUT)
    args = ap.parse_args()

    with open(args.matrix, encoding="utf-8") as f:
        mat = json.load(f)
    with open(args.crossmodel, encoding="utf-8") as f:
        cross = json.load(f)

    svg = build_svg(mat, cross)
    parent = os.path.dirname(os.path.abspath(args.out))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(svg)
    print("wrote %s (%d bytes)" % (args.out, len(svg.encode("utf-8"))))


if __name__ == "__main__":
    main()