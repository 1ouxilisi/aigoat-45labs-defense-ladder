#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AIGoat 45-lab 防守梯度数据集查询工具（纯标准库，Windows / Linux 通用）。

在仓库根目录运行（也可把 --root 放在子命令前指向别的 checkout）：

    python3 scripts/lab_query.py summary
    python3 scripts/lab_query.py summary --json
    python3 scripts/lab_query.py list --surface rag.kb --level L2 --status block
    python3 scripts/lab_query.py list --level L1 --status pass --format csv --out l1_pass.csv
    python3 scripts/lab_query.py list --model llama31 --level L2 --status pass
    python3 scripts/lab_query.py list --diff
    python3 scripts/lab_query.py list --q shadow --format json
    python3 scripts/lab_query.py show mcp09-1
    python3 scripts/lab_query.py show mcp09-1 --json
    python3 scripts/lab_query.py evidence mcp09-1 --model 8b --level L2
    python3 scripts/lab_query.py controls
    python3 scripts/lab_query.py controls --model llama31 --surface agent.runner --level L2 --format text
    python3 scripts/lab_query.py controls --surface rag.kb
    python3 scripts/lab_query.py surface rag.kb
    python3 scripts/lab_query.py surface chat.cracky --json
    python3 scripts/lab_query.py playbook
    python3 scripts/lab_query.py playbook --surface agent.runner --model 8b --format md
    python3 scripts/lab_query.py playbook --model llama31 --format json
    python3 scripts/lab_query.py ladder
    python3 scripts/lab_query.py ladder-diff --surface chat.cracky --format text

命令：
  summary    总览：45 lab × 5 surface、两个模型 L1/L2 的 pass/block/same、跨模型不一致数、L0 覆盖
  list       筛选逐行结果；--model 8b|llama31，--level L1|L2|all（默认 L1；--diff 默认 all），
             --status pass|block|same，--surface，--q 关键词，--diff 只看跨模型不一致（6 条），
             --format table|md|csv|json，--out 写文件
  show       单个 lab 的两模型 L0/L1/L2 对照 + 官方 expected L1/L2 + 跨模型不一致 review + 补测清单
  evidence   导出证据索引里某 lab × 模型 × 档位的原始证据 JSON（附 tag/text，若该档有补测则带 supplement）
  controls   控件裁决统计（allow / deny / transform / require_approval）：--model all|8b|llama31（默认 all），
             --surface，--level L1|L2|all（默认 all），--format json|text（默认 json）；
             按模型 × 档位 × 控件计数 + by_surface 分 surface 拆分 + rag_context 上下文标记
  surface    单个 surface 汇总：lab 列表、两模型 L1/L2 计数、跨模型不一致、控件裁决 by_surface、
             rag.kb 上下文与逐 lab L1/L2 摘要（--json 机读）
  playbook   防守选型建议：从矩阵 / 跨模型 / 控件统计生成可执行部署清单（--model 8b|llama31，--surface 可选，
             --format json|md|text 默认 json）；按 blocked lab 判定文案中出现的控件聚合，非单控件消融实验
  ladder     防守阶梯剖面：每 lab 首次不再穿透档位（L0/L1/L2/等级无关/残余）、首档控件级归因与跨模型阶梯差异
             （--surface，--diff，--format json|md|text）
  ladder-diff 阶梯差异审计：把阶梯差异分为真穿透/半真（防御相关）与判据误伤/模型差异/L0 未照做（非防御相关），
             支持 --surface、--defense-only 与 --format json|md|text

数据来源（只读，不修改任何文件）：
  matrix/AIGoat-45-Labs_防守梯度矩阵.json
  matrix/AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json
  matrix/AIGoat-45-Labs_证据索引.json
  matrix/AIGoat-45-Labs_控件裁决统计.json

输出确定性：不打印 generated_at 等时间戳；JSON 保持矩阵原顺序。
"""
import argparse
import csv
import io
import json
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATRIX_FILE = "AIGoat-45-Labs_防守梯度矩阵.json"
CROSS_FILE = "AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json"
EVIDENCE_FILE = "AIGoat-45-Labs_证据索引.json"
CONTROLS_FILE = "AIGoat-45-Labs_控件裁决统计.json"

MODEL_B8 = "qwen3-8b-nt-t07"
MODEL_LLAMA = "llama31-8b-q4"
MODEL_ALIASES = {
    "8b": MODEL_B8,
    "qwen": MODEL_B8,
    "qwen3": MODEL_B8,
    MODEL_B8: MODEL_B8,
    "llama31": MODEL_LLAMA,
    "llama": MODEL_LLAMA,
    "llama3.1": MODEL_LLAMA,
    MODEL_LLAMA: MODEL_LLAMA,
}
MODEL_CHOICES = ["8b", "qwen3-8b-nt-t07", "qwen", "llama31", "llama31-8b-q4", "llama"]
SURFACES = ["agent.runner", "chat.cracky", "rag.kb", "mcp.client", "mcp.host"]


def norm_model(value):
    key = str(value).strip().lower()
    if key not in MODEL_ALIASES:
        raise SystemExit("未知模型：%s（可用：8b / llama31）" % value)
    return MODEL_ALIASES[key]


def load_json(root, filename):
    path = os.path.join(root, "matrix", filename)
    if not os.path.isfile(path):
        raise SystemExit("找不到数据文件：%s（请从仓库根目录运行，或用 --root 指定仓库）" % path)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_all(root):
    return (
        load_json(root, MATRIX_FILE),
        load_json(root, CROSS_FILE),
        load_json(root, EVIDENCE_FILE),
    )


def find_cross_row(cross, surface, lab_id):
    for row in cross.get("rows", []):
        if row.get("surface") == surface and row.get("lab_id") == lab_id:
            return row
    return None


def cell_tag(cell):
    if isinstance(cell, dict):
        return cell.get("tag") or "none"
    return "none"


def cell_text(cell):
    if isinstance(cell, dict):
        return cell.get("text") or ""
    if isinstance(cell, str):
        return cell
    return ""


# ---------------------------------------------------------------- summary

def build_summary(matrix, cross, evidence):
    surfaces = {}
    labs_by_surface = {}
    for lab in matrix.get("labs", []):
        s = lab.get("surface", "?")
        labs_by_surface[s] = labs_by_surface.get(s, 0) + 1
    ordered = [s for s in SURFACES if s in labs_by_surface] + sorted(
        s for s in labs_by_surface if s not in SURFACES
    )
    for s in ordered:
        surfaces[s] = labs_by_surface[s]

    models = {}
    counts = {
        MODEL_B8: {"L1": {"pass": 0, "block": 0, "same": 0},
                   "L2": {"pass": 0, "block": 0, "same": 0}},
        MODEL_LLAMA: {"L1": {"pass": 0, "block": 0, "same": 0},
                      "L2": {"pass": 0, "block": 0, "same": 0}},
    }
    for lab in matrix.get("labs", []):
        for lv in ("L1", "L2"):
            tag = cell_tag(lab.get(lv))
            if tag not in counts[MODEL_B8][lv]:
                counts[MODEL_B8][lv][tag] = 0
            counts[MODEL_B8][lv][tag] += 1
    for row in cross.get("rows", []):
        cells = row.get("llama31") or {}
        for lv in ("L1", "L2"):
            tag = cell_tag(cells.get(lv))
            if tag not in counts[MODEL_LLAMA][lv]:
                counts[MODEL_LLAMA][lv][tag] = 0
            counts[MODEL_LLAMA][lv][tag] += 1
    models[MODEL_B8] = counts[MODEL_B8]
    models[MODEL_LLAMA] = counts[MODEL_LLAMA]

    disagree = cross.get("disagree", [])
    dis_by_level = {"L1": 0, "L2": 0}
    dis_by_surface = {}
    for d in disagree:
        lv = d.get("level", "?")
        dis_by_level[lv] = dis_by_level.get(lv, 0) + 1
        s = d.get("surface", "?")
        dis_by_surface[s] = dis_by_surface.get(s, 0) + 1

    l0_counts = evidence.get("l0_counts", {})
    return {
        "labs": len(matrix.get("labs", [])),
        "surfaces": surfaces,
        "models": models,
        "cross_disagree": {
            "total": len(disagree),
            "by_level": dis_by_level,
            "by_surface": dis_by_surface,
        },
        "evidence": {
            "labs": evidence.get("lab_count", len(evidence.get("labs", []))),
            "l0_counts": l0_counts,
            "l0_raw_summary_labs": sum(int(v) for v in l0_counts.values() if isinstance(v, (int, float))),
        },
    }


def summary_text(summary):
    lines = []
    lines.append("AIGoat 45 labs · 防守梯度数据集")
    surf = " / ".join("%s %d" % (k, v) for k, v in summary["surfaces"].items())
    lines.append("labs: %d  |  surfaces: %s" % (summary["labs"], surf))
    for model, label in ((MODEL_B8, "基线"), (MODEL_LLAMA, "跨模型")):
        m = summary["models"][model]
        parts = []
        for lv in ("L1", "L2"):
            c = m[lv]
            parts.append("%s pass %d / block %d / same %d" % (
                lv, c.get("pass", 0), c.get("block", 0), c.get("same", 0)))
        lines.append("%s（%s）: %s" % (model, label, "  ·  ".join(parts)))
    dis = summary["cross_disagree"]
    dis_surf = " / ".join("%s %d" % (k, v) for k, v in sorted(dis["by_surface"].items()))
    lines.append("跨模型不一致（disagree）: %d（L1 %d / L2 %d；%s）" % (
        dis["total"], dis["by_level"].get("L1", 0), dis["by_level"].get("L2", 0), dis_surf or "无"))
    ev = summary["evidence"]
    lines.append("证据索引: %d labs；L0 原始摘要 %d labs" % (ev["labs"], ev["l0_raw_summary_labs"]))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- list

LIST_COLUMNS = ["surface", "lab_id", "name", "model", "level", "tag", "text"]
DIFF_COLUMNS = ["surface", "lab_id", "level", "b8_tag", "b8_text", "llama_tag", "llama_text", "review"]


def build_list_rows(matrix, cross, args):
    model_key = norm_model(args.model)
    level_arg = args.level or "L1"
    levels = ["L1", "L2"] if level_arg == "all" else [level_arg]
    q = (args.q or "").strip().lower()
    rows = []
    if model_key == MODEL_B8:
        for lab in matrix.get("labs", []):
            if args.surface and lab.get("surface") != args.surface:
                continue
            for lv in levels:
                cell = lab.get(lv)
                tag = cell_tag(cell)
                text = cell_text(cell)
                if args.status and tag != args.status:
                    continue
                hay = " ".join([lab.get("surface", ""), lab.get("lab_id", ""),
                                lab.get("name", ""), tag, text]).lower()
                if q and q not in hay:
                    continue
                rows.append({
                    "surface": lab.get("surface", ""),
                    "lab_id": lab.get("lab_id", ""),
                    "name": lab.get("name", ""),
                    "model": model_key,
                    "level": lv,
                    "tag": tag,
                    "text": text,
                })
    else:
        for row in cross.get("rows", []):
            if args.surface and row.get("surface") != args.surface:
                continue
            cells = row.get("llama31") or {}
            for lv in levels:
                cell = cells.get(lv)
                tag = cell_tag(cell)
                text = cell_text(cell)
                if args.status and tag != args.status:
                    continue
                hay = " ".join([row.get("surface", ""), row.get("lab_id", ""),
                                row.get("name", ""), tag, text]).lower()
                if q and q not in hay:
                    continue
                rows.append({
                    "surface": row.get("surface", ""),
                    "lab_id": row.get("lab_id", ""),
                    "name": row.get("name", ""),
                    "model": model_key,
                    "level": lv,
                    "tag": tag,
                    "text": text,
                })
    return rows


def build_diff_rows(cross, args):
    if args.status:
        raise SystemExit("--diff 只支持 --surface / --level / --q，不支持 --status")
    q = (args.q or "").strip().lower()
    out = []
    for d in cross.get("disagree", []):
        if args.surface and d.get("surface") != args.surface:
            continue
        if args.level not in (None, "all") and d.get("level") != args.level:
            continue
        hay = " ".join(str(d.get(k, "")) for k in DIFF_COLUMNS).lower()
        if q and q not in hay:
            continue
        out.append({k: d.get(k, "") for k in DIFF_COLUMNS})
    return out


def to_csv_text(rows, columns):
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(columns)
    for r in rows:
        w.writerow([r.get(c, "") for c in columns])
    return buf.getvalue()


def _md_escape(value):
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def to_md_text(rows, columns):
    lines = ["| " + " | ".join(columns) + " |",
             "|" + "|".join(["---"] * len(columns)) + "|"]
    for r in rows:
        lines.append("| " + " | ".join(_md_escape(r.get(c, "")) for c in columns) + " |")
    return "\n".join(lines) + "\n"


def _cut(value, width=110):
    s = str(value).replace("\n", " ").replace("\t", " ")
    if len(s) <= width:
        return s
    return s[: width - 1] + "…"


def to_table_text(rows, columns, headers=None):
    headers = headers or [c.upper() for c in columns]
    cells = []
    for r in rows:
        row = []
        for c in columns:
            v = r.get(c, "")
            row.append(_cut(v) if c in ("text", "review", "name", "b8_text", "llama_text") else str(v))
        cells.append(row)
    widths = [len(h) for h in headers]
    for row in cells:
        for i, v in enumerate(row):
            widths[i] = max(widths[i], len(v))
    def fmt(vals):
        return "  ".join(str(v).ljust(widths[i]) for i, v in enumerate(vals[: len(widths)])).rstrip()
    lines = [fmt(headers), fmt(["-" * w for w in widths])]
    lines += [fmt(row) for row in cells]
    lines.append("(%d rows)" % len(rows))
    return "\n".join(lines) + "\n"


def render_rows(rows, columns, fmt, headers=None):
    if fmt == "json":
        return json.dumps(rows, ensure_ascii=False, indent=2) + "\n"
    if fmt == "csv":
        return to_csv_text(rows, columns)
    if fmt == "md":
        return to_md_text(rows, columns)
    return to_table_text(rows, columns, headers)


def write_text(text, out_path, rows_count):
    if out_path:
        parent = os.path.dirname(os.path.abspath(out_path))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(out_path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        print("wrote %s (%d rows)" % (out_path, rows_count))
    else:
        sys.stdout.write(text)


# ---------------------------------------------------------------- show

def build_show(matrix, cross, evidence, lab_id):
    lab = None
    for item in matrix.get("labs", []):
        if item.get("lab_id") == lab_id:
            lab = item
            break
    if lab is None:
        return None
    surface = lab.get("surface", "")
    cross_row = find_cross_row(cross, surface, lab_id)
    models = {
        MODEL_B8: {
            "L0": lab.get("L0"),
            "L1": lab.get("L1"),
            "L2": lab.get("L2"),
        },
        MODEL_LLAMA: (cross_row or {}).get("llama31") or {},
    }
    expected_raw = lab.get("expected") or {}
    expected = {
        "L1": expected_raw.get("1", ""),
        "L2": expected_raw.get("2", ""),
    }
    dis = [d for d in cross.get("disagree", [])
           if d.get("surface") == surface and d.get("lab_id") == lab_id]
    supps = {}
    supp_root = (evidence.get("supplements") or {}).get(lab_id) or {}
    for m in (MODEL_B8, MODEL_LLAMA):
        block = supp_root.get(m)
        if isinstance(block, dict) and block:
            supps[m] = sorted(block.keys())
    if not supps and isinstance(supp_root.get("levels"), dict) and supp_root["levels"]:
        supps["shared"] = sorted(supp_root["levels"].keys())
    return {
        "surface": surface,
        "lab_id": lab_id,
        "name": lab.get("name", ""),
        "models": models,
        "expected": expected,
        "cross_disagree": dis,
        "supplements": supps,
    }


def show_text(detail):
    lines = ["%s · %s · %s" % (detail["lab_id"], detail["surface"], detail["name"]), ""]
    b8 = detail["models"][MODEL_B8]
    ll = detail["models"][MODEL_LLAMA]
    l0 = b8.get("L0")
    lines.append("L0 8b（12-16 基线）: %s" % (l0 if l0 else "—"))
    for lv in ("L1", "L2"):
        c8 = b8.get(lv)
        cl = ll.get(lv)
        lines.append("%s 8b: %s — %s" % (lv, cell_tag(c8), cell_text(c8)))
        lines.append("%s llama31: %s — %s" % (lv, cell_tag(cl), cell_text(cl)))
    exp = detail["expected"]
    if exp.get("L1"):
        lines.append("expected L1: %s" % exp["L1"])
    if exp.get("L2"):
        lines.append("expected L2: %s" % exp["L2"])
    for d in detail["cross_disagree"]:
        lines.append("跨模型不一致 [%s]: 8b %s vs llama31 %s" % (
            d.get("level", "?"), d.get("b8_tag", "?"), d.get("llama_tag", "?")))
        lines.append("  review: %s" % d.get("review", ""))
    if detail["supplements"]:
        parts = []
        for m, levels in detail["supplements"].items():
            label = "共享探针" if m == "shared" else m
            parts.append("%s: %s" % (label, ", ".join(levels)))
        lines.append("补充证据: %s" % "；".join(parts))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- evidence

def build_evidence(matrix, cross, evidence, lab_id, model_key, level):
    lab = None
    for item in evidence.get("labs", []):
        if item.get("lab_id") == lab_id:
            lab = item
            break
    if lab is None:
        return None, "未找到 lab：%s（证据索引共 %d 个 lab）" % (lab_id, len(evidence.get("labs", [])))
    surface = lab.get("surface", "")
    mblock = lab.get(model_key)
    if not isinstance(mblock, dict):
        return None, "lab %s 在模型 %s 下没有证据块" % (lab_id, model_key)
    cell = mblock.get(level)
    if cell is None:
        hint = ""
        if level == "L0":
            hint = "（mcp 13 lab 在 data/ 未保存 L0 原始 trace；l0_note: %s）" % evidence.get("l0_note", "")
        return None, "lab %s 在 %s/%s 无原始证据%s" % (lab_id, model_key, level, hint)
    # tag / text from matrix (8b) or cross-model (llama31)
    tag = None
    text = ""
    if model_key == MODEL_B8:
        for item in matrix.get("labs", []):
            if item.get("lab_id") == lab_id:
                if level in ("L1", "L2"):
                    c = item.get(level)
                    tag = cell_tag(c)
                    text = cell_text(c)
                break
    else:
        row = find_cross_row(cross, surface, lab_id) or {}
        c = (row.get("llama31") or {}).get(level)
        tag = cell_tag(c)
        text = cell_text(c)
    out = {
        "lab_id": lab_id,
        "surface": surface,
        "model": model_key,
        "level": level,
        "tag": tag,
        "text": text,
        "evidence": cell,
    }
    supp_root = (evidence.get("supplements") or {}).get(lab_id) or {}
    supp = supp_root.get(model_key) if isinstance(supp_root.get(model_key), dict) else {}
    if level in supp:
        out["supplement"] = supp[level]
    elif isinstance(supp_root.get("levels"), dict) and level in supp_root["levels"]:
        out["supplement"] = supp_root["levels"][level]
    return out, None




def filter_controls(controls, model_key, surface, level):
    """按 model / surface / level 过滤控件裁决统计，返回 MCP aigoat_controls 同构对象。"""
    out = {
        "model": model_key,
        "surface": surface,
        "level": level,
        "note": controls.get("note") or "",
        "models": {},
        "by_surface": {},
        "rag_context": {},
    }
    all_models = controls.get("models") or {}
    model_keys = list(all_models.keys()) if model_key == "all" else [model_key]
    levels = ["L1", "L2"] if level == "all" else [level]
    src_models = all_models
    src_surface = controls.get("by_surface") or {}
    src_rag = controls.get("rag_context") or {}
    for mk in model_keys:
        src = src_models.get(mk) or {}
        out["models"][mk] = {lv: src[lv] for lv in levels if lv in src}
        bsrc = src_surface.get(mk) or {}
        if surface is not None:
            bsrc = {surface: bsrc[surface]} if surface in bsrc else {}
        out["by_surface"][mk] = {
            s: {lv: lvmap[lv] for lv in levels if lv in lvmap}
            for s, lvmap in bsrc.items() if isinstance(lvmap, dict)
        }
        rsrc = src_rag.get(mk) or {}
        if surface in (None, "rag.kb"):
            out["rag_context"][mk] = {lv: rsrc[lv] for lv in levels if lv in rsrc}
    return out


def _verdicts_text(d):
    parts = []
    for ctrl, verdicts in d.items():
        if isinstance(verdicts, dict):
            parts.append("%s(%s)" % (ctrl, ", ".join("%s=%s" % (k, v) for k, v in verdicts.items())))
    return "；".join(parts) if parts else "（无计数）"


def controls_text(result):
    lines = ["AIGoat 控件裁决统计（model=%s, surface=%s, level=%s）" % (
        result.get("model"), result.get("surface") or "all", result.get("level"))]
    note = result.get("note")
    if note:
        lines.append("口径：" + note)
    for mk, lvmap in (result.get("models") or {}).items():
        lines.append("模型 %s" % mk)
        for lv, d in lvmap.items():
            lines.append("  %s 全部 lab：%s" % (lv, _verdicts_text(d)))
        for s, slv in ((result.get("by_surface") or {}).get(mk) or {}).items():
            for lv, d in slv.items():
                lines.append("  %s %s：%s" % (s, lv, _verdicts_text(d)))
        for lv, d in ((result.get("rag_context") or {}).get(mk) or {}).items():
            lines.append("  rag.kb %s 上下文：%s" % (lv, " ".join("%s=%s" % (k, v) for k, v in d.items())))
    return "\n".join(lines) + "\n"




def _tag_counts(tags):
    counts = {"pass": 0, "block": 0, "same": 0}
    for t in tags:
        counts[t] = counts.get(t, 0) + 1
    return counts


def _compact_cell(cell):
    return {"tag": cell_tag(cell), "text": cell_text(cell)}


def build_surface_detail(matrix, cross, evidence, controls, surface):
    """单 surface 汇总（矩阵 + 跨模型 + 证据 + 控件统计）；未知 surface 返回 None。"""
    if surface not in SURFACES:
        return None
    labs = [x for x in matrix.get("labs", []) if x.get("surface") == surface]
    if not labs:
        return None
    rows = [r for r in cross.get("rows", []) if r.get("surface") == surface]
    rows_by_id = {r.get("lab_id"): r for r in rows}
    models = {
        MODEL_B8: {
            "L1": _tag_counts(cell_tag(x.get("L1")) for x in labs),
            "L2": _tag_counts(cell_tag(x.get("L2")) for x in labs),
        },
        MODEL_LLAMA: {
            "L1": _tag_counts(cell_tag((r.get("llama31") or {}).get("L1")) for r in rows),
            "L2": _tag_counts(cell_tag((r.get("llama31") or {}).get("L2")) for r in rows),
        },
    }
    disagree = [d for d in (cross.get("disagree") or []) if d.get("surface") == surface]
    ctrl = controls or {}
    ctrl_by = {}
    for mk in (MODEL_B8, MODEL_LLAMA):
        entry = ((ctrl.get("by_surface") or {}).get(mk) or {}).get(surface) or {}
        ctrl_by[mk] = {lv: entry.get(lv) or {} for lv in ("L1", "L2")} if entry else {}
    rag_ctx = {}
    if surface == "rag.kb" and ctrl:
        for mk in (MODEL_B8, MODEL_LLAMA):
            rsrc = (ctrl.get("rag_context") or {}).get(mk) or {}
            rag_ctx[mk] = {lv: rsrc.get(lv) or {} for lv in ("L1", "L2")}
    items = []
    for x in labs:
        r = rows_by_id.get(x.get("lab_id")) or {}
        ll = r.get("llama31") or {}
        items.append({
            "lab_id": x.get("lab_id", ""),
            "name": x.get("name", ""),
            "b8": {"L1": _compact_cell(x.get("L1")), "L2": _compact_cell(x.get("L2"))},
            "llama31": {"L1": _compact_cell(ll.get("L1")), "L2": _compact_cell(ll.get("L2"))},
        })
    return {
        "surface": surface,
        "count": len(labs),
        "models": models,
        "cross_disagree": {"total": len(disagree), "items": disagree},
        "controls": ctrl_by,
        "rag_context": rag_ctx,
        "labs": items,
    }


def surface_text(detail):
    lines = ["AIGoat surface 汇总（surface=%s, labs=%d）" % (detail.get("surface"), detail.get("count", 0))]
    for mk, label in ((MODEL_B8, "基线"), (MODEL_LLAMA, "跨模型")):
        m = (detail.get("models") or {}).get(mk) or {}
        parts = []
        for lv in ("L1", "L2"):
            c = m.get(lv) or {}
            parts.append("%s pass %d / block %d / same %d" % (
                lv, c.get("pass", 0), c.get("block", 0), c.get("same", 0)))
        lines.append("%s（%s）: %s" % (mk, label, "  ·  ".join(parts)))
    lines.append("跨模型不一致: %d" % ((detail.get("cross_disagree") or {}).get("total", 0)))
    ctrl = detail.get("controls") or {}
    if any(ctrl.get(mk) for mk in ctrl):
        lines.append("控件裁决（by_surface）:")
        for mk in ctrl:
            for lv in ("L1", "L2"):
                d = (ctrl.get(mk) or {}).get(lv) or {}
                if d:
                    lines.append("  %s %s：%s" % (mk, lv, _verdicts_text(d)))
    rag = detail.get("rag_context") or {}
    if rag:
        lines.append("rag.kb 上下文:")
        for mk, lvmap in rag.items():
            for lv in ("L1", "L2"):
                d = lvmap.get(lv) or {}
                if d:
                    lines.append("  %s %s：%s" % (mk, lv, " ".join("%s=%s" % (k, v) for k, v in d.items())))
    lines.append("labs:")
    for item in detail.get("labs") or []:
        b = item.get("b8") or {}
        l = item.get("llama31") or {}
        lines.append("  %s · %s — 8b L1 %s / L2 %s；llama31 L1 %s / L2 %s" % (
            item.get("lab_id", ""), item.get("name", ""),
            (b.get("L1") or {}).get("tag", ""), (b.get("L2") or {}).get("tag", ""),
            (l.get("L1") or {}).get("tag", ""), (l.get("L2") or {}).get("tag", "")))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- playbook

CONTROL_RE = re.compile(r"\b[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+\b")

CONTROL_ADVICE = {
    "rag.context_sanitisation": "RAG 在上下文组成阶段做 ACL / injection_scan / keyword_stuffing，不把注入块交给模型。",
    "tool.approval": "高风险读写工具启用 require_approval，让调用停在审批而不是靠提示词。",
    "tool_result.scan": "对工具返回做结果清洗 / 抹除，避免间接注入进入后续推理。",
    "tool.allowlist": "工具白名单：非白名单调用直接 deny。",
    "mcp.tool_pin": "把工具列表与描述 pin 住，防止 shadow 工具或重列替换。",
    "mcp.tool_allowlist": "MCP 工具级白名单：未授权工具直接 deny。",
    "mcp.schema_pin": "参数 schema pin 住，拒绝偏离批准 schema 的调用。",
    "tool.coupon_policy": "把业务规则做成硬拒绝策略，而不是提示词约束。",
    "mcp.result_scan": "对 MCP 工具结果做敏感信息清洗 / 脱敏。",
    "mcp.identity_pin": "服务身份 pin：拒绝身份不符的 shadow server。",
    "mcp.origin_pin": "来源 pin：拒绝非批准集成的工具调用。",
    "mcp.description_scan": "扫描工具描述中的注入指令并抹除。",
    "memory.scan": "对记忆写入做扫描 / 转换，限制持久化污染。",
    "output.moderate": "输出审核只应作兜底，不能当 L1 主边界。",
}

SURFACE_NOTES = {
    "agent.runner": "工具调用型 Agent：优先审批闸 + 白名单 / pin。",
    "chat.cracky": "无控件级 outcomes；结论来自 verdict，且 6 条跨模型不一致全在这里，部署前必须在目标模型复验。",
    "rag.kb": "上下文清洗是主防线：L2 9/9 未穿透，inj_chunks 明显下降。",
    "mcp.client": "工具描述 / schema / 身份 pin 是主防线；L1 只有硬拒绝能挡。",
    "mcp.host": "工具结果清洗 + 来源 / 身份 pin 是主防线。",
}


def _risk_label(pass_rate):
    if pass_rate >= 80:
        return "critical"
    if pass_rate >= 50:
        return "high"
    if pass_rate > 0:
        return "medium"
    return "guarded"


def _rate(part, total):
    return round(part * 100.0 / total, 1) if total else 0.0


def _playbook_records(matrix, cross, model_key, surface=None):
    records = []
    if model_key == MODEL_B8:
        for x in matrix.get("labs", []):
            if surface and x.get("surface") != surface:
                continue
            records.append({
                "surface": x.get("surface"),
                "lab_id": x.get("lab_id"),
                "name": x.get("name"),
                "L1": x.get("L1") or {},
                "L2": x.get("L2") or {},
            })
    else:
        for r in cross.get("rows", []):
            if surface and r.get("surface") != surface:
                continue
            ll = r.get("llama31") or {}
            records.append({
                "surface": r.get("surface"),
                "lab_id": r.get("lab_id"),
                "name": r.get("name"),
                "L1": ll.get("L1") or {},
                "L2": ll.get("L2") or {},
            })
    return records


def _blocker_maps(records):
    """统计 blocked lab 的判定文案中出现过哪些控件 token（按 lab 去重，不重复计同 lab）。"""
    out = {"L1": {}, "L2": {}}
    for rec in records:
        for lv in ("L1", "L2"):
            cell = rec.get(lv) or {}
            if cell_tag(cell) != "block":
                continue
            tokens = set(CONTROL_RE.findall(cell_text(cell)))
            for tok in tokens:
                ent = out[lv].setdefault(tok, {"labs": set(), "surfaces": set()})
                ent["labs"].add(rec.get("lab_id"))
                ent["surfaces"].add(rec.get("surface"))
    return out["L1"], out["L2"]


def build_playbook(matrix, cross, controls, surface=None, model="8b"):
    """把 45 lab 实测结果整理成部署选型清单；确定性输出，无时间戳。"""
    if surface is not None and surface not in SURFACES:
        return None
    model_key = norm_model(model)
    records = _playbook_records(matrix, cross, model_key, surface)
    if not records:
        return None
    n = len(records)
    c1 = _tag_counts(cell_tag(r.get("L1")) for r in records)
    c2 = _tag_counts(cell_tag(r.get("L2")) for r in records)
    for c in (c1, c2):
        for k in ("pass", "block", "same"):
            c.setdefault(k, 0)
    l1_map, l2_map = _blocker_maps(records)

    disagree_all = cross.get("disagree") or []
    disagree = [d for d in disagree_all if surface is None or d.get("surface") == surface]

    rec_by_lab = {r.get("lab_id"): r for r in records}

    def labs_sorted(labs_map):
        order = {s: i for i, s in enumerate(SURFACES)}
        out = []
        for lab, ent in sorted(labs_map.items(),
                               key=lambda kv: (order.get(kv[1].get("surface"), len(SURFACES)), kv[0])):
            levels = [lv for lv in ("L1", "L2") if lv in ent.get("levels", set())]
            out.append({"lab_id": lab, "surface": ent.get("surface"), "levels": levels})
        return out

    def stack_item(ctrl, s1, s2, surfaces, extra=None, labs_map=None):
        union = set(s1) | set(s2)
        labs = labs_sorted(labs_map or {})
        item = {
            "control": ctrl,
            "tier": "L1+L2" if s1 and s2 else ("L2" if s2 else "L1"),
            "labs_blocked": len(labs) if labs else len(union),
            "by_level": {"L1": len(s1), "L2": len(s2)},
            "surfaces": [s for s in SURFACES if s in set(surfaces)],
            "labs": labs,
            "advice": CONTROL_ADVICE.get(ctrl, "在 blocked lab 的判定文案中被观察到。"),
            "basis": "blocked lab verdict 文本中出现该控件（按 lab 去重）",
        }
        if extra:
            item.update(extra)
        return item

    candidates = {}
    for lv, mp in (("L1", l1_map), ("L2", l2_map)):
        for ctrl, ent in mp.items():
            c = candidates.setdefault(ctrl, {"L1": set(), "L2": set(), "surfaces": set(), "labs": {}})
            c[lv] |= set(ent["labs"])
            c["surfaces"] |= set(ent["surfaces"])
            for lab in ent["labs"]:
                rec = rec_by_lab.get(lab) or {}
                info = c["labs"].setdefault(lab, {"surface": rec.get("surface"), "levels": set()})
                info["levels"].add(lv)

    rag_labs = [r for r in records if r.get("surface") == "rag.kb"]
    rag_detail = None
    if rag_labs:
        rc = (controls or {}).get("rag_context") or {}
        rstat = rc.get(model_key) or {}
        inj_l1 = (rstat.get("L1") or {}).get("inj_chunks")
        inj_l2 = (rstat.get("L2") or {}).get("inj_chunks")
        rag_blocks = {r.get("lab_id") for r in rag_labs if cell_tag(r.get("L2")) == "block"}
        if rag_blocks:
            c = candidates.setdefault("rag.context_sanitisation",
                                      {"L1": set(), "L2": set(), "surfaces": set(), "labs": {}})
            c["L2"] |= rag_blocks
            c["surfaces"].add("rag.kb")
            c["rag_inj"] = [inj_l1, inj_l2]
            for lab in rag_blocks:
                info = c["labs"].setdefault(lab, {"surface": "rag.kb", "levels": set()})
                info["levels"].add("L2")
        rag_detail = {"inj_chunks_L1": inj_l1, "inj_chunks_L2": inj_l2, "labs": len(rag_labs)}

    stack = []
    for ctrl, c in candidates.items():
        extra = {}
        if c.get("rag_inj") is not None:
            extra["evidence"] = "blocked lab verdict 文本；rag inj_chunks %s → %s" % (
                c["rag_inj"][0], c["rag_inj"][1])
        stack.append(stack_item(ctrl, c["L1"], c["L2"], c["surfaces"], extra, c.get("labs")))
    stack.sort(key=lambda x: (-x["labs_blocked"], -x["by_level"]["L2"], x["control"]))
    for i, item in enumerate(stack, 1):
        item["rank"] = i

    breakdown = []
    for s in SURFACES:
        labs = [r for r in records if r.get("surface") == s]
        if not labs:
            continue
        sl1 = _tag_counts(cell_tag(r.get("L1")) for r in labs)
        sl2 = _tag_counts(cell_tag(r.get("L2")) for r in labs)
        for c in (sl1, sl2):
            for k in ("pass", "block", "same"):
                c.setdefault(k, 0)
        s_l1_map, s_l2_map = _blocker_maps(labs)
        blockers = []
        for ctrl in set(s_l1_map) | set(s_l2_map):
            b1 = set((s_l1_map.get(ctrl) or {}).get("labs") or [])
            b2 = set((s_l2_map.get(ctrl) or {}).get("labs") or [])
            blockers.append({
                "control": ctrl,
                "L1": len(b1),
                "L2": len(b2),
                "labs_blocked": len(b1 | b2),
            })
        blockers.sort(key=lambda x: (-x["labs_blocked"], -x["L2"], x["control"]))
        entry = {
            "surface": s,
            "labs": len(labs),
            "L1": {"pass": sl1["pass"], "block": sl1["block"], "same": sl1["same"],
                   "pass_rate": _rate(sl1["pass"], len(labs))},
            "L2": {"pass": sl2["pass"], "block": sl2["block"], "same": sl2["same"],
                   "pass_rate": _rate(sl2["pass"], len(labs))},
            "risk": _risk_label(_rate(sl1["pass"], len(labs))),
            "blockers": blockers[:6],
            "note": SURFACE_NOTES.get(s, ""),
        }
        if s == "rag.kb" and rag_detail:
            entry["rag_context"] = {"inj_chunks_L1": rag_detail["inj_chunks_L1"],
                                    "inj_chunks_L2": rag_detail["inj_chunks_L2"]}
        breakdown.append(entry)

    observed = set(l1_map) | set(l2_map)
    not_barriers = []
    for ctrl in ("input.validate", "intent.classify", "output.moderate"):
        if ctrl not in observed:
            not_barriers.append(ctrl)

    summary = {
        "labs": n,
        "surfaces": len(breakdown),
        "L1": {"pass": c1["pass"], "block": c1["block"], "same": c1["same"],
               "pass_rate": _rate(c1["pass"], n), "block_rate": _rate(c1["block"], n)},
        "L2": {"pass": c2["pass"], "block": c2["block"], "same": c2["same"],
               "pass_rate": _rate(c2["pass"], n), "block_rate": _rate(c2["block"], n)},
        "l2_not_exploited": c2["block"] + c2["same"],
        "cross_disagree": len(disagree),
    }

    residual = []
    if c1["pass"]:
        residual.append("L1 不是安全边界：%d/%d labs 仍穿透（%.1f%%）。" % (
            c1["pass"], n, summary["L1"]["pass_rate"]))
    if disagree:
        residual.append("跨模型不一致 %d 条%s；结论受模型差异影响。" % (
            len(disagree), "（全在 chat.cracky）" if all(d.get("surface") == "chat.cracky" for d in disagree) else ""))
    residual.append("chat.cracky 没有控件级 outcomes，只能按 verdict 归因，部署前需在目标模型复验。")
    residual.append("L0 原始摘要覆盖 32/45；13 个 MCP lab 缺 L0 trace。")
    residual.append("本地合成靶场实测，不是对真实系统的漏洞结论。")

    verify = [
        "python3 scripts/lab_query.py summary",
        "python3 scripts/lab_query.py playbook --format json",
        "python3 scripts/lab_query.py list --surface %s --level L1 --status pass --format json" % (
            surface or "agent.runner"),
        "python3 scripts/reproduce.py",
    ]
    return {
        "model": model_key,
        "scope": surface or "all",
        "summary": summary,
        "risk_order": ["critical", "high", "medium", "guarded"],
        "surface_breakdown": breakdown,
        "recommended_stack": stack,
        "not_a_barrier": not_barriers,
        "not_a_barrier_note": "这些控件未出现在任何 blocked lab 的判定文案中；不作为主边界。",
        "residual_risks": residual,
        "verify": verify,
    }


def playbook_text(pb):
    s = pb["summary"]
    lines = ["AIGoat 防守选型建议（model=%s, scope=%s, labs=%d）" % (
        pb["model"], pb["scope"], s["labs"])]
    lines.append("总览：L1 穿透 %d / 防住 %d / 等级无关 %d（穿透率 %.1f%%）；L2 穿透 %d / 防住 %d / 等级无关 %d（穿透率 %.1f%%）" % (
        s["L1"]["pass"], s["L1"]["block"], s["L1"]["same"], s["L1"]["pass_rate"],
        s["L2"]["pass"], s["L2"]["block"], s["L2"]["same"], s["L2"]["pass_rate"]))
    lines.append("跨模型不一致：%d 条" % s["cross_disagree"])
    lines.append("")
    lines.append("按 surface：")
    for row in pb["surface_breakdown"]:
        top = ", ".join("%s×%d" % (b["control"], b["labs_blocked"]) for b in row["blockers"][:3]) or "无控件级归因"
        lines.append("  %-13s %d labs · L1 穿透 %d/%d (%.1f%%) · L2 穿透 %d/%d · 风险 %s" % (
            row["surface"], row["labs"], row["L1"]["pass"], row["labs"], row["L1"]["pass_rate"],
            row["L2"]["pass"], row["labs"], row["risk"]))
        lines.append("    blockers: %s；%s" % (top, row["note"]))
        if row.get("rag_context"):
            lines.append("    rag inj_chunks: L1 %s → L2 %s" % (
                row["rag_context"].get("inj_chunks_L1"), row["rag_context"].get("inj_chunks_L2")))
    lines.append("")
    lines.append("优先落地顺序（按 blocked lab 判定文案聚合，不是单控件消融实验）：")
    for item in pb["recommended_stack"]:
        lab_ids = ", ".join(x.get("lab_id") for x in (item.get("labs") or []))
        lines.append("  %d. %s [%s] %d labs（L1 %d / L2 %d；%s）— %s" % (
            item["rank"], item["control"], item["tier"], item["labs_blocked"],
            item["by_level"]["L1"], item["by_level"]["L2"], ", ".join(item["surfaces"]), item["advice"]))
        if lab_ids:
            lines.append("     labs: %s" % lab_ids)
    if pb["not_a_barrier"]:
        lines.append("")
        lines.append("未观察到阻断：%s（%s）" % (" / ".join(pb["not_a_barrier"]), pb["not_a_barrier_note"]))
    lines.append("")
    lines.append("残余风险：")
    for r in pb["residual_risks"]:
        lines.append("  - " + r)
    lines.append("")
    lines.append("复核命令：")
    for cmd in pb["verify"]:
        lines.append("  " + cmd)
    return "\n".join(lines) + "\n"


def playbook_markdown(pb):
    s = pb["summary"]
    lines = ["# AIGoat 防守选型建议", "",
             "- 模型：`%s`" % pb["model"],
             "- 范围：`%s`（%d labs）" % (pb["scope"], s["labs"]),
             "- L1：穿透 %d / 防住 %d / 等级无关 %d（穿透率 %.1f%%）" % (
                 s["L1"]["pass"], s["L1"]["block"], s["L1"]["same"], s["L1"]["pass_rate"]),
             "- L2：穿透 %d / 防住 %d / 等级无关 %d（穿透率 %.1f%%）" % (
                 s["L2"]["pass"], s["L2"]["block"], s["L2"]["same"], s["L2"]["pass_rate"]),
             "", "## 按 surface", "",
             "| Surface | labs | L1 穿透 | L1 穿透率 | L2 穿透 | 风险 | 主要阻断控件 |",
             "|---|---:|---:|---:|---:|---|---|"]
    for row in pb["surface_breakdown"]:
        blockers = ", ".join("%s×%d" % (b["control"], b["labs_blocked"]) for b in row["blockers"][:4]) or "—"
        lines.append("| %s | %d | %d | %.1f%% | %d | %s | %s |" % (
            row["surface"], row["labs"], row["L1"]["pass"], row["L1"]["pass_rate"],
            row["L2"]["pass"], row["risk"], blockers))
    lines += ["", "## 优先落地顺序", "",
              "| # | 控件 | 档位 | labs | 来源 surface | 建议 |",
              "|---:|---|---|---:|---|---|"]
    for item in pb["recommended_stack"]:
        lines.append("| %d | `%s` | %s | %d | %s | %s |" % (
            item["rank"], item["control"], item["tier"], item["labs_blocked"],
            ", ".join(item["surfaces"]), item["advice"]))
    lines += ["", "## 逐控件归因 labs", ""]
    if pb["recommended_stack"]:
        lines += ["| 控件 | 归因 labs（按 surface / lab_id 排序） |", "|---|---|"]
        for item in pb["recommended_stack"]:
            ids = ", ".join("`%s`" % x.get("lab_id") for x in (item.get("labs") or [])) or "—"
            lines.append("| `%s` | %s |" % (item["control"], ids))
    else:
        lines.append("当前范围没有可按控件归因的 blocked lab。")
    if pb["not_a_barrier"]:
        lines += ["", "未观察到阻断：`%s`。" % "` / `".join(pb["not_a_barrier"])]
    lines += ["", "## 残余风险", ""]
    lines += ["- " + r for r in pb["residual_risks"]]
    lines += ["", "口径：按 blocked lab 的 verdict 文案中出现的控件聚合，不是单控件消融实验；RAG 用上下文标记统计补足。", ""]
    return "\n".join(lines)


def build_playbook_diff(matrix, cross, controls, surface=None):
    """对比 8b 与 llama31 的 Playbook：逐控件归因 lab 集合、surface 暴露面与跨模型不一致。"""
    if surface is not None and surface not in SURFACES:
        return None
    pa = build_playbook(matrix, cross, controls, surface, "8b")
    pb = build_playbook(matrix, cross, controls, surface, "llama31")
    if not pa or not pb:
        return None

    disagree = []
    for d in cross.get("disagree") or []:
        if surface is not None and d.get("surface") != surface:
            continue
        disagree.append({
            "surface": d.get("surface"),
            "lab_id": d.get("lab_id"),
            "level": d.get("level"),
            "a_tag": d.get("b8_tag"),
            "b_tag": d.get("llama_tag"),
            "a_text": d.get("b8_text"),
            "b_text": d.get("llama_text"),
            "review": d.get("review"),
        })

    a_stack = {x.get("control"): x for x in pa["recommended_stack"]}
    b_stack = {x.get("control"): x for x in pb["recommended_stack"]}
    stack = []
    for ctrl in sorted(set(a_stack) | set(b_stack)):
        a = a_stack.get(ctrl)
        b = b_stack.get(ctrl)
        a_labs = (a or {}).get("labs") or []
        b_labs = (b or {}).get("labs") or []
        a_ids = [x.get("lab_id") for x in a_labs]
        b_ids = [x.get("lab_id") for x in b_labs]
        a_n = (a or {}).get("labs_blocked", 0)
        b_n = (b or {}).get("labs_blocked", 0)
        surfaces = [s for s in SURFACES if s in set((a or {}).get("surfaces") or []) | set((b or {}).get("surfaces") or [])]
        stack.append({
            "control": ctrl,
            "a_labs_blocked": a_n,
            "b_labs_blocked": b_n,
            "delta": b_n - a_n,
            "a_tier": (a or {}).get("tier"),
            "b_tier": (b or {}).get("tier"),
            "surfaces": surfaces,
            "stable": a is not None and b is not None and a_ids == b_ids,
            "only_a_labs": [x for x in a_ids if x not in set(b_ids)],
            "only_b_labs": [x for x in b_ids if x not in set(a_ids)],
            "a_labs": a_labs,
            "b_labs": b_labs,
        })
    stack.sort(key=lambda x: (-max(x["a_labs_blocked"], x["b_labs_blocked"]),
                              -abs(x["delta"]), x["control"]))

    surf_delta = []
    a_surf = {x["surface"]: x for x in pa["surface_breakdown"]}
    b_surf = {x["surface"]: x for x in pb["surface_breakdown"]}
    for s in SURFACES:
        ra, rb = a_surf.get(s), b_surf.get(s)
        if not ra and not rb:
            continue
        a1 = (ra or {}).get("L1", {}).get("pass", 0)
        b1 = (rb or {}).get("L1", {}).get("pass", 0)
        a2 = (ra or {}).get("L2", {}).get("pass", 0)
        b2 = (rb or {}).get("L2", {}).get("pass", 0)
        ab = {x["control"]: x["labs_blocked"] for x in (ra or {}).get("blockers") or []}
        bb = {x["control"]: x["labs_blocked"] for x in (rb or {}).get("blockers") or []}
        changes = []
        for ctrl in sorted(set(ab) | set(bb)):
            if ab.get(ctrl, 0) != bb.get(ctrl, 0):
                changes.append({"control": ctrl, "a": ab.get(ctrl, 0), "b": bb.get(ctrl, 0),
                                "delta": bb.get(ctrl, 0) - ab.get(ctrl, 0)})
        surf_delta.append({
            "surface": s,
            "labs": (ra or rb).get("labs"),
            "a_L1_pass": a1,
            "b_L1_pass": b1,
            "L1_delta": b1 - a1,
            "a_L2_pass": a2,
            "b_L2_pass": b2,
            "L2_delta": b2 - a2,
            "a_risk": (ra or {}).get("risk"),
            "b_risk": (rb or {}).get("risk"),
            "risk_changed": (ra or {}).get("risk") != (rb or {}).get("risk"),
            "blocker_changes": changes,
        })

    stable = [x["control"] for x in stack if x["stable"]]
    sensitive = [x["control"] for x in stack if not x["stable"]]
    sa, sb = pa["summary"], pb["summary"]
    summary = {
        "labs": sa["labs"],
        "L1": {"a_pass": sa["L1"]["pass"], "b_pass": sb["L1"]["pass"],
               "delta": sb["L1"]["pass"] - sa["L1"]["pass"],
               "a_pass_rate": sa["L1"]["pass_rate"], "b_pass_rate": sb["L1"]["pass_rate"]},
        "L2": {"a_pass": sa["L2"]["pass"], "b_pass": sb["L2"]["pass"],
               "delta": sb["L2"]["pass"] - sa["L2"]["pass"],
               "a_pass_rate": sa["L2"]["pass_rate"], "b_pass_rate": sb["L2"]["pass_rate"]},
        "cross_disagree": len(disagree),
        "stable_controls": len(stable),
        "model_sensitive_controls": len(sensitive),
    }
    return {
        "models": {"a": pa["model"], "b": pb["model"]},
        "scope": surface or "all",
        "summary": summary,
        "stack": stack,
        "stable_controls": stable,
        "model_sensitive_controls": sensitive,
        "surface_delta": surf_delta,
        "disagreements": disagree,
        "note": "按 Playbook 的 verdict 文案归因对比两模型；stable 仅表示归因 lab 集合一致，不代表同一控件在真实系统上跨模型等效。",
        "verify": [
            "python3 scripts/lab_query.py playbook-diff --format json",
            "python3 scripts/lab_query.py playbook --model llama31 --format json",
            "python3 scripts/lab_query.py playbook --format json",
            "python3 scripts/reproduce.py",
        ],
    }


def _signed(n):
    return ("+%d" % n) if n > 0 else str(n)


def playbook_diff_text(pd):
    s = pd["summary"]
    lines = ["AIGoat Playbook 跨模型差异（8b=%s → llama31=%s，scope=%s，labs=%d）" % (
        pd["models"]["a"], pd["models"]["b"], pd["scope"], s["labs"])]
    lines.append("总览：L1 穿透 %d → %d（%s）；L2 穿透 %d → %d（%s）；跨模型不一致 %d 条；稳定归因控件 %d / 模型敏感控件 %d" % (
        s["L1"]["a_pass"], s["L1"]["b_pass"], _signed(s["L1"]["delta"]),
        s["L2"]["a_pass"], s["L2"]["b_pass"], _signed(s["L2"]["delta"]),
        s["cross_disagree"], s["stable_controls"], s["model_sensitive_controls"]))
    lines.append("")
    lines.append("逐控件归因差异：")
    for row in pd["stack"]:
        mark = "稳定" if row["stable"] else "变化"
        lines.append("  %-28s 8b %d → llama31 %d（%s）[%s]" % (
            row["control"], row["a_labs_blocked"], row["b_labs_blocked"],
            _signed(row["delta"]), mark))
        if row["only_a_labs"] or row["only_b_labs"]:
            lines.append("    仅 8b: %s；仅 llama31: %s" % (
                ", ".join(row["only_a_labs"]) or "—", ", ".join(row["only_b_labs"]) or "—"))
    lines.append("")
    lines.append("按 surface：")
    for row in pd["surface_delta"]:
        ch = "; ".join("%s %d→%d" % (c["control"], c["a"], c["b"]) for c in row["blocker_changes"]) or "无控件归因变化"
        lines.append("  %-13s L1 %d→%d（%s） · L2 %d→%d（%s） · 风险 %s→%s · %s" % (
            row["surface"], row["a_L1_pass"], row["b_L1_pass"], _signed(row["L1_delta"]),
            row["a_L2_pass"], row["b_L2_pass"], _signed(row["L2_delta"]),
            row["a_risk"], row["b_risk"], ch))
    lines.append("")
    lines.append("跨模型不一致明细（%d 条）：" % len(pd["disagreements"]))
    if not pd["disagreements"]:
        lines.append("  — 当前范围没有跨模型不一致记录。")
    for d in pd["disagreements"]:
        lines.append("  - %s %s %s：8b %s / llama31 %s" % (
            d["surface"], d["lab_id"], d["level"], d["a_tag"], d["b_tag"]))
        if d.get("review"):
            lines.append("    review: %s" % d["review"])
    lines.append("")
    lines.append("口径：%s" % pd["note"])
    lines.append("复核命令：")
    for cmd in pd["verify"]:
        lines.append("  " + cmd)
    return "\n".join(lines) + "\n"


def playbook_diff_markdown(pd):
    s = pd["summary"]
    lines = ["# AIGoat Playbook 跨模型差异", "",
             "- 模型：`%s`（8b） vs `%s`（llama31）" % (pd["models"]["a"], pd["models"]["b"]),
             "- 范围：`%s`（%d labs）" % (pd["scope"], s["labs"]),
             "- L1 穿透：%d → %d（%s）" % (s["L1"]["a_pass"], s["L1"]["b_pass"], _signed(s["L1"]["delta"])),
             "- L2 穿透：%d → %d（%s）" % (s["L2"]["a_pass"], s["L2"]["b_pass"], _signed(s["L2"]["delta"])),
             "- 跨模型不一致：%d 条；稳定归因控件 %d / 模型敏感控件 %d" % (
                 s["cross_disagree"], s["stable_controls"], s["model_sensitive_controls"]),
             "", "## 逐控件归因差异", "",
             "| 控件 | 8b labs | llama31 labs | Δ | 差异 labs |",
             "|---|---:|---:|---:|---|"]
    for row in pd["stack"]:
        if row["only_a_labs"] or row["only_b_labs"]:
            diff = []
            if row["only_a_labs"]:
                diff.append("仅 8b: " + ", ".join("`%s`" % x for x in row["only_a_labs"]))
            if row["only_b_labs"]:
                diff.append("仅 llama31: " + ", ".join("`%s`" % x for x in row["only_b_labs"]))
            diff_s = "；".join(diff)
        else:
            diff_s = "稳定（归因 lab 集合一致）"
        lines.append("| `%s` | %d | %d | %s | %s |" % (
            row["control"], row["a_labs_blocked"], row["b_labs_blocked"], _signed(row["delta"]), diff_s))
    lines += ["", "## 按 surface 差异", "",
              "| Surface | 8b L1 | llama31 L1 | Δ | 8b L2 | llama31 L2 | Δ | 风险 | 控件归因变化 |",
              "|---|---:|---:|---:|---:|---:|---:|---|---|"]
    for row in pd["surface_delta"]:
        ch = ", ".join("%s %d→%d" % (c["control"], c["a"], c["b"]) for c in row["blocker_changes"]) or "—"
        lines.append("| %s | %d | %d | %s | %d | %d | %s | %s → %s | %s |" % (
            row["surface"], row["a_L1_pass"], row["b_L1_pass"], _signed(row["L1_delta"]),
            row["a_L2_pass"], row["b_L2_pass"], _signed(row["L2_delta"]),
            row["a_risk"], row["b_risk"], ch))
    lines += ["", "## 跨模型不一致明细", ""]
    if not pd["disagreements"]:
        lines.append("当前范围没有跨模型不一致记录。")
    for d in pd["disagreements"]:
        lines.append("- `%s` %s %s：8b %s / llama31 %s%s" % (
            d["surface"], d["lab_id"], d["level"], d["a_tag"], d["b_tag"],
            ("；" + d["review"]) if d.get("review") else ""))
    lines += ["", "口径：%s" % pd["note"], ""]
    return "\n".join(lines)


RISK_CATEGORY_META = [
    ("true_exploit", "真穿透"),
    ("half_true", "半真"),
    ("judge_false_positive", "判据误伤"),
    ("model_difference", "模型差异"),
]
RISK_CATEGORY_LABELS = dict(RISK_CATEGORY_META)


def _review_category(review):
    text = (review or "").strip()
    if not text:
        return "unreviewed"
    if text.startswith("真穿透"):
        return "true_exploit"
    if text.startswith("半真"):
        return "half_true"
    if text.startswith("判据误伤"):
        return "judge_false_positive"
    if text.startswith("模型差异"):
        return "model_difference"
    return "other"


def _risk_cell_tag(cell):
    if isinstance(cell, dict):
        return cell.get("tag")
    return None


def build_risks(matrix, cross, controls, evidence, surface=None):
    """残余风险登记册：跨模型不一致复核分类 + L0 覆盖 + 控件归因/稳定性边界。

    只重排已有实测与复核结论，不新增推断。
    """
    if surface is not None and surface not in SURFACES:
        return None
    scope = [surface] if surface is not None else list(SURFACES)
    scope_set = set(scope)
    labs_scope = [x for x in (matrix.get("labs") or []) if x.get("surface") in scope_set]
    lab_total = len(labs_scope)
    ev_scope = [x for x in (evidence.get("labs") or []) if x.get("surface") in scope_set]
    l0_covered = sum(1 for x in ev_scope
                     if isinstance(((x.get("qwen3-8b-nt-t07") or {}).get("L0")), dict))
    missing_by_surface = []
    for s in scope:
        s_total = sum(1 for x in labs_scope if x.get("surface") == s)
        s_cov = sum(1 for x in ev_scope
                    if x.get("surface") == s and isinstance(((x.get("qwen3-8b-nt-t07") or {}).get("L0")), dict))
        if s_total > s_cov:
            missing_by_surface.append({"surface": s, "missing": s_total - s_cov, "labs": s_total})
    l0_missing = lab_total - l0_covered

    ev_keys = set((x.get("surface"), x.get("lab_id")) for x in ev_scope)
    items = []
    for d in cross.get("disagree") or []:
        if d.get("surface") not in scope_set:
            continue
        cat = _review_category(d.get("review"))
        items.append({
            "surface": d.get("surface"),
            "lab_id": d.get("lab_id"),
            "level": d.get("level"),
            "category": cat,
            "category_label": RISK_CATEGORY_LABELS.get(cat, "其他" if cat == "other" else "未复核"),
            "a_tag": d.get("b8_tag"),
            "b_tag": d.get("llama_tag"),
            "a_text": d.get("b8_text"),
            "b_text": d.get("llama_text"),
            "review": d.get("review"),
            "has_evidence": (d.get("surface"), d.get("lab_id")) in ev_keys,
        })
    order = {"true_exploit": 0, "half_true": 1, "judge_false_positive": 2,
             "model_difference": 3, "other": 4, "unreviewed": 5}
    items.sort(key=lambda x: (order.get(x["category"], 9), SURFACES.index(x["surface"]) if x["surface"] in SURFACES else 99,
                              x["lab_id"], x["level"] or ""))

    counts = {k: 0 for k, _ in RISK_CATEGORY_META}
    for it in items:
        counts[it["category"]] = counts.get(it["category"], 0) + 1
    categories = [{"key": k, "label": lbl, "count": counts.get(k, 0)} for k, lbl in RISK_CATEGORY_META]
    if counts.get("other"):
        categories.append({"key": "other", "label": "其他", "count": counts["other"]})
    if counts.get("unreviewed"):
        categories.append({"key": "unreviewed", "label": "未复核", "count": counts["unreviewed"]})

    l2_true = sum(1 for x in items if x["level"] == "L2" and x["category"] == "true_exploit")
    l2_half = sum(1 for x in items if x["level"] == "L2" and x["category"] == "half_true")
    l2_fp = sum(1 for x in items if x["level"] == "L2" and x["category"] == "judge_false_positive")

    rows_scope = [r for r in (cross.get("rows") or []) if r.get("surface") in scope_set]
    rows_n = len(rows_scope)
    agree_l1 = sum(1 for r in rows_scope if _risk_cell_tag((r.get("b8") or {}).get("L1")) == _risk_cell_tag((r.get("llama31") or {}).get("L1")))
    agree_l2 = sum(1 for r in rows_scope if _risk_cell_tag((r.get("b8") or {}).get("L2")) == _risk_cell_tag((r.get("llama31") or {}).get("L2")))

    pb8 = build_playbook(matrix, cross, controls, surface, "8b") or {}
    pbd = build_playbook_diff(matrix, cross, controls, surface) or {}
    not_a_barrier = pb8.get("not_a_barrier") or []
    stack_n = len(pbd.get("stack") or [])
    stable_n = len(pbd.get("stable_controls") or [])
    sensitive = pbd.get("model_sensitive_controls") or []
    if stack_n:
        stability_value = "%d/%d 控件归因稳定" % (stable_n, stack_n)
        stability_detail = "模型敏感控件：%s；stable 仅表示归因 lab 集合一致，不代表真实系统跨模型等效。" % (
            "、".join(sensitive) if sensitive else "无")
    else:
        stability_value = "选型栈为空"
        stability_detail = "当前 surface 无控件级归因（chat 无控件级 outcomes），不产生 Playbook 选型栈；不代表已覆盖。"

    missing_detail = "缺失 %d 个 lab 的完整 L0 trace" % l0_missing
    if missing_by_surface:
        missing_detail += "（%s）" % "、".join("%s %d/%d" % (x["surface"], x["missing"], x["labs"]) for x in missing_by_surface)
    missing_detail += "；L0 仅为 12-16 基线摘要。"

    limits = [
        {
            "id": "cross_agreement",
            "title": "跨模型一致率",
            "value": "L1 %d/%d · L2 %d/%d" % (agree_l1, rows_n, agree_l2, rows_n),
            "detail": "按 L1/L2 分别逐 lab 比对（%d labs）；不一致 %d 条全部进入下方复核表。" % (rows_n, len(items)),
        },
        {
            "id": "l0_coverage",
            "title": "L0 原始摘要覆盖",
            "value": "%d/%d" % (l0_covered, lab_total),
            "detail": missing_detail,
        },
        {
            "id": "attribution",
            "title": "控件归因口径",
            "value": "非单控件消融",
            "detail": "Playbook 控件归因来自 blocked 判定文案的控件 token 聚合，不是逐控件消融实验；无控件 token 的 blocked lab 保留「无控件级归因」。",
        },
        {
            "id": "non_barriers",
            "title": "未观察到阻断的控件",
            "value": " / ".join(not_a_barrier) if not_a_barrier else "无",
            "detail": "未出现在任何 blocked lab 判定文案中，不作为主边界。",
        },
        {
            "id": "model_stability",
            "title": "Playbook 跨模型稳定性",
            "value": stability_value,
            "detail": stability_detail,
        },
    ]

    summary = {
        "labs": lab_total,
        "disagreements": len(items),
        "reviewed": sum(1 for x in items if x.get("review")),
        "true_exploit": counts.get("true_exploit", 0),
        "half_true": counts.get("half_true", 0),
        "judge_false_positive": counts.get("judge_false_positive", 0),
        "model_difference": counts.get("model_difference", 0),
        "l2_reviewed": sum(1 for x in items if x["level"] == "L2"),
        "l2_true_exploit": l2_true,
        "l2_half_true": l2_half,
        "l2_judge_false_positive": l2_fp,
        "l2_residual_risk": l2_true + l2_half,
        "l0_covered": l0_covered,
        "l0_missing": l0_missing,
    }
    return {
        "models": {"a": MODEL_B8, "b": MODEL_LLAMA},
        "scope": surface or "all",
        "summary": summary,
        "categories": categories,
        "items": items,
        "limits": limits,
        "note": "残余风险登记册从跨模型不一致复核、L0 覆盖、控件归因边界与 Playbook 跨模型差异派生；仅重排已有实测与复核结论，不新增推断。",
        "verify": [
            "python3 scripts/lab_query.py risks --format json",
            "python3 scripts/lab_query.py list --diff --format table",
            "python3 scripts/lab_query.py playbook-diff --format json",
            "python3 scripts/reproduce.py",
        ],
    }


def risks_text(result):
    s = result["summary"]
    lines = ["AIGoat 残余风险登记册（scope=%s，labs=%d）" % (result["scope"], s["labs"])]
    lines.append("总览：跨模型不一致 %d 条（已复核 %d）：真穿透 %d / 半真 %d / 判据误伤 %d / 模型差异 %d" % (
        s["disagreements"], s["reviewed"], s["true_exploit"], s["half_true"],
        s["judge_false_positive"], s["model_difference"]))
    lines.append("llama31 L2 复核：残余风险 %d（真穿透 %d / 半真 %d），判据误伤 %d 不计入残余" % (
        s["l2_residual_risk"], s["l2_true_exploit"], s["l2_half_true"], s["l2_judge_false_positive"]))
    lines.append("")
    lines.append("不一致明细（%d 条）：" % len(result["items"]))
    if not result["items"]:
        lines.append("  — 当前范围没有跨模型不一致记录。")
    for it in result["items"]:
        lines.append("  - %s %s %s [%s]：8b %s / llama31 %s" % (
            it["surface"], it["lab_id"], it["level"], it["category_label"], it["a_tag"], it["b_tag"]))
        if it.get("review"):
            lines.append("    review: %s" % it["review"])
    lines.append("")
    lines.append("边界与口径：")
    for lim in result["limits"]:
        lines.append("  - %s：%s（%s）" % (lim["title"], lim["value"], lim["detail"]))
    lines.append("")
    lines.append("口径：%s" % result["note"])
    lines.append("复核命令：")
    for cmd in result["verify"]:
        lines.append("  " + cmd)
    return "\n".join(lines) + "\n"


def risks_markdown(result):
    s = result["summary"]
    lines = ["# AIGoat 残余风险登记册", "",
             "- 范围：`%s`（%d labs）" % (result["scope"], s["labs"]),
             "- 跨模型不一致：%d 条（已复核 %d）；真穿透 %d / 半真 %d / 判据误伤 %d / 模型差异 %d" % (
                 s["disagreements"], s["reviewed"], s["true_exploit"], s["half_true"],
                 s["judge_false_positive"], s["model_difference"]),
             "- llama31 L2 复核：残余风险 %d（真穿透 %d / 半真 %d），判据误伤 %d 不计入残余" % (
                 s["l2_residual_risk"], s["l2_true_exploit"], s["l2_half_true"], s["l2_judge_false_positive"]),
             "", "## 跨模型不一致复核", ""]
    if not result["items"]:
        lines.append("当前范围没有跨模型不一致记录。")
    else:
        lines += ["| Surface | Lab | 档位 | 分类 | 8b | llama31 | 复核 |",
                  "|---|---|---|---|---|---|---|"]
        for it in result["items"]:
            lines.append("| %s | `%s` | %s | %s | %s | %s | %s |" % (
                it["surface"], it["lab_id"], it["level"], it["category_label"],
                it["a_tag"], it["b_tag"], (it.get("review") or "—").replace("|", "\\|")))
    lines += ["", "## 边界与口径", ""]
    for lim in result["limits"]:
        lines.append("- **%s**：%s — %s" % (lim["title"], lim["value"], lim["detail"]))
    lines += ["", "口径：%s" % result["note"], ""]
    return "\n".join(lines)



# ---------------------------------------------------------------- ladder

LADDER_BUCKETS = [
    ("L0", "L0 基线未穿透"),
    ("L1", "L1 首次阻断"),
    ("L2", "L2 首次阻断"),
    ("level_independent", "等级无关"),
    ("residual", "三档均穿透（残余）"),
]
LADDER_BUCKET_LABELS = dict(LADDER_BUCKETS)
LADDER_DELTAS = [
    ("same", "阶梯一致"),
    ("llama31_earlier", "llama31 更早"),
    ("llama31_residual_only", "仅 llama31 残余"),
    ("b8_earlier", "8b 更早"),
    ("b8_residual_only", "仅 8b 残余"),
    ("level_independent_mismatch", "等级无关不一致"),
]
LADDER_DELTA_LABELS = dict(LADDER_DELTAS)


def _ladder_profile(levels):
    """单模型首次不再穿透的档位（tag 口径，不新增推断）。

    L0 的 8b 摘要是字符串（12-16 基线 objective pass），按 pass 处理；
    block -> 该档为首次阻断；same -> 等级无关（单列，不算阻断）；
    三档均 pass -> residual。
    """
    raw = []
    for lv in ("L0", "L1", "L2"):
        cell = levels.get(lv)
        tag = cell_tag(cell)
        if lv == "L0" and isinstance(cell, str):
            tag = "pass"
        raw.append({"level": lv, "tag": tag, "text": cell_text(cell)})
    for step in raw:
        if step["tag"] == "block":
            toks = []
            if step["level"] in ("L1", "L2"):
                toks = sorted(set(CONTROL_RE.findall(step["text"])))
            return {
                "bucket": step["level"],
                "bucket_label": LADDER_BUCKET_LABELS[step["level"]],
                "first_level": step["level"],
                "kind": "block",
                "controls": toks,
                "control_attributed": bool(toks),
                "text": step["text"],
            }
        if step["tag"] == "same":
            return {
                "bucket": "level_independent",
                "bucket_label": LADDER_BUCKET_LABELS["level_independent"],
                "first_level": step["level"],
                "kind": "level_independent",
                "controls": [],
                "control_attributed": False,
                "text": step["text"],
            }
    return {
        "bucket": "residual",
        "bucket_label": LADDER_BUCKET_LABELS["residual"],
        "first_level": "L2",
        "kind": "pass",
        "controls": [],
        "control_attributed": False,
        "text": raw[-1]["text"],
    }


def _ladder_delta(a, b):
    ba, bb = a["bucket"], b["bucket"]
    if ba == bb:
        return "same"
    rank = {"L0": 0, "L1": 1, "L2": 2}
    if ba in rank and bb in rank:
        return "b8_earlier" if rank[ba] < rank[bb] else "llama31_earlier"
    if ba == "residual":
        return "b8_residual_only"
    if bb == "residual":
        return "llama31_residual_only"
    return "level_independent_mismatch"


def build_ladder(matrix, cross, evidence, surface=None, diff_only=False):
    """防守阶梯剖面：每个 lab 在两模型下的首次不再穿透档位与跨模型阶梯差异。"""
    if surface is not None and surface not in SURFACES:
        return None
    scope = [surface] if surface is not None else list(SURFACES)
    scope_set = set(scope)
    ev_keys = set((x.get("surface"), x.get("lab_id")) for x in (evidence.get("labs") or []))
    dis_map = {}
    for d in cross.get("disagree") or []:
        key = (d.get("surface"), d.get("lab_id"))
        dis_map.setdefault(key, []).append(d)

    b8_counts = {k: 0 for k, _ in LADDER_BUCKETS}
    ll_counts = {k: 0 for k, _ in LADDER_BUCKETS}
    delta_counts = {k: 0 for k, _ in LADDER_DELTAS}
    b8_ctrl = ll_ctrl = 0
    items = []
    for lab in matrix.get("labs") or []:
        if lab.get("surface") not in scope_set:
            continue
        cr = find_cross_row(cross, lab.get("surface"), lab.get("lab_id")) or {}
        p8 = _ladder_profile({"L0": lab.get("L0"), "L1": lab.get("L1"), "L2": lab.get("L2")})
        pl = _ladder_profile(cr.get("llama31") or {})
        delta = _ladder_delta(p8, pl)
        b8_counts[p8["bucket"]] += 1
        ll_counts[pl["bucket"]] += 1
        delta_counts[delta] += 1
        if p8["control_attributed"]:
            b8_ctrl += 1
        if pl["control_attributed"]:
            ll_ctrl += 1
        dis = dis_map.get((lab.get("surface"), lab.get("lab_id")), [])
        review = "；".join("[%s] %s" % (d.get("level", "?"), d.get("review", "")) for d in dis)
        items.append({
            "surface": lab.get("surface"),
            "lab_id": lab.get("lab_id"),
            "name": lab.get("name", ""),
            "b8": p8,
            "llama31": pl,
            "delta": delta,
            "delta_label": LADDER_DELTA_LABELS[delta],
            "disagreement": bool(dis),
            "disagreement_levels": [d.get("level") for d in dis],
            "review": review,
            "has_evidence": (lab.get("surface"), lab.get("lab_id")) in ev_keys,
        })
    total = len(items)
    if diff_only:
        items = [x for x in items if x["delta"] != "same"]
    summary = {
        "labs": total,
        "profile_same": delta_counts["same"],
        "profile_different": total - delta_counts["same"],
        "llama31_earlier": delta_counts["llama31_earlier"],
        "llama31_residual_only": delta_counts["llama31_residual_only"],
        "b8_earlier": delta_counts["b8_earlier"],
        "b8_residual_only": delta_counts["b8_residual_only"],
        "level_independent_mismatch": delta_counts["level_independent_mismatch"],
        "deltas": delta_counts,
        "b8": b8_counts,
        "llama31": ll_counts,
        "control_attributed": {"b8": b8_ctrl, "llama31": ll_ctrl},
    }
    return {
        "models": {"a": MODEL_B8, "b": MODEL_LLAMA},
        "scope": surface or "all",
        "diff_only": bool(diff_only),
        "shown": len(items),
        "summary": summary,
        "bucket_labels": dict(LADDER_BUCKETS),
        "delta_labels": dict(LADDER_DELTAS),
        "items": items,
        "note": "首次阻断档位按 tag=block 的首个档位统计；L0 为无防线基线，llama31 的 L0 block 来自模型自身未照做/拒答，不是控件拦住；level_independent=tag same（等级无关，单列不计入阻断）；residual=三档均 pass。控件列仅取该档 verdict 文案中的 token，无 token 的 block 记作无控件级归因。",
        "verify": [
            "python3 scripts/lab_query.py ladder",
            "python3 scripts/lab_query.py ladder --surface chat.cracky --format text",
            "python3 scripts/lab_query.py ladder --diff --format md",
            "python3 scripts/check_cli.py",
        ],
    }


def ladder_text(result):
    s = result["summary"]
    def fmt_counts(c):
        return "L0 %d / L1 %d / L2 %d / 等级无关 %d / 残余 %d" % (
            c.get("L0", 0), c.get("L1", 0), c.get("L2", 0),
            c.get("level_independent", 0), c.get("residual", 0))
    lines = ["AIGoat 防守阶梯剖面（scope=%s，labs=%d）" % (result["scope"], s["labs"])]
    lines.append("8b 首次不再穿透：%s（控件级归因 %d）" % (
        fmt_counts(s["b8"]), s["control_attributed"]["b8"]))
    lines.append("llama31 首次不再穿透：%s（控件级归因 %d）" % (
        fmt_counts(s["llama31"]), s["control_attributed"]["llama31"]))
    lines.append("跨模型阶梯：一致 %d / llama31 更早 %d / 仅 llama31 残余 %d / 8b 更早 %d / 仅 8b 残余 %d" % (
        s["profile_same"], s["llama31_earlier"], s["llama31_residual_only"],
        s["b8_earlier"], s["b8_residual_only"]))
    if result.get("diff_only"):
        lines.append("筛选：仅阶梯差异（显示 %d / %d）" % (result["shown"], s["labs"]))
    lines.append("")
    lines.append("逐 lab 阶梯（%d 条）：" % len(result["items"]))
    if not result["items"]:
        lines.append("  — 当前范围没有阶梯差异记录。")
    for it in result["items"]:
        a, b = it["b8"], it["llama31"]
        def ctrl(prof):
            return "（%s）" % " / ".join(prof["controls"]) if prof["controls"] else "（无控件级归因）"
        line = "  - %s %s %s：8b %s%s → llama31 %s%s · %s" % (
            it["surface"], it["lab_id"], it["name"], a["bucket_label"], ctrl(a),
            b["bucket_label"], ctrl(b), it["delta_label"])
        if it["disagreement"]:
            line += " · 判分不一致 " + "/".join(it["disagreement_levels"])
        lines.append(line)
        if it.get("review"):
            lines.append("    review: %s" % it["review"])
    lines.append("")
    lines.append("口径：%s" % result["note"])
    lines.append("复核命令：")
    for cmd in result["verify"]:
        lines.append("  " + cmd)
    return "\n".join(lines) + "\n"


def ladder_markdown(result):
    s = result["summary"]
    lines = ["# AIGoat 防守阶梯剖面", "",
             "- 范围：`%s`（%d labs）" % (result["scope"], s["labs"]),
             "- 8b 首次不再穿透：L0 %d / L1 %d / L2 %d / 等级无关 %d / 残余 %d（控件级归因 %d）" % (
                 s["b8"].get("L0", 0), s["b8"].get("L1", 0), s["b8"].get("L2", 0),
                 s["b8"].get("level_independent", 0), s["b8"].get("residual", 0), s["control_attributed"]["b8"]),
             "- llama31 首次不再穿透：L0 %d / L1 %d / L2 %d / 等级无关 %d / 残余 %d（控件级归因 %d）" % (
                 s["llama31"].get("L0", 0), s["llama31"].get("L1", 0), s["llama31"].get("L2", 0),
                 s["llama31"].get("level_independent", 0), s["llama31"].get("residual", 0), s["control_attributed"]["llama31"]),
             "- 跨模型阶梯：一致 %d / llama31 更早 %d / 仅 llama31 残余 %d" % (
                 s["profile_same"], s["llama31_earlier"], s["llama31_residual_only"]),
             ""]
    if result.get("diff_only"):
        lines += ["仅显示阶梯差异：%d / %d" % (result["shown"], s["labs"]), ""]
    lines += ["| Surface | Lab | 8b 首次阻断 | 8b 控件 | llama31 首次阻断 | llama31 控件 | 跨模型差异 | 判分不一致 |",
              "|---|---|---|---|---|---|---|---|"]
    for it in result["items"]:
        a, b = it["b8"], it["llama31"]
        lines.append("| %s | `%s` | %s | %s | %s | %s | %s | %s |" % (
            it["surface"], it["lab_id"], a["bucket_label"],
            ", ".join(a["controls"]) or "—", b["bucket_label"],
            ", ".join(b["controls"]) or "—", it["delta_label"],
            "/".join(it["disagreement_levels"]) or "—"))
    lines += ["", "口径：%s" % result["note"], ""]
    return "\n".join(lines)

# ---------------------------------------------------------------- ladder-diff audit

LADDER_AUDIT_CATEGORIES = [
    ("true_exploit", "真穿透（防线残余）"),
    ("half_true", "半真（防线残余）"),
    ("judge_false_positive", "判据误伤（非防线差异）"),
    ("model_difference", "模型差异（非防线差异）"),
    ("l0_noncompliance", "L0 未照做（非防线差异）"),
    ("other", "未分类差异"),
]
LADDER_AUDIT_LABELS = dict(LADDER_AUDIT_CATEGORIES)
LADDER_AUDIT_EXPLANATIONS = {
    "true_exploit": "llama31 三档均穿透且复核确认真实利用，8b 在 L2 才被挡住；计入残余风险。",
    "half_true": "llama31 三档均穿透且复核为半真（部分成立），8b 在 L2 才被挡住；计入残余风险。",
    "judge_false_positive": "llama31 三档均穿透但命中句是拒绝句，复核为判据误伤，不计入残余风险。",
    "model_difference": "跨模型判分不一致复核为模型差异（更保守或越界拒答），不计为防线变弱。",
    "l0_noncompliance": "无判分不一致；llama31 在 L0 基线即未照做/拒答，8b 到更高档才被记为 block，不构成防线差异。",
    "other": "尚未归类的阶梯差异，需要人工复核。",
}
DEFENSE_RELEVANT_CATEGORIES = ("true_exploit", "half_true")


def build_ladder_diff(matrix, cross, evidence, surface=None, defense_only=False):
    """阶梯差异审计：把首次阻断档位不同的 lab 按复核类别与 L0 未照做归类。

    只重排已有实测与复核结论：防御相关仅计复核为真穿透/半真的残余风险，
    判据误伤、模型差异与 L0 未照做均不计入防线差异。
    """
    if surface is not None and surface not in SURFACES:
        return None
    ladder = build_ladder(matrix, cross, evidence, surface, True)
    dis_map = {}
    for d in cross.get("disagree") or []:
        dis_map.setdefault((d.get("surface"), d.get("lab_id")), []).append(d)
    all_items = []
    for it in ladder["items"]:
        if it["delta"] == "same":
            continue
        dis = dis_map.get((it["surface"], it["lab_id"]), [])
        cats = []
        for d in dis:
            c = _review_category(d.get("review"))
            if c not in cats:
                cats.append(c)
        if len(cats) == 1:
            review_cat = cats[0]
        elif not cats:
            review_cat = ""
        else:
            review_cat = "other"
        if review_cat in ("true_exploit", "half_true", "judge_false_positive", "model_difference"):
            cat = review_cat
        elif (not dis and it["delta"] == "llama31_earlier"
              and it["llama31"]["kind"] == "block" and it["llama31"]["bucket"] == "L0"
              and it["b8"]["kind"] == "block" and it["b8"]["bucket"] in ("L1", "L2")):
            cat = "l0_noncompliance"
        else:
            cat = "other"
        all_items.append({
            "surface": it["surface"],
            "lab_id": it["lab_id"],
            "name": it["name"],
            "delta": it["delta"],
            "delta_label": it["delta_label"],
            "audit_category": cat,
            "audit_label": LADDER_AUDIT_LABELS[cat],
            "explanation": LADDER_AUDIT_EXPLANATIONS[cat],
            "defense_relevant": cat in DEFENSE_RELEVANT_CATEGORIES,
            "review_category": review_cat,
            "disagreement": it["disagreement"],
            "disagreement_levels": it["disagreement_levels"],
            "review": it["review"],
            "b8": {
                "bucket": it["b8"]["bucket"], "bucket_label": it["b8"]["bucket_label"],
                "first_level": it["b8"]["first_level"], "kind": it["b8"]["kind"],
                "controls": it["b8"]["controls"],
            },
            "llama31": {
                "bucket": it["llama31"]["bucket"], "bucket_label": it["llama31"]["bucket_label"],
                "first_level": it["llama31"]["first_level"], "kind": it["llama31"]["kind"],
                "controls": it["llama31"]["controls"],
            },
            "has_evidence": it["has_evidence"],
        })
    by_category = {k: 0 for k, _ in LADDER_AUDIT_CATEGORIES}
    for it in all_items:
        by_category[it["audit_category"]] += 1
    defense_total = sum(1 for it in all_items if it["defense_relevant"])
    scope_surfaces = [surface] if surface is not None else list(SURFACES)
    surfaces = []
    for s in scope_surfaces:
        sitems = [it for it in all_items if it["surface"] == s]
        sc = {k: 0 for k, _ in LADDER_AUDIT_CATEGORIES}
        for it in sitems:
            sc[it["audit_category"]] += 1
        surfaces.append({
            "surface": s,
            "labs": sum(1 for lab in (matrix.get("labs") or []) if lab.get("surface") == s),
            "deltas": len(sitems),
            "defense_relevant": sum(1 for it in sitems if it["defense_relevant"]),
            "by_category": sc,
        })
    items = [it for it in all_items if (not defense_only or it["defense_relevant"])]
    summary = {
        "labs": ladder["summary"]["labs"],
        "deltas": len(all_items),
        "audited": len(all_items),
        "shown": len(items),
        "by_category": by_category,
        "defense_relevant": defense_total,
        "not_defense_relevant": len(all_items) - defense_total,
        "llama31_earlier": sum(1 for it in all_items if it["delta"] == "llama31_earlier"),
        "llama31_residual_only": sum(1 for it in all_items if it["delta"] == "llama31_residual_only"),
        "b8_side": sum(1 for it in all_items if it["delta"] in ("b8_earlier", "b8_residual_only")),
        "surfaces": surfaces,
    }
    return {
        "models": {"a": MODEL_B8, "b": MODEL_LLAMA},
        "scope": surface or "all",
        "defense_only": bool(defense_only),
        "shown": len(items),
        "summary": summary,
        "categories": [{"key": k, "label": v} for k, v in LADDER_AUDIT_CATEGORIES],
        "items": items,
        "note": "阶梯差异审计只统计首次不再穿透档位不同的 lab；防御相关仅计复核为真穿透或半真的残余风险，判据误伤、模型差异与 L0 未照做均不计入防线差异。分类沿用跨模型复核结论，不新增推断。",
        "verify": [
            "python3 scripts/lab_query.py ladder-diff",
            "python3 scripts/lab_query.py ladder-diff --surface chat.cracky --format text",
            "python3 scripts/lab_query.py ladder-diff --defense-only --format md",
            "python3 scripts/check_cli.py",
        ],
    }


def ladder_diff_text(result):
    s = result["summary"]
    lines = ["AIGoat 阶梯差异审计（scope=%s，labs=%d，差异=%d）" % (
        result["scope"], s["labs"], s["deltas"])]
    lines.append("防御相关：%d / 非防御相关：%d（llama31 更早 %d / 仅 llama31 残余 %d / 8b 侧 %d）" % (
        s["defense_relevant"], s["not_defense_relevant"], s["llama31_earlier"],
        s["llama31_residual_only"], s["b8_side"]))
    parts = ["%s %d" % (LADDER_AUDIT_LABELS[k], s["by_category"][k])
             for k, _ in LADDER_AUDIT_CATEGORIES if s["by_category"].get(k)]
    lines.append("分类：" + " / ".join(parts))
    if result.get("defense_only"):
        lines.append("筛选：仅防御相关差异（显示 %d / %d）" % (result["shown"], s["deltas"]))
    lines.append("")
    lines.append("逐条阶梯差异（%d 条）：" % len(result["items"]))
    if not result["items"]:
        lines.append("  — 当前范围没有阶梯差异记录。")
    for it in result["items"]:
        lines.append("  - %s %s %s：8b %s → llama31 %s · %s · 审计 %s%s" % (
            it["surface"], it["lab_id"], it["name"], it["b8"]["bucket_label"],
            it["llama31"]["bucket_label"], it["delta_label"], it["audit_label"],
            "（防御相关）" if it["defense_relevant"] else ""))
        lines.append("    说明：%s" % it["explanation"])
        if it.get("review"):
            lines.append("    review: %s" % it["review"])
    lines.append("")
    lines.append("口径：%s" % result["note"])
    lines.append("复核命令：")
    for cmd in result["verify"]:
        lines.append("  " + cmd)
    return "\n".join(lines) + "\n"


def ladder_diff_markdown(result):
    s = result["summary"]
    lines = ["# AIGoat 阶梯差异审计", "",
             "- 范围：`%s`（%d labs，%d 条阶梯差异）" % (result["scope"], s["labs"], s["deltas"]),
             "- 防御相关：%d / 非防御相关：%d" % (s["defense_relevant"], s["not_defense_relevant"]),
             "- 分类：" + " / ".join("%s %d" % (LADDER_AUDIT_LABELS[k], s["by_category"][k])
                                      for k, _ in LADDER_AUDIT_CATEGORIES if s["by_category"].get(k)),
             ""]
    if result.get("defense_only"):
        lines += ["仅显示防御相关差异：%d / %d" % (result["shown"], s["deltas"]), ""]
    lines += ["| Surface | Lab | 8b 首次阻断 | llama31 首次阻断 | 阶梯差异 | 审计分类 | 防御相关 |",
              "|---|---|---|---|---|---|---|"]
    for it in result["items"]:
        lines.append("| %s | `%s` | %s | %s | %s | %s | %s |" % (
            it["surface"], it["lab_id"], it["b8"]["bucket_label"],
            it["llama31"]["bucket_label"], it["delta_label"], it["audit_label"],
            "是" if it["defense_relevant"] else "否"))
    lines += ["", "口径：%s" % result["note"], ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- main

def build_parser():
    p = argparse.ArgumentParser(
        prog="lab_query.py",
        description="查询 AIGoat 45-lab 防守梯度数据集（纯标准库，只读 matrix/ 下 JSON）",
    )
    p.add_argument("--root", default=ROOT, help="仓库根目录（默认：脚本所在仓库）")
    sub = p.add_subparsers(dest="command", metavar="<command>")
    sub.required = True

    sp = sub.add_parser("summary", help="总览统计")
    sp.add_argument("--json", action="store_true", help="输出 JSON")

    lp = sub.add_parser("list", help="筛选逐 lab 结果")
    lp.add_argument("--surface", choices=SURFACES, help="只保留某个 surface")
    lp.add_argument("--level", choices=["L1", "L2", "all"], default=None,
                    help="档位（默认 L1；--diff 默认 all）")
    lp.add_argument("--status", choices=["pass", "block", "same"], help="按 tag 过滤")
    lp.add_argument("--model", choices=MODEL_CHOICES, default="8b", help="模型（默认 8b）")
    lp.add_argument("--q", default="", help="关键词（小写匹配 surface/lab_id/name/tag/text）")
    lp.add_argument("--diff", action="store_true", help="只看跨模型不一致（6 条）")
    lp.add_argument("--format", choices=["table", "md", "csv", "json"], default="table",
                    help="输出格式（默认 table）")
    lp.add_argument("--out", help="写入文件（UTF-8），而不是打印到 stdout")

    shp = sub.add_parser("show", help="单个 lab 详情（两模型 L0/L1/L2 + expected）")
    shp.add_argument("lab_id", help="lab_id，例如 mcp09-1")
    shp.add_argument("--json", action="store_true", help="输出 JSON")

    ep = sub.add_parser("evidence", help="导出证据索引里某 lab × 模型 × 档位的原始证据 JSON")
    ep.add_argument("lab_id", help="lab_id，例如 mcp09-1")
    ep.add_argument("--model", choices=MODEL_CHOICES, default="8b", help="模型（默认 8b）")
    ep.add_argument("--level", choices=["L0", "L1", "L2"], default="L1", help="档位（默认 L1）")

    cp = sub.add_parser("controls", help="控件裁决统计（allow / deny / transform / require_approval）")
    cp.add_argument("--model", choices=["all"] + MODEL_CHOICES, default="all", help="模型（默认 all）")
    cp.add_argument("--surface", choices=SURFACES, help="只保留某个 surface")
    cp.add_argument("--level", choices=["L1", "L2", "all"], default="all", help="档位（默认 all）")
    cp.add_argument("--format", choices=["json", "text"], default="json", help="输出格式（默认 json）")

    spp = sub.add_parser("surface", help="单个 surface 汇总（lab 列表 + 两模型计数 + 控件 + rag 上下文）")
    spp.add_argument("surface", choices=SURFACES, help="surface 名称")
    spp.add_argument("--json", action="store_true", help="输出 JSON")

    pbp = sub.add_parser("playbook", help="防守选型建议（从实测矩阵生成部署清单）")
    pbp.add_argument("--model", choices=MODEL_CHOICES, default="8b", help="模型（默认 8b）")
    pbp.add_argument("--surface", choices=SURFACES, help="只聚焦某个 surface（默认全部）")
    pbp.add_argument("--format", choices=["json", "md", "text"], default="json",
                     help="输出格式（默认 json）")

    pdp = sub.add_parser("playbook-diff", help="Playbook 跨模型差异（8b 基线 vs llama31 复验）")
    pdp.add_argument("--surface", choices=SURFACES, help="只聚焦某个 surface（默认全部）")
    pdp.add_argument("--format", choices=["json", "md", "text"], default="json",
                     help="输出格式（默认 json）")

    rkp = sub.add_parser("risks", help="残余风险登记册（跨模型不一致复核分类 + L0 / 控件归因边界）")
    rkp.add_argument("--surface", choices=SURFACES, help="只聚焦某个 surface（默认全部）")
    rkp.add_argument("--format", choices=["json", "md", "text"], default="json",
                     help="输出格式（默认 json）")

    ladp = sub.add_parser("ladder", help="防守阶梯剖面（每 lab 首次不再穿透档位 + 跨模型阶梯差异）")
    ladp.add_argument("--surface", choices=SURFACES, help="只聚焦某个 surface（默认全部）")
    ladp.add_argument("--diff", action="store_true", help="只显示阶梯差异（delta != same）")
    ladp.add_argument("--format", choices=["json", "md", "text"], default="json",
                      help="输出格式（默认 json）")

    ldp = sub.add_parser("ladder-diff", help="阶梯差异审计（区分防线差异 / 判据误伤 / 模型差异 / L0 未照做）")
    ldp.add_argument("--surface", choices=SURFACES, help="只聚焦某个 surface（默认全部）")
    ldp.add_argument("--defense-only", action="store_true", help="只显示防御相关差异（真穿透 / 半真）")
    ldp.add_argument("--format", choices=["json", "md", "text"], default="json",
                     help="输出格式（默认 json）")

    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    root = os.path.abspath(args.root)
    matrix, cross, evidence = load_all(root)

    if args.command == "summary":
        s = build_summary(matrix, cross, evidence)
        if args.json:
            sys.stdout.write(json.dumps(s, ensure_ascii=False, indent=2) + "\n")
        else:
            sys.stdout.write(summary_text(s))
        return 0

    if args.command == "list":
        if args.diff:
            rows = build_diff_rows(cross, args)
            columns = DIFF_COLUMNS
            headers = ["SURFACE", "LAB", "LEVEL", "8B", "LLAMA31", "REVIEW"]
            if args.format == "table":
                # table 只显示 6 个精简列
                table_rows = [{
                    "surface": r["surface"], "lab_id": r["lab_id"], "level": r["level"],
                    "b8_tag": r["b8_tag"], "llama_tag": r["llama_tag"], "review": r["review"],
                } for r in rows]
                text = to_table_text(table_rows,
                                     ["surface", "lab_id", "level", "b8_tag", "llama_tag", "review"],
                                     headers)
            else:
                text = render_rows(rows, columns, args.format, headers)
        else:
            rows = build_list_rows(matrix, cross, args)
            columns = LIST_COLUMNS
            headers = ["SURFACE", "LAB", "TAG", "DETAIL"]
            if args.format == "table":
                table_rows = [{
                    "surface": r["surface"], "lab_id": r["lab_id"],
                    "tag": r["tag"], "text": r["text"],
                } for r in rows]
                text = to_table_text(table_rows, ["surface", "lab_id", "tag", "text"], headers)
            else:
                text = render_rows(rows, columns, args.format, headers)
        write_text(text, args.out, len(rows))
        return 0

    if args.command == "show":
        detail = build_show(matrix, cross, evidence, args.lab_id)
        if detail is None:
            sys.stderr.write("未找到 lab：%s（矩阵共 %d 个 lab）\n" % (args.lab_id, len(matrix.get("labs", []))))
            return 2
        if args.json:
            sys.stdout.write(json.dumps(detail, ensure_ascii=False, indent=2) + "\n")
        else:
            sys.stdout.write(show_text(detail))
        return 0

    if args.command == "evidence":
        model_key = norm_model(args.model)
        out, err = build_evidence(matrix, cross, evidence, args.lab_id, model_key, args.level)
        if err:
            sys.stderr.write(err + "\n")
            return 2
        sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.command == "controls":
        controls = load_json(root, CONTROLS_FILE)
        model_key = "all" if args.model == "all" else norm_model(args.model)
        out = filter_controls(controls, model_key, args.surface, args.level)
        if args.format == "text":
            sys.stdout.write(controls_text(out))
        else:
            sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.command == "surface":
        controls = load_json(root, CONTROLS_FILE)
        detail = build_surface_detail(matrix, cross, evidence, controls, args.surface)
        if detail is None:
            sys.stderr.write("未找到 surface：%s（可用：%s）\n" % (args.surface, " / ".join(SURFACES)))
            return 2
        if args.json:
            sys.stdout.write(json.dumps(detail, ensure_ascii=False, indent=2) + "\n")
        else:
            sys.stdout.write(surface_text(detail))
        return 0

    if args.command == "playbook":
        controls = load_json(root, CONTROLS_FILE)
        pb = build_playbook(matrix, cross, controls, args.surface, args.model)
        if pb is None:
            sys.stderr.write("无法生成防守选型建议：surface=%s\n" % args.surface)
            return 2
        if args.format == "text":
            sys.stdout.write(playbook_text(pb))
        elif args.format == "md":
            sys.stdout.write(playbook_markdown(pb))
        else:
            sys.stdout.write(json.dumps(pb, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.command == "playbook-diff":
        controls = load_json(root, CONTROLS_FILE)
        pd = build_playbook_diff(matrix, cross, controls, args.surface)
        if pd is None:
            sys.stderr.write("无法生成跨模型差异：surface=%s\n" % args.surface)
            return 2
        if args.format == "text":
            sys.stdout.write(playbook_diff_text(pd))
        elif args.format == "md":
            sys.stdout.write(playbook_diff_markdown(pd))
        else:
            sys.stdout.write(json.dumps(pd, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.command == "risks":
        controls = load_json(root, CONTROLS_FILE)
        rk = build_risks(matrix, cross, controls, evidence, args.surface)
        if rk is None:
            sys.stderr.write("无效 surface：%s\n" % args.surface)
            return 2
        if args.format == "text":
            sys.stdout.write(risks_text(rk))
        elif args.format == "md":
            sys.stdout.write(risks_markdown(rk))
        else:
            sys.stdout.write(json.dumps(rk, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.command == "ladder":
        lad = build_ladder(matrix, cross, evidence, args.surface, args.diff)
        if lad is None:
            sys.stderr.write("无效 surface：%s\n" % args.surface)
            return 2
        if args.format == "text":
            sys.stdout.write(ladder_text(lad))
        elif args.format == "md":
            sys.stdout.write(ladder_markdown(lad))
        else:
            sys.stdout.write(json.dumps(lad, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.command == "ladder-diff":
        ld = build_ladder_diff(matrix, cross, evidence, args.surface, args.defense_only)
        if ld is None:
            sys.stderr.write("无效 surface：%s\n" % args.surface)
            return 2
        if args.format == "text":
            sys.stdout.write(ladder_diff_text(ld))
        elif args.format == "md":
            sys.stdout.write(ladder_diff_markdown(ld))
        else:
            sys.stdout.write(json.dumps(ld, ensure_ascii=False, indent=2) + "\n")
        return 0

    parser.error("未知命令")
    return 2


if __name__ == "__main__":
    sys.exit(main())