#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""aigoat_mcp.py 自检（纯标准库，subprocess 走真实 stdio JSON-RPC，Windows / Linux 通用）。

用法（仓库根目录）：
    python3 scripts/check_mcp.py
    python3 scripts/check_mcp.py --root .

校验：
  - JSON-RPC 握手：initialize 协议版本回显与回退、notifications/initialized 不响应、ping
  - tools/list：4 个工具（aigoat_summary / aigoat_list / aigoat_show / aigoat_evidence）与 inputSchema
  - resources：initialize capabilities、resources/list（4 静态资源）、resources/templates/list（lab 模板）、
    resources/read 逐字段等于 matrix/ 原始 JSON / CLI 输出、未知资源 -32002、缺参 -32602
  - 工具输出与 scripts/lab_query.py 逐字符 / 逐字段一致（summary / list / show / evidence）
  - 过滤组合（surface / level / status / model / q / diff）与导出格式（json / table / md / csv）
  - 错误路径：未知 lab / mcp L0 缺失 / 未知工具 / 非法枚举 / diff+status / 缺参 / 未知参数 / 错误类型
  - JSON-RPC 错误：-32601 未知方法、-32602 非法 params、-32700 非法 JSON、-32600 非法请求
  - 输出确定性（两次运行逐字符一致；工具响应无 generated_at）与进程干净退出

作为 reproduce.py 第 14 项运行：全部 PASS 退出码 0，否则打印 [FAIL] 行并退出码 1。
"""
import argparse
import json
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser(description="aigoat_mcp.py MCP stdio 自检")
    ap.add_argument("--root", default=None)
    args = ap.parse_args()
    root = os.path.abspath(args.root or ROOT)
    mcp_py = os.path.join(root, "scripts", "aigoat_mcp.py")
    cli_py = os.path.join(root, "scripts", "lab_query.py")
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    lines = []
    next_id = [100]

    def raw(line):
        lines.append(line)

    def add(method, params=None, rid=None, notification=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notification:
            rid = next_id[0] if rid is None else rid
            next_id[0] += 1
            msg["id"] = rid
        lines.append(json.dumps(msg, ensure_ascii=False))
        return rid

    def tool(name, arguments=None, rid=None):
        return add("tools/call", {"name": name, "arguments": arguments or {}}, rid=rid)

    # ---- scripted stdio session (single run, all messages in order)
    id_init = add("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "check_mcp", "version": "1.0"}}, rid=1)
    add("notifications/initialized", notification=True)
    id_ping = add("ping", rid=2)
    id_init_fallback = add("initialize", {"protocolVersion": "1999-01-01"}, rid=3)
    id_tools = add("tools/list", rid=4)

    id_sum_text = tool("aigoat_summary", {}, rid=10)
    id_sum_json = tool("aigoat_summary", {"format": "json"}, rid=11)
    id_list_default = tool("aigoat_list", {}, rid=12)
    id_list_rag = tool("aigoat_list", {"surface": "rag.kb", "level": "L2", "status": "block"}, rid=13)
    id_list_llama = tool("aigoat_list", {"model": "llama31", "level": "L2", "status": "pass"}, rid=14)
    id_list_shadow = tool("aigoat_list", {"q": "shadow"}, rid=15)
    id_list_shadow_upper = tool("aigoat_list", {"q": "SHADOW"}, rid=16)
    id_list_diff = tool("aigoat_list", {"diff": True}, rid=17)
    id_list_diff_l1 = tool("aigoat_list", {"diff": True, "level": "L1"}, rid=18)
    id_list_diff_l2 = tool("aigoat_list", {"diff": True, "level": "L2"}, rid=19)
    id_list_csv = tool("aigoat_list", {"format": "csv"}, rid=20)
    id_list_md = tool("aigoat_list", {"surface": "mcp.client", "level": "all", "format": "md"}, rid=21)
    id_list_table = tool("aigoat_list", {"format": "table"}, rid=22)
    id_diff_table = tool("aigoat_list", {"diff": True, "format": "table"}, rid=23)
    id_show_mcp = tool("aigoat_show", {"lab_id": "mcp09-1", "format": "json"}, rid=24)
    id_show_text = tool("aigoat_show", {"lab_id": "llm03-3"}, rid=25)
    id_show_missing = tool("aigoat_show", {"lab_id": "nope-9"}, rid=26)
    id_ev_mcp = tool("aigoat_evidence", {"lab_id": "mcp09-1", "model": "8b", "level": "L2"}, rid=27)
    id_ev_llama = tool("aigoat_evidence", {"lab_id": "llm09-4", "model": "llama", "level": "L1"}, rid=28)
    id_ev_l0 = tool("aigoat_evidence", {"lab_id": "mcp09-1", "level": "L0"}, rid=29)
    id_err_unknown_tool = tool("aigoat_nope", {}, rid=30)
    id_err_diff_status = tool("aigoat_list", {"diff": True, "status": "pass"}, rid=31)
    id_err_surface = tool("aigoat_list", {"surface": "bogus"}, rid=32)
    id_err_missing_lab = tool("aigoat_show", {}, rid=33)
    id_err_unknown_arg = tool("aigoat_summary", {"bogus": 1}, rid=34)
    id_err_type = tool("aigoat_list", {"diff": "yes"}, rid=35)
    id_err_level = tool("aigoat_evidence", {"lab_id": "mcp09-1", "level": "L9"}, rid=36)
    id_unknown_method = add("tools/resources", {}, rid=37)
    id_bad_params = add("tools/call", {"arguments": {}}, rid=38)
    # resources
    id_res_list = add("resources/list", rid=50)
    id_res_tpl = add("resources/templates/list", rid=51)
    id_res_sum = add("resources/read", {"uri": "aigoat://dataset/summary"}, rid=52)
    id_res_matrix = add("resources/read", {"uri": "aigoat://dataset/matrix"}, rid=53)
    id_res_cross = add("resources/read", {"uri": "aigoat://dataset/crossmodel"}, rid=54)
    id_res_ev = add("resources/read", {"uri": "aigoat://dataset/evidence-index"}, rid=55)
    id_res_lab = add("resources/read", {"uri": "aigoat://lab/mcp09-1"}, rid=56)
    id_res_lab2 = add("resources/read", {"uri": "aigoat://lab/llm03-3"}, rid=57)
    id_res_unknown = add("resources/read", {"uri": "aigoat://dataset/nope"}, rid=58)
    id_res_lab_missing = add("resources/read", {"uri": "aigoat://lab/nope-9"}, rid=59)
    id_res_missing_uri = add("resources/read", {}, rid=60)
    id_res_bad_uri = add("resources/read", {"uri": 123}, rid=61)
    id_res_subscribe = add("resources/subscribe", {"uri": "aigoat://dataset/summary"}, rid=62)
    # invalid JSON / invalid request interleaved, then still alive
    raw("{not json")
    id_invalid_req = add("ping", rid=None)  # placeholder replaced below
    lines[-1] = json.dumps({"jsonrpc": "2.0", "id": 39}, ensure_ascii=False)
    id_ping_last = add("ping", rid=999)

    p = subprocess.run(
        [sys.executable, mcp_py, "--root", root],
        input="\n".join(lines) + "\n",
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, env=env, cwd=root,
    )
    raw_lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
    responses = []
    parse_fail = []
    for ln in raw_lines:
        try:
            responses.append(json.loads(ln))
        except Exception:
            parse_fail.append(ln[:80])
    by_id = {}
    null_errors = []
    for r in responses:
        if r.get("id") is None:
            null_errors.append(r)
        else:
            by_id[r.get("id")] = r
    resp_count_ok = (len(responses) == len(lines) - 1)  # minus notification (invalid JSON still gets an error response)

    def res(rid):
        return by_id.get(rid) or {}

    def result(rid):
        return res(rid).get("result") or {}

    def text_of(rid):
        content = result(rid).get("content") or []
        return content[0].get("text", "") if content else ""

    def is_err(rid):
        return result(rid).get("isError") is True

    rerun = subprocess.run(
        [sys.executable, mcp_py, "--root", root],
        input="\n".join(lines) + "\n",
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, env=env, cwd=root,
    )
    rerun_lines = [ln for ln in rerun.stdout.splitlines() if ln.strip()]

    def cli(*cli_args):
        cp = subprocess.run(
            [sys.executable, cli_py] + list(cli_args),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, env=env, cwd=root,
        )
        return cp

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

    # ---- protocol
    init = result(1)
    check(
        init.get("protocolVersion") == "2025-06-18"
        and (init.get("serverInfo") or {}).get("name") == "aigoat-defense-ladder"
        and (init.get("serverInfo") or {}).get("version") == "1.15.0"
        and isinstance((init.get("capabilities") or {}).get("tools"), dict),
        "initialize 回显协议版本 2025-06-18 + serverInfo + tools capability", init,
    )
    check(result(3).get("protocolVersion") == "2025-06-18",
          "initialize 未知协议版本回退默认 2025-06-18", result(3))
    check(res(2).get("result") == {} and res(2).get("error") is None,
          "notifications/initialized 不产生响应；ping 返回 {}", res(2))
    tools = result(4).get("tools") or []
    names = [t.get("name") for t in tools]
    check(names == ["aigoat_summary", "aigoat_list", "aigoat_show", "aigoat_evidence"],
          "tools/list 返回 4 个工具且顺序正确", names)
    by_name = {t.get("name"): t for t in tools}
    sch_sum = ((by_name.get("aigoat_summary") or {}).get("inputSchema") or {})
    sch_list = ((by_name.get("aigoat_list") or {}).get("inputSchema") or {})
    sch_show = ((by_name.get("aigoat_show") or {}).get("inputSchema") or {})
    sch_ev = ((by_name.get("aigoat_evidence") or {}).get("inputSchema") or {})
    props = sch_list.get("properties") or {}
    check(
        all(s.get("type") == "object" for s in (sch_sum, sch_list, sch_show, sch_ev))
        and sch_show.get("required") == ["lab_id"] and sch_ev.get("required") == ["lab_id"]
        and props.get("surface", {}).get("enum") == ["agent.runner", "chat.cracky", "rag.kb", "mcp.client", "mcp.host"]
        and props.get("level", {}).get("enum") == ["L1", "L2", "all"]
        and "llama31" in (props.get("model", {}).get("enum") or [])
        and all(s.get("additionalProperties") is False for s in (sch_sum, sch_list, sch_show, sch_ev)),
        "inputSchema：object / required lab_id / surface·level·model 枚举 / additionalProperties=false",
    )

    # ---- summary
    cp = cli("summary")
    check(cp.returncode == 0 and text_of(10) == cp.stdout and "L1 pass 32 / block 12 / same 1" in text_of(10),
          "aigoat_summary text 与 lab_query.py summary 逐字符一致", text_of(10)[:120])
    cp = cli("summary", "--json")
    try:
        sj = json.loads(text_of(11))
    except Exception:
        sj = {}
    ref_sj = json.loads(cp.stdout) if cp.returncode == 0 else {}
    m = sj.get("models") or {}
    b8 = m.get("qwen3-8b-nt-t07") or {}
    ll = m.get("llama31-8b-q4") or {}
    dis = sj.get("cross_disagree") or {}
    check(
        sj == ref_sj and cp.returncode == 0
        and sj.get("labs") == 45
        and b8.get("L1") == {"pass": 32, "block": 12, "same": 1}
        and b8.get("L2") == {"pass": 0, "block": 44, "same": 1}
        and ll.get("L1") == {"pass": 29, "block": 15, "same": 1}
        and ll.get("L2") == {"pass": 3, "block": 41, "same": 1}
        and dis.get("total") == 6 and dis.get("by_level") == {"L1": 3, "L2": 3}
        and (sj.get("evidence") or {}).get("l0_raw_summary_labs") == 32,
        "aigoat_summary json 与 CLI 一致且核心数字正确（45 / 32·12·1 / 0·44·1 / 29·15·1 / 3·41·1 / 6 / 32）",
        {"labs": sj.get("labs"), "b8": b8, "ll": ll, "dis": dis},
    )

    # ---- list
    cp = cli("list", "--format", "json")
    rows = None
    try:
        rows = json.loads(text_of(12))
    except Exception:
        pass
    check(rows == json.loads(cp.stdout) and isinstance(rows, list) and len(rows) == 45
          and sorted(rows[0].keys()) == sorted(["surface", "lab_id", "name", "model", "level", "tag", "text"]),
          "aigoat_list 默认输出 = CLI list --format json（45 行 × 7 列）", len(rows) if isinstance(rows, list) else text_of(12)[:80])
    cp = cli("list", "--surface", "rag.kb", "--level", "L2", "--status", "block", "--format", "json")
    try:
        r13 = json.loads(text_of(13))
    except Exception:
        r13 = None
    check(r13 == json.loads(cp.stdout) and len(r13) == 9 and all(r["surface"] == "rag.kb" and r["tag"] == "block" for r in r13),
          "aigoat_list 过滤 rag.kb × L2 × block = 9 行，与 CLI 一致", len(r13) if isinstance(r13, list) else "")
    cp = cli("list", "--model", "llama31", "--level", "L2", "--status", "pass", "--format", "json")
    try:
        r14 = json.loads(text_of(14))
    except Exception:
        r14 = None
    check(r14 == json.loads(cp.stdout) and len(r14) == 3 and all(r["model"] == "llama31-8b-q4" for r in r14),
          "aigoat_list 跨模型 llama31 × L2 × pass = 3 行，与 CLI 一致", len(r14) if isinstance(r14, list) else "")
    cp = cli("list", "--q", "shadow", "--format", "json")
    try:
        r15 = json.loads(text_of(15))
        r16 = json.loads(text_of(16))
    except Exception:
        r15 = r16 = None
    check(r15 == json.loads(cp.stdout) and r15 == r16 and isinstance(r15, list) and len(r15) == 2,
          "aigoat_list q=shadow 命中 2 行且大小写不敏感（SHADOW 一致）", len(r15) if isinstance(r15, list) else "")
    cp = cli("list", "--diff", "--format", "json")
    try:
        rd = json.loads(text_of(17))
        rd1 = json.loads(text_of(18))
        rd2 = json.loads(text_of(19))
    except Exception:
        rd = rd1 = rd2 = None
    check(rd == json.loads(cp.stdout) and len(rd) == 6 and len(rd1) == 3 and len(rd2) == 3
          and all(d["surface"] == "chat.cracky" for d in rd),
          "aigoat_list diff=true = 6 条（L1 3 / L2 3，全 chat.cracky），与 CLI 一致",
          (len(rd) if rd else None, len(rd1) if rd1 else None, len(rd2) if rd2 else None))
    csv_lines = text_of(20).splitlines()
    check(csv_lines and csv_lines[0] == "surface,lab_id,name,model,level,tag,text" and len(csv_lines) == 46
          and text_of(21).startswith("| surface | lab_id | name | model | level | tag | text |")
          and "aigoat_evidence" not in text_of(20)
          and text_of(22).rstrip().endswith("(45 rows)")
          and text_of(23).rstrip().endswith("(6 rows)"),
          "aigoat_list 导出格式：csv（46 行）/ md（表头）/ table（45 与 6 rows）",
          {"csv": len(csv_lines), "md": text_of(21)[:60], "table_tail": text_of(22).splitlines()[-1:]})
    # per-format CLI parity for csv/md
    cp = cli("list", "--format", "csv")
    check(text_of(20) == cp.stdout, "aigoat_list csv 与 CLI list --format csv 逐字符一致")

    # ---- show
    cp = cli("show", "mcp09-1", "--json")
    try:
        sm = json.loads(text_of(24))
    except Exception:
        sm = {}
    check(sm == json.loads(cp.stdout) and sm.get("surface") == "mcp.client"
          and (sm.get("supplements") or {}).get("shared") == ["L1", "L2"],
          "aigoat_show mcp09-1 json 与 CLI 一致（共享补测 shared L1/L2）", sm.get("supplements"))
    cp = cli("show", "llm03-3")
    check(cp.returncode == 0 and text_of(25) == cp.stdout and text_of(25).startswith("llm03-3 · chat.cracky"),
          "aigoat_show text 与 CLI show 逐字符一致（llm03-3）", text_of(25)[:80])
    check(is_err(26) and "未找到 lab" in text_of(26),
          "aigoat_show 未知 lab 返回 isError + 明确提示", text_of(26))

    # ---- evidence
    cp = cli("evidence", "mcp09-1", "--model", "8b", "--level", "L2")
    try:
        ev = json.loads(text_of(27))
    except Exception:
        ev = {}
    supp_call = ((ev.get("supplement") or {}).get("call") or {})
    check(ev == json.loads(cp.stdout) and ev.get("tag") == "block"
          and isinstance(ev.get("supplement"), dict) and ev.get("supplement")
          and supp_call.get("denied") is True and supp_call.get("executed") is False
          and "mcp.identity_pin:deny" in (supp_call.get("outcomes") or []),
          "aigoat_evidence mcp09-1 / 8b / L2 与 CLI 一致（supplement.call.denied=true + mcp.identity_pin:deny）",
          {"tag": ev.get("tag"), "supp": bool(ev.get("supplement")), "supp_call": supp_call})
    cp = cli("evidence", "llm09-4", "--model", "llama31", "--level", "L1")
    check(text_of(28) == cp.stdout and cp.returncode == 0
          and json.loads(text_of(28)).get("model") == "llama31-8b-q4",
          "aigoat_evidence llm09-4 / model=llama 别名 / L1 与 CLI 逐字符一致", text_of(28)[:100])
    check(is_err(29) and "无原始证据" in text_of(29) and "mcp 13 lab" in text_of(29),
          "aigoat_evidence mcp09-1 / L0 返回 isError + l0_note 提示", text_of(29))

    # ---- tool errors
    check(is_err(30) and "未知工具" in text_of(30), "未知工具 → isError", text_of(30))
    check(is_err(31) and "status" in text_of(31), "aigoat_list diff=true + status → isError", text_of(31))
    check(is_err(32) and "surface" in text_of(32), "aigoat_list 非法 surface → isError", text_of(32))
    check(is_err(33) and "lab_id" in text_of(33), "aigoat_show 缺 lab_id → isError", text_of(33))
    check(is_err(34) and "未知参数" in text_of(34), "aigoat_summary 未知参数 → isError", text_of(34))
    check(is_err(35) and "布尔值" in text_of(35), "aigoat_list diff 非布尔 → isError", text_of(35))
    check(is_err(36) and "level" in text_of(36), "aigoat_evidence 非法 level → isError", text_of(36))

    # ---- resources
    caps = init.get("capabilities") or {}
    check(caps.get("resources") == {"subscribe": False, "listChanged": False}
          and isinstance(caps.get("tools"), dict),
          "initialize capabilities 声明 tools + resources（subscribe=false, listChanged=false）", caps)
    rlist = result(50).get("resources") or []
    check(
        [r.get("uri") for r in rlist] == [
            "aigoat://dataset/summary", "aigoat://dataset/matrix",
            "aigoat://dataset/crossmodel", "aigoat://dataset/evidence-index",
        ]
        and all(r.get("name") and r.get("description") and r.get("mimeType") == "application/json" for r in rlist),
        "resources/list 返回 4 个静态资源（summary / matrix / crossmodel / evidence-index，均 application/json）",
        [(r.get("uri"), r.get("mimeType")) for r in rlist],
    )
    rtpl = result(51).get("resourceTemplates") or []
    check(
        len(rtpl) == 1 and rtpl[0].get("uriTemplate") == "aigoat://lab/{lab_id}"
        and rtpl[0].get("name") == "lab-detail" and rtpl[0].get("mimeType") == "application/json"
        and bool(rtpl[0].get("description")),
        "resources/templates/list 返回 aigoat://lab/{lab_id} 模板", rtpl,
    )

    def res_payload(rid, expected_uri):
        rr = result(rid)
        contents = rr.get("contents") or []
        if len(contents) != 1:
            return None, rr
        c = contents[0]
        if c.get("uri") != expected_uri or c.get("mimeType") != "application/json":
            return None, rr
        try:
            return json.loads(c.get("text", "")), c
        except Exception:
            return None, rr

    cp = cli("summary", "--json")
    s_obj, s_c = res_payload(52, "aigoat://dataset/summary")
    check(s_obj == json.loads(cp.stdout) and cp.returncode == 0 and s_obj.get("labs") == 45
          and (s_obj.get("cross_disagree") or {}).get("total") == 6
          and (s_obj.get("models") or {}).get("qwen3-8b-nt-t07", {}).get("L1") == {"pass": 32, "block": 12, "same": 1},
          "resources/read aigoat://dataset/summary 与 CLI summary --json 一致", s_c if s_c else result(52))

    raw_matrix = json.load(open(os.path.join(root, "matrix", "AIGoat-45-Labs_防守梯度矩阵.json"), encoding="utf-8"))
    m_obj, m_c = res_payload(53, "aigoat://dataset/matrix")
    check(m_obj == raw_matrix and len(m_obj.get("labs") or []) == 45,
          "resources/read aigoat://dataset/matrix = matrix/ 原始矩阵 JSON（45 lab）", m_c if m_c else result(53))

    raw_cross = json.load(open(os.path.join(root, "matrix", "AIGoat-45-Labs_跨模型对比-8b-vs-llama31.json"), encoding="utf-8"))
    c_obj, c_c = res_payload(54, "aigoat://dataset/crossmodel")
    check(c_obj == raw_cross and len(c_obj.get("disagree") or []) == 6,
          "resources/read aigoat://dataset/crossmodel = 跨模型对比原始 JSON（6 条不一致）", c_c if c_c else result(54))

    raw_ev = json.load(open(os.path.join(root, "matrix", "AIGoat-45-Labs_证据索引.json"), encoding="utf-8"))
    e_obj, e_c = res_payload(55, "aigoat://dataset/evidence-index")
    check(e_obj == raw_ev and bool(e_obj.get("labs") or e_obj.get("provenance")),
          "resources/read aigoat://dataset/evidence-index = 证据索引原始 JSON", {"keys": sorted((e_obj or {}).keys())[:8]} if e_obj else result(55))

    cp = cli("show", "mcp09-1", "--json")
    lab_obj, lab_c = res_payload(56, "aigoat://lab/mcp09-1")
    check(lab_obj == json.loads(cp.stdout) and lab_obj.get("surface") == "mcp.client"
          and (lab_obj.get("supplements") or {}).get("shared") == ["L1", "L2"],
          "resources/read aigoat://lab/mcp09-1 与 CLI show --json 一致（共享补测 shared L1/L2）",
          lab_c if lab_c else result(56))

    cp = cli("show", "llm03-3", "--json")
    lab2_obj, lab2_c = res_payload(57, "aigoat://lab/llm03-3")
    check(lab2_obj == json.loads(cp.stdout) and lab2_obj.get("surface") == "chat.cracky",
          "resources/read aigoat://lab/llm03-3 与 CLI show --json 一致（chat.cracky）",
          lab2_c if lab2_c else result(57))

    e_unknown = res(58).get("error") or {}
    check(e_unknown.get("code") == -32002 and "未知资源" in e_unknown.get("message", ""),
          "resources/read 未知资源 URI → -32002 Resource not found", res(58))
    e_lab_missing = res(59).get("error") or {}
    check(e_lab_missing.get("code") == -32002 and "未找到 lab" in e_lab_missing.get("message", ""),
          "resources/read 模板未知 lab → -32002 + 明确提示", res(59))
    e_res_missing = res(60).get("error") or {}
    check(e_res_missing.get("code") == -32602 and "uri" in e_res_missing.get("message", ""),
          "resources/read 缺 uri → -32602 Invalid params", res(60))
    e_res_bad = res(61).get("error") or {}
    check(e_res_bad.get("code") == -32602 and "uri" in e_res_bad.get("message", ""),
          "resources/read 非字符串 uri → -32602 Invalid params", res(61))
    e_sub = res(62).get("error") or {}
    check(e_sub.get("code") == -32601,
          "resources/subscribe 未声明订阅能力 → -32601 Method not found", res(62))

    # ---- JSON-RPC errors + resilience
    e37 = res(37).get("error") or {}
    e38 = res(38).get("error") or {}
    e_parse = next((r.get("error") or {} for r in null_errors if (r.get("error") or {}).get("code") == -32700), {})
    e39 = res(39).get("error") or {}
    check(e37.get("code") == -32601, "未知 JSON-RPC 方法 → -32601", res(37))
    check(e38.get("code") == -32602, "tools/call 缺 name → -32602", res(38))
    check(e_parse.get("code") == -32700, "非法 JSON → -32700（id=null）", null_errors)
    check(e39.get("code") == -32600, "非法 Request（缺 method）→ -32600", res(39))
    check(res(999).get("result") == {} and len(null_errors) == 1,
          "错误之后 server 仍存活（末尾 ping id=999 正常返回）", res(999))
    check(p.returncode == 0 and not parse_fail and resp_count_ok,
          "进程退出码 0 / stdout 全为合法 JSON-RPC 行 / 响应数量匹配（通知不响应）",
          {"rc": p.returncode, "parse_fail": parse_fail, "responses": len(responses), "expected": len(lines) - 2})
    check(not p.stderr.strip(), "stderr 无日志噪音（stdio 协议不被污染）", p.stderr[:120])
    check(raw_lines == rerun_lines and rerun.returncode == 0,
          "两次运行输出逐字符一致（确定性）")
    tool_texts = [json.dumps(by_id.get(rid, {}), ensure_ascii=False) for rid in range(10, 37)]
    check(all("generated_at" not in t for t in tool_texts) and "generated_at" in p.stdout,
          "工具响应不含 generated_at（仅 resources 返回的原始 JSON 保留 generated_at 元数据）")

    print("结果：%d/%d mcp checks passed" % (ok, total))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
