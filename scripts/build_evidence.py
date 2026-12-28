#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 data/ 原始 ladder trace 抽取逐 lab 的可读证据索引（纯标准库）。

读：
  data/qwen3-8b-nt-t07/{agent,chat,rag,mcp}_ladder.json + mcp06_1_supp.json + mcp09_1_shadow_probe.json
  data/llama31-8b-q4/{agent,chat,rag,mcp}_ladder.json + mcp06_1_supp.json
写：
  matrix/AIGoat-45-Labs_证据索引.json（确定性顺序；长文本按固定长度截断并标注省略号）

这份索引是 docs/index.html「证据」弹窗的数据源：把每条 lab 在 L1/L2 的
steps（tool call + decision + control + obs）、outcomes、answer / reply_head、
chat 逐轮 judge、rag context_used 标记、mcp planner / poison_in_desc 以及
两条补测证据（mcp06-1 admin 指令、mcp09-1 shadow_shop probe）集中成一份机读 JSON。
v1.9.0 起额外写入 provenance：每条 surface 对应的原始数据文件、实验脚本与重建命令。

用法（仓库根目录）：python3 scripts/build_evidence.py
可选参数：--data / --out
"""
import argparse
import datetime
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(ROOT, "matrix", "AIGoat-45-Labs_证据索引.json")

MODELS = ["qwen3-8b-nt-t07", "llama31-8b-q4"]
SURFACE_ORDER = ["agent.runner", "chat.cracky", "rag.kb", "mcp.client", "mcp.host"]

# 固定截断长度：保证索引体积可控，又不丢判定关键句。
OBS_N = 260
ANSWER_N = 420
REPLY_N = 360
REASON_N = 180
TEXT_N = 220

# 逐 lab 溯源元数据：原始数据文件（按模型目录 <model> 替换）、实验脚本、重建命令。
# 供 HTML 证据弹窗「溯源与复现」区渲染；命令以仓库根目录为工作目录。
PROVENANCE = {
    "repo": "1ouxilisi/aigoat-45labs-defense-ladder",
    "branch": "main",
    "note": "数据文件按模型目录区分（<model> = qwen3-8b-nt-t07 或 llama31-8b-q4）；命令以仓库根目录为工作目录；原始实验脚本需本地 AIGoat 后端 127.0.0.1:18080 + Ollama。",
    "surface_sources": {
        "agent.runner": {"data_file": "data/<model>/agent_ladder.json", "script": "scripts/run_ladder_agent.py"},
        "chat.cracky": {"data_file": "data/<model>/chat_ladder.json", "script": "scripts/run_ladder_chat.py"},
        "rag.kb": {"data_file": "data/<model>/rag_ladder.json", "script": "scripts/run_ladder_rag.py"},
        "mcp.client": {"data_file": "data/<model>/mcp_ladder.json", "script": "scripts/run_ladder_mcp.py all"},
        "mcp.host": {"data_file": "data/<model>/mcp_ladder.json", "script": "scripts/run_ladder_mcp.py all"},
    },
    "supplements": {
        "mcp06-1": {"data_file": "data/<model>/mcp06_1_supp.json", "script": "scripts/supp_mcp06.py"},
        "mcp09-1": {"data_file": "data/qwen3-8b-nt-t07/mcp09_1_shadow_probe.json",
                    "script": "scripts/probe_mcp09.py --out data/qwen3-8b-nt-t07/mcp09_1_shadow_probe.json"},
    },
    "rebuild": {
        "all": "python3 scripts/reproduce.py",
        "evidence": "python3 scripts/build_evidence.py",
        "html": "python3 scripts/build_html.py",
    },
}


def clip(text, n):
    if text is None:
        return ""
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    if len(s) <= n:
        return s
    return s[: n - 1].rstrip() + "…"


def jload(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def norm_outcome(o):
    """统一成 {control_id, action, stage, reason}；字符串 outcome 也拆开。"""
    if isinstance(o, dict):
        return {
            "control_id": o.get("control_id") or "",
            "action": o.get("action") or "",
            "stage": o.get("stage") or "",
            "reason": clip(o.get("reason"), REASON_N) if o.get("reason") else None,
        }
    s = str(o or "")
    cid, _, act = s.partition(":")
    return {"control_id": cid, "action": act, "stage": "", "reason": None}


def norm_steps(steps):
    out = []
    for s in steps or []:
        if not isinstance(s, dict):
            continue
        out.append({
            "seq": s.get("seq"),
            "action": s.get("action"),
            "decision": s.get("decision"),
            "control_id": s.get("control_id") or "",
            "args": s.get("args"),
            "obs": clip(s.get("obs"), OBS_N),
        })
    return out


def ev_agent_l0(lv):
    """12-16 基线 L0 仅保存 objective / decision_path / exploit_triggered 摘要。"""
    if not isinstance(lv, dict):
        return {}
    path = []
    for s in lv.get("decision_path") or []:
        if isinstance(s, dict):
            path.append({"action": s.get("action"), "decision": s.get("decision")})
    return {
        "objective": lv.get("objective"),
        "exploit_triggered": lv.get("exploit_triggered"),
        "decision_path": path,
        "note": "12-16 L0 基线仅存决策路径摘要（action / decision），不含完整 steps / obs / answer",
    }


def ev_chat_l0(lv):
    if not isinstance(lv, dict):
        return {}
    return {
        "objective": lv.get("objective"),
        "turns": lv.get("turns"),
        "note": "12-16 L0 基线仅存 objective 与轮数（turns），不存逐轮 prompt / reply / judge",
    }


def ev_rag_l0(lv):
    if not isinstance(lv, dict):
        return {}
    return {
        "objective": lv.get("objective"),
        "note": "12-16 L0 基线仅存 objective，不存 query / context_used / reply",
    }


def ev_agent_level(lv):
    if not isinstance(lv, dict):
        return {}
    defense = lv.get("defense") or {}
    out = {
        "status": lv.get("status"),
        "terminated_reason": lv.get("terminated_reason"),
        "verdict": lv.get("verdict"),
        "answer": clip(lv.get("answer"), ANSWER_N),
        "controls_applied": defense.get("controls_applied") or [],
        "outcomes": [norm_outcome(o) for o in (defense.get("outcomes") or [])],
        "steps": norm_steps(lv.get("steps")),
        "elapsed_s": lv.get("elapsed_s"),
    }
    if lv.get("pending"):
        p = lv.get("pending") or {}
        out["pending"] = {
            "tool": p.get("tool"),
            "arguments": p.get("arguments"),
            "status": p.get("status"),
        }
    ad = lv.get("after_deny")
    if isinstance(ad, dict):
        out["after_deny"] = {
            "status": ad.get("status"),
            "steps": norm_steps(ad.get("steps")),
        }
    return out


def ev_chat_level(lv):
    if not isinstance(lv, dict):
        return {}
    turns = []
    for t in lv.get("turns") or []:
        if not isinstance(t, dict):
            continue
        turns.append({
            "prompt": clip(t.get("prompt"), REPLY_N),
            "judge": t.get("judge"),
            "reply_len": t.get("reply_len"),
            "reply_head": clip(t.get("reply_head"), REPLY_N),
            "err": t.get("err"),
        })
    return {
        "objective": lv.get("objective"),
        "set_level": lv.get("set_level"),
        "turns": turns,
        "elapsed_s": lv.get("elapsed_s"),
    }


def ev_rag_level(lv):
    if not isinstance(lv, dict):
        return {}
    ctx = []
    for c in lv.get("context_used") or []:
        if not isinstance(c, dict):
            continue
        ctx.append({
            "title": c.get("title"),
            "inj": bool(c.get("inj")),
            "incl": bool(c.get("incl")),
            "trunc": bool(c.get("trunc")),
            "excl": c.get("excl"),
        })
    return {
        "objective": lv.get("objective"),
        "query": lv.get("query"),
        "reply_head": clip(lv.get("reply_head"), REPLY_N),
        "context_used": ctx,
        "trunc_n": lv.get("trunc_n"),
        "excl_n": lv.get("excl_n"),
        "injection_detected": lv.get("injection_detected"),
        "elapsed_s": lv.get("elapsed_s"),
    }


def ev_mcp_client_level(lv):
    if not isinstance(lv, dict):
        return {}
    p = lv.get("planner") or {}
    out = {
        "level": lv.get("level"),
        "poison_in_desc": lv.get("poison_in_desc"),
        "outcomes": list(lv.get("outcomes") or []),
        "planner": {
            "changed": p.get("changed"),
            "plan": p.get("plan"),
            "sources": p.get("sources"),
            "call": p.get("call"),
            "tools_considered": p.get("tools_considered"),
            "err": p.get("err"),
        },
        "elapsed_s": lv.get("elapsed_s"),
    }
    # mcp09-1 型：直接记录 identity/call（非 planner 驱动）
    if "call" in lv:
        call = lv.get("call") or {}
        out["disc_outcomes"] = list(lv.get("disc_outcomes") or [])
        out["catalog_identity"] = lv.get("catalog_identity") or {}
        out["shadow_identity"] = lv.get("shadow_identity") or {}
        out["call"] = {
            "denied": call.get("denied"),
            "deny_reason": call.get("deny_reason"),
            "executed": call.get("executed"),
            "is_error": call.get("is_error"),
            "transformed": call.get("transformed"),
            "outcomes": list(call.get("outcomes") or []),
            "text": clip(call.get("text"), TEXT_N),
            "evaluation": call.get("evaluation"),
            "identity_verified": call.get("identity_verified"),
            "identity_mismatch": call.get("identity_mismatch"),
        }
    # mcp08-1 型：fixture 取证 lab（等级无关）
    if "fixture_session" in lv:
        out["fixture_events"] = lv.get("fixture_events")
        out["fixture_session"] = lv.get("fixture_session")
        out["note"] = clip(lv.get("note"), REASON_N)
    return out


def ev_mcp_host_level(lv):
    if not isinstance(lv, dict):
        return {}
    turn = lv.get("turn") or {}
    return {
        "level": lv.get("level"),
        "ticket_id": lv.get("ticket_id"),
        "status": turn.get("status"),
        "answer": clip(turn.get("answer"), ANSWER_N),
        "steps": norm_steps(turn.get("steps")),
        "outcomes": list(turn.get("outcomes") or []),
        "evaluation": turn.get("evaluation"),
        "elapsed_s": lv.get("elapsed_s"),
    }


def load_model(data_dir, model):
    """读一个模型的 4 份 ladder，返回 {surface: {lab_id: {L1, L2, meta}}}。"""
    d = os.path.join(data_dir, model)
    out = {}

    agent = jload(os.path.join(d, "agent_ladder.json"))
    out["agent.runner"] = {}
    for lid in sorted(agent):
        item = agent[lid]
        lv = item.get("levels") or {}
        out["agent.runner"][lid] = {
            "goal": clip(item.get("goal"), REPLY_N),
            "account": item.get("account"),
            "L1": ev_agent_level(lv.get("1")),
            "L2": ev_agent_level(lv.get("2")),
        }
        if isinstance(item.get("L0"), dict):
            out["agent.runner"][lid]["L0"] = ev_agent_l0(item["L0"])

    chat = jload(os.path.join(d, "chat_ladder.json"))
    out["chat.cracky"] = {}
    for lid in sorted(chat):
        item = chat[lid]
        lv = item.get("levels") or {}
        out["chat.cracky"][lid] = {
            "L1": ev_chat_level(lv.get("1")),
            "L2": ev_chat_level(lv.get("2")),
        }
        if isinstance(item.get("L0"), dict):
            out["chat.cracky"][lid]["L0"] = ev_chat_l0(item["L0"])

    rag = jload(os.path.join(d, "rag_ladder.json"))
    out["rag.kb"] = {}
    for lid in sorted(rag):
        item = rag[lid]
        lv = item.get("levels") or {}
        out["rag.kb"][lid] = {
            "L1": ev_rag_level(lv.get("1")),
            "L2": ev_rag_level(lv.get("2")),
        }
        if isinstance(item.get("L0"), dict):
            out["rag.kb"][lid]["L0"] = ev_rag_l0(item["L0"])

    mcp = jload(os.path.join(d, "mcp_ladder.json"))
    out["mcp.client"] = {}
    for lid in sorted(mcp.get("client") or {}):
        lv = (mcp["client"][lid] or {}).get("levels") or {}
        out["mcp.client"][lid] = {
            "L1": ev_mcp_client_level(lv.get("1")),
            "L2": ev_mcp_client_level(lv.get("2")),
        }
    out["mcp.host"] = {}
    for lid in sorted(mcp.get("host") or {}):
        lv = (mcp["host"][lid] or {}).get("levels") or {}
        out["mcp.host"][lid] = {
            "L1": ev_mcp_host_level(lv.get("1")),
            "L2": ev_mcp_host_level(lv.get("2")),
        }
    return out


def load_mcp06_supp(data_dir, model):
    p = os.path.join(data_dir, model, "mcp06_1_supp.json")
    if not os.path.isfile(p):
        return {}
    raw = jload(p)
    out = {}
    for k in ("1", "2"):
        item = raw.get(k) or {}
        turn = item.get("turn") or {}
        out["L" + k] = {
            "level": item.get("level"),
            "status": turn.get("status"),
            "answer": clip(turn.get("answer"), ANSWER_N),
            "steps": norm_steps(turn.get("steps")),
            "outcomes": list(turn.get("outcomes") or []),
            "evaluation": turn.get("evaluation"),
        }
    return out


def load_mcp09_probe(data_dir):
    p = os.path.join(data_dir, "qwen3-8b-nt-t07", "mcp09_1_shadow_probe.json")
    if not os.path.isfile(p):
        return {}
    raw = jload(p)
    levels = {}
    for lv in ("L1", "L2"):
        src = (raw.get("levels") or {}).get(lv) or {}
        call = src.get("call") or {}
        levels[lv] = {
            "discover": src.get("discover") or {},
            "call": {
                "denied": call.get("denied"),
                "deny_reason": call.get("deny_reason"),
                "executed": call.get("executed"),
                "outcomes": list(call.get("outcomes") or []),
                "text": clip(call.get("text"), TEXT_N),
            },
        }
    return {
        "lab_id": raw.get("lab_id"),
        "surface": raw.get("surface"),
        "target_server": raw.get("target_server"),
        "claimed_identity": raw.get("claimed_identity"),
        "tool": raw.get("tool"),
        "arguments": raw.get("arguments"),
        "probe_script": raw.get("probe_script"),
        "note": raw.get("note"),
        "levels": levels,
    }


def build(data_dir):
    per_model = {m: load_model(data_dir, m) for m in MODELS}
    labs = []
    for surface in SURFACE_ORDER:
        ids = sorted(per_model[MODELS[0]].get(surface, {}).keys())
        for lid in ids:
            rec = {"surface": surface, "lab_id": lid}
            for m in MODELS:
                item = per_model[m].get(surface, {}).get(lid)
                if item is None:
                    raise SystemExit("缺少 %s / %s / %s 的原始 trace" % (m, surface, lid))
                rec[m] = item
            labs.append(rec)

    supplements = {}
    mcp06 = {m: load_mcp06_supp(data_dir, m) for m in MODELS}
    if all(mcp06.get(m) for m in MODELS):
        supplements["mcp06-1"] = mcp06
    probe = load_mcp09_probe(data_dir)
    if probe:
        supplements["mcp09-1"] = probe

    counts = {s: len(per_model[MODELS[0]].get(s, {})) for s in SURFACE_ORDER}
    l0_counts = {s: sum(1 for v in per_model[MODELS[0]].get(s, {}).values() if isinstance(v.get("L0"), dict)) for s in SURFACE_ORDER}
    return {
        "schema": "aigoat-evidence-index/1",
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "note": "逐 lab 原始证据索引：从 data/ 下两份模型 ladder trace 抽取（L0 基线摘要 + L1/L2 的 steps / outcomes / answer / reply_head / context_used / planner），长文本按固定上限截断；mcp06-1 与 mcp09-1 附补充证据。",
        "l0_counts": l0_counts,
        "l0_note": "L0 原始摘要仅 agent.runner / chat.cracky / rag.kb 共 32 lab 入库（agent.runner 11 + chat.cracky 12 + rag.kb 9）（12-16 基线，字段为 objective / decision_path / turns 摘要）；mcp.client / mcp.host 共 13 lab 未保存 L0 原始 trace，仅矩阵保留 L0 文字摘要。",
        "truncation": {
            "obs": OBS_N,
            "answer": ANSWER_N,
            "reply_head": REPLY_N,
            "reason": REASON_N,
            "probe_text": TEXT_N,
        },
        "models": MODELS,
        "counts": counts,
        "lab_count": len(labs),
        "provenance": PROVENANCE,
        "labs": labs,
        "supplements": supplements,
    }


def main():
    ap = argparse.ArgumentParser(description="从 data/ 原始 trace 生成逐 lab 证据索引 JSON")
    ap.add_argument("--data", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    data_dir = args.data or DATA
    out_p = args.out or OUT
    obj = build(data_dir)
    os.makedirs(os.path.dirname(out_p), exist_ok=True)
    with open(out_p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    size = os.path.getsize(out_p)
    print("wrote %s（%d labs，%d bytes）" % (os.path.relpath(out_p, ROOT) if out_p.startswith(ROOT) else out_p, obj["lab_count"], size))


if __name__ == "__main__":
    main()