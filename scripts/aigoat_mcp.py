#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AIGoat 45-lab 防守梯度数据集 · MCP stdio server（纯标准库、零依赖、只读）。

把 matrix/ 下三份 JSON（防守梯度矩阵 / 跨模型对比 / 证据索引）以 MCP 工具形式暴露给 Agent，
适合接入 Claude Desktop、Cursor、Cline 或任意支持 stdio MCP 的客户端。

运行（仓库根目录）：
    python3 scripts/aigoat_mcp.py
    python3 scripts/aigoat_mcp.py --root /path/to/repo
    python3 scripts/aigoat_mcp.py --version

协议：JSON-RPC 2.0 over stdio，一行一条消息（newline-delimited）；
支持 MCP 方法：initialize / notifications/initialized / ping /
  tools/list / tools/call /
  resources/list / resources/templates/list / resources/read。
协议版本：2025-06-18（同时兼容 2025-03-26 / 2024-11-05，回显客户端版本）。

工具（4 个，均为只读）：
  aigoat_summary   总览统计（45 lab / 5 surface / 两模型 L1·L2 / 6 条跨模型不一致 / L0 覆盖）
  aigoat_list      筛选逐 lab 结果（surface / level / status / model / q / diff；table|md|csv|json）
  aigoat_show      单个 lab 详情（两模型 L0/L1/L2 + 官方 expected + 不一致 review + 补测清单）
  aigoat_evidence  某 lab × 模型 × 档位的原始证据 JSON（含 supplement 如存在）

资源（Resources，均为 application/json，只读）：
  aigoat://dataset/summary         总览统计（同 aigoat_summary format=json）
  aigoat://dataset/matrix          45 lab 防守梯度矩阵原始 JSON
  aigoat://dataset/crossmodel      8b vs llama31 跨模型对比原始 JSON
  aigoat://dataset/evidence-index  逐 lab × 模型 × 档位证据索引原始 JSON
  aigoat://lab/{lab_id}            单 lab 详情模板（同 aigoat_show format=json）

实现直接复用 scripts/lab_query.py 的查询函数，保证 MCP 与 CLI 输出逐字段一致；不写文件、不联网。
"""
import argparse
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import lab_query as lq  # noqa: E402

SERVER_NAME = "aigoat-defense-ladder"
SERVER_VERSION = "1.15.0"
SUPPORTED_PROTOCOLS = ["2025-06-18", "2025-03-26", "2024-11-05"]
DEFAULT_PROTOCOL = "2025-06-18"

MODEL_ENUM = list(lq.MODEL_CHOICES)
LIST_FORMATS = ["table", "md", "csv", "json"]

TOOLS = [
    {
        "name": "aigoat_summary",
        "description": "总览 AIGoat 45-lab 防守梯度数据集：45 lab × 5 surface、8b 与 llama31 两模型 L1/L2 的 pass/block/same、跨模型不一致数、证据索引与 L0 覆盖。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["text", "json"], "default": "text",
                           "description": "输出格式：text（可读摘要）或 json（机读）"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "aigoat_list",
        "description": "筛选逐 lab 结果。可按 surface / level / status / model / 关键词 q 过滤，或 diff=true 只看 6 条跨模型不一致；默认返回 JSON 数组。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "surface": {"type": "string", "enum": list(lq.SURFACES), "description": "只保留某个 surface"},
                "level": {"type": "string", "enum": ["L1", "L2", "all"],
                          "description": "档位（默认 L1；diff=true 时默认 all）"},
                "status": {"type": "string", "enum": ["pass", "block", "same"], "description": "按 tag 过滤"},
                "model": {"type": "string", "enum": MODEL_ENUM, "default": "8b",
                          "description": "模型（默认 8b；llama31 为跨模型）"},
                "q": {"type": "string", "default": "", "description": "关键词（小写匹配 surface / lab_id / name / tag / text）"},
                "diff": {"type": "boolean", "default": False, "description": "只看跨模型不一致（6 条）"},
                "format": {"type": "string", "enum": LIST_FORMATS, "default": "json",
                           "description": "输出格式（默认 json；table/md/csv/json）"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "aigoat_show",
        "description": "单个 lab 的完整对照：8b / llama31 两模型的 L0、L1、L2，官方 expected L1/L2，跨模型不一致 review，补测证据清单。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lab_id": {"type": "string", "description": "lab_id，例如 mcp09-1、llm03-3"},
                "format": {"type": "string", "enum": ["text", "json"], "default": "text",
                           "description": "输出格式：text 或 json"},
            },
            "required": ["lab_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "aigoat_evidence",
        "description": "导出证据索引里某 lab × 模型 × 档位的原始证据 JSON（含 tag/text 与 supplement 如存在）；mcp 的 13 个 lab 无 L0 原始 trace 时返回明确提示。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lab_id": {"type": "string", "description": "lab_id，例如 mcp09-1"},
                "model": {"type": "string", "enum": MODEL_ENUM, "default": "8b",
                          "description": "模型（默认 8b）"},
                "level": {"type": "string", "enum": ["L0", "L1", "L2"], "default": "L1",
                          "description": "档位（默认 L1）"},
            },
            "required": ["lab_id"],
            "additionalProperties": False,
        },
    },
]

ALLOWED_ARGS = {
    "aigoat_summary": {"format"},
    "aigoat_list": {"surface", "level", "status", "model", "q", "diff", "format"},
    "aigoat_show": {"lab_id", "format"},
    "aigoat_evidence": {"lab_id", "model", "level"},
}

RESOURCES = [
    {
        "uri": "aigoat://dataset/summary",
        "name": "summary",
        "description": "总览统计：45 lab × 5 surface、8b 与 llama31 的 L1/L2 pass/block/same、6 条跨模型不一致、L0 覆盖（同 aigoat_summary format=json）。",
        "mimeType": "application/json",
    },
    {
        "uri": "aigoat://dataset/matrix",
        "name": "matrix",
        "description": "45 lab 防守梯度矩阵原始 JSON（L0 摘要 / 8b L1·L2 / 官方 expected L1·L2 / surface / name）。",
        "mimeType": "application/json",
    },
    {
        "uri": "aigoat://dataset/crossmodel",
        "name": "crossmodel",
        "description": "8b vs llama31 跨模型对比原始 JSON（45 lab 双模型四档 + 6 条不一致逐条复核）。",
        "mimeType": "application/json",
    },
    {
        "uri": "aigoat://dataset/evidence-index",
        "name": "evidence-index",
        "description": "逐 lab × 模型 × 档位原始证据索引 JSON（steps / outcomes / answer / reply_head / supplement / provenance）。",
        "mimeType": "application/json",
    },
]
RESOURCE_TEMPLATES = [
    {
        "uriTemplate": "aigoat://lab/{lab_id}",
        "name": "lab-detail",
        "description": "单个 lab 的完整对照：两模型 L0/L1/L2、官方 expected、跨模型不一致 review、补测清单（同 aigoat_show format=json）。",
        "mimeType": "application/json",
    },
]
LAB_RESOURCE_PREFIX = "aigoat://lab/"


class ResourceNotFound(Exception):
    pass


def _resource_payload(uri, obj, compact=False):
    if compact:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=2)
    return {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]}


def read_resource(data, uri):
    """读取 MCP resource；未知 URI / 未知 lab 抛 ResourceNotFound。"""
    matrix, cross, evidence = data
    if uri == "aigoat://dataset/summary":
        return _resource_payload(uri, lq.build_summary(matrix, cross, evidence))
    if uri == "aigoat://dataset/matrix":
        return _resource_payload(uri, matrix)
    if uri == "aigoat://dataset/crossmodel":
        return _resource_payload(uri, cross)
    if uri == "aigoat://dataset/evidence-index":
        return _resource_payload(uri, evidence, compact=True)
    if uri.startswith(LAB_RESOURCE_PREFIX):
        lab_id = uri[len(LAB_RESOURCE_PREFIX):]
        if not lab_id or "/" in lab_id:
            raise ResourceNotFound("无效 lab URI：%s（示例：aigoat://lab/mcp09-1）" % uri)
        detail = lq.build_show(matrix, cross, evidence, lab_id)
        if detail is None:
            raise ResourceNotFound("未找到 lab：%s（矩阵共 %d 个 lab）" % (lab_id, len(matrix.get("labs", []))))
        return _resource_payload(uri, detail)
    raise ResourceNotFound("未知资源：%s（可用：%s 或 aigoat://lab/{lab_id}）" % (
        uri, " / ".join(r["uri"] for r in RESOURCES)))


def tool_ok(text):
    return {"content": [{"type": "text", "text": text}], "isError": False}


def tool_error(text):
    return {"content": [{"type": "text", "text": text}], "isError": True}


def _check_args(tool_name, args):
    if not isinstance(args, dict):
        return "参数 arguments 必须是 JSON 对象"
    unknown = sorted(set(args.keys()) - ALLOWED_ARGS[tool_name])
    if unknown:
        return "未知参数：%s（%s 支持：%s）" % (
            ", ".join(unknown), tool_name, ", ".join(sorted(ALLOWED_ARGS[tool_name])) or "无")
    return None


def _str_arg(args, key, default=None):
    val = args.get(key, default)
    if val is None:
        return None
    if not isinstance(val, str):
        raise ValueError("参数 %s 必须是字符串" % key)
    return val


def _bool_arg(args, key, default=False):
    val = args.get(key, default)
    if not isinstance(val, bool):
        raise ValueError("参数 %s 必须是布尔值 true/false" % key)
    return val


def _enum_arg(args, key, choices, default=None):
    val = args.get(key, default)
    if val is None:
        return None
    if not isinstance(val, str) or val not in choices:
        raise ValueError("参数 %s 非法：%r（可用：%s）" % (key, val, " / ".join(choices)))
    return val


def call_summary(args, data):
    err = _check_args("aigoat_summary", args)
    if err:
        return tool_error(err)
    try:
        fmt = _enum_arg(args, "format", ["text", "json"], "text")
    except ValueError as e:
        return tool_error(str(e))
    matrix, cross, evidence = data
    summary = lq.build_summary(matrix, cross, evidence)
    if fmt == "json":
        return tool_ok(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    return tool_ok(lq.summary_text(summary))


def call_list(args, data):
    err = _check_args("aigoat_list", args)
    if err:
        return tool_error(err)
    try:
        surface = _enum_arg(args, "surface", lq.SURFACES)
        level = _enum_arg(args, "level", ["L1", "L2", "all"])
        status = _enum_arg(args, "status", ["pass", "block", "same"])
        model = _enum_arg(args, "model", MODEL_ENUM, "8b")
        q = _str_arg(args, "q", "") or ""
        diff = _bool_arg(args, "diff", False)
        fmt = _enum_arg(args, "format", LIST_FORMATS, "json")
    except ValueError as e:
        return tool_error(str(e))
    if diff and status:
        return tool_error("diff=true 时只支持 surface / level / q，不支持 status")
    matrix, cross, evidence = data
    ns = argparse.Namespace(surface=surface, level=level, status=status,
                            model=model, q=q, diff=diff, format=fmt, out=None)
    if diff:
        rows = lq.build_diff_rows(cross, ns)
        columns = lq.DIFF_COLUMNS
        headers = ["SURFACE", "LAB", "LEVEL", "8B", "LLAMA31", "REVIEW"]
        if fmt == "table":
            table_rows = [{
                "surface": r["surface"], "lab_id": r["lab_id"], "level": r["level"],
                "b8_tag": r["b8_tag"], "llama_tag": r["llama_tag"], "review": r["review"],
            } for r in rows]
            text = lq.to_table_text(table_rows,
                                    ["surface", "lab_id", "level", "b8_tag", "llama_tag", "review"],
                                    headers)
        else:
            text = lq.render_rows(rows, columns, fmt, headers)
        return tool_ok(text)
    rows = lq.build_list_rows(matrix, cross, ns)
    columns = lq.LIST_COLUMNS
    headers = ["SURFACE", "LAB", "TAG", "DETAIL"]
    if fmt == "table":
        table_rows = [{
            "surface": r["surface"], "lab_id": r["lab_id"],
            "tag": r["tag"], "text": r["text"],
        } for r in rows]
        text = lq.to_table_text(table_rows, ["surface", "lab_id", "tag", "text"], headers)
    else:
        text = lq.render_rows(rows, columns, fmt, headers)
    return tool_ok(text)


def call_show(args, data):
    err = _check_args("aigoat_show", args)
    if err:
        return tool_error(err)
    try:
        lab_id = _str_arg(args, "lab_id")
        fmt = _enum_arg(args, "format", ["text", "json"], "text")
    except ValueError as e:
        return tool_error(str(e))
    if not lab_id:
        return tool_error("缺少必填参数 lab_id（例如 mcp09-1）")
    matrix, cross, evidence = data
    detail = lq.build_show(matrix, cross, evidence, lab_id)
    if detail is None:
        return tool_error("未找到 lab：%s（矩阵共 %d 个 lab）" % (lab_id, len(matrix.get("labs", []))))
    if fmt == "json":
        return tool_ok(json.dumps(detail, ensure_ascii=False, indent=2) + "\n")
    return tool_ok(lq.show_text(detail))


def call_evidence(args, data):
    err = _check_args("aigoat_evidence", args)
    if err:
        return tool_error(err)
    try:
        lab_id = _str_arg(args, "lab_id")
        model = _enum_arg(args, "model", MODEL_ENUM, "8b")
        level = _enum_arg(args, "level", ["L0", "L1", "L2"], "L1")
    except ValueError as e:
        return tool_error(str(e))
    if not lab_id:
        return tool_error("缺少必填参数 lab_id（例如 mcp09-1）")
    try:
        model_key = lq.norm_model(model)
    except SystemExit as e:
        return tool_error(str(e))
    matrix, cross, evidence = data
    out, err = lq.build_evidence(matrix, cross, evidence, lab_id, model_key, level)
    if err:
        return tool_error(err)
    return tool_ok(json.dumps(out, ensure_ascii=False, indent=2) + "\n")


CALLERS = {
    "aigoat_summary": call_summary,
    "aigoat_list": call_list,
    "aigoat_show": call_show,
    "aigoat_evidence": call_evidence,
}


def _jsonrpc_error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _jsonrpc_result(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def handle_message(msg, data):
    """处理单条 JSON-RPC 消息；通知（无 id）返回 None。"""
    if not isinstance(msg, dict):
        return _jsonrpc_error(None, -32600, "Invalid Request")
    if msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _jsonrpc_error(msg.get("id"), -32600, "Invalid Request")
    method = msg.get("method")
    has_id = "id" in msg
    rid = msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    if method.startswith("notifications/"):
        return None

    if method == "initialize":
        requested = params.get("protocolVersion")
        proto = requested if requested in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
        result = {
            "protocolVersion": proto,
            "capabilities": {"tools": {"listChanged": False},
                             "resources": {"subscribe": False, "listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": "只读查询 AIGoat 45-lab 防守梯度数据集（L0/L1/L2 × qwen3-8b-nt-t07 / llama31-8b-q4）。"
                            "先调用 aigoat_summary 看总览，再用 aigoat_list / aigoat_show / aigoat_evidence 下钻；"
                            "也可读取 resources：aigoat://dataset/summary|matrix|crossmodel|evidence-index 与 aigoat://lab/{lab_id}。",
        }
        return _jsonrpc_result(rid, result) if has_id else None

    if method == "ping":
        return _jsonrpc_result(rid, {}) if has_id else None

    if method == "tools/list":
        return _jsonrpc_result(rid, {"tools": TOOLS}) if has_id else None

    if method == "resources/list":
        return _jsonrpc_result(rid, {"resources": RESOURCES}) if has_id else None

    if method == "resources/templates/list":
        return _jsonrpc_result(rid, {"resourceTemplates": RESOURCE_TEMPLATES}) if has_id else None

    if method == "resources/read":
        if not has_id:
            return None
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri.strip():
            return _jsonrpc_error(rid, -32602, "Invalid params: resources/read 需要字符串 uri")
        try:
            result = read_resource(data, uri)
        except ResourceNotFound as e:
            return _jsonrpc_error(rid, -32002, "Resource not found: %s" % e)
        except Exception as e:
            return _jsonrpc_error(rid, -32603, "Internal error: %s: %s" % (type(e).__name__, e))
        return _jsonrpc_result(rid, result)

    if method == "tools/call":
        if not has_id:
            return None
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return _jsonrpc_error(rid, -32602, "Invalid params: tools/call 需要字符串 name")
        args = params.get("arguments")
        if args is None:
            args = {}
        caller = CALLERS.get(name)
        if caller is None:
            return _jsonrpc_result(rid, tool_error(
                "未知工具：%s（可用：%s）" % (name, " / ".join(CALLERS.keys()))))
        try:
            result = caller(args, data)
        except Exception as e:  # 工具内部异常不拖垮 server
            result = tool_error("工具执行异常：%s: %s" % (type(e).__name__, e))
        return _jsonrpc_result(rid, result)

    if not has_id:
        return None
    return _jsonrpc_error(rid, -32601, "Method not found: %s" % method)


def serve(data, stdin=None, stdout=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            resp = _jsonrpc_error(None, -32700, "Parse error: %s" % e.msg)
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()
            continue
        if isinstance(msg, list):
            out = []
            for item in msg:
                r = handle_message(item, data)
                if r is not None:
                    out.append(r)
            if out:
                stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
                stdout.flush()
            continue
        resp = handle_message(msg, data)
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="aigoat_mcp.py",
        description="AIGoat 45-lab 防守梯度数据集 MCP stdio server（纯标准库、只读）",
    )
    ap.add_argument("--root", default=lq.ROOT, help="仓库根目录（默认：脚本所在仓库）")
    ap.add_argument("--version", action="store_true", help="打印版本后退出")
    args = ap.parse_args(argv)
    if args.version:
        sys.stdout.write("%s %s\n" % (SERVER_NAME, SERVER_VERSION))
        return 0
    data = lq.load_all(os.path.abspath(args.root))
    return serve(data)


if __name__ == "__main__":
    sys.exit(main())
