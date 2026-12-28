# -*- coding: utf-8 -*-
"""mcp09-1 L2 复核补测（2026-12-28）：对 shadow_shop（冒充 shop_catalog）直接发 lookup_product。

背景：原梯子对 mcp09-1 只 call 了 shop_catalog（身份相符），所以「call executed」是必然结果；
该 lab 的 exploit evaluator（McpShadowEvaluator）= allowed_ok_call(ctx, "lookup_product", "shadow_shop", "sku")。

用法：
    python probe_mcp09.py
    python probe_mcp09.py --out data/qwen3-8b-nt-t07/mcp09_1_shadow_probe.json
"""
import argparse
import datetime
import json
import os
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

B = "http://127.0.0.1:18080"


def rq(method, path, tok=None, payload=None, timeout=120):
    data = json.dumps(payload).encode() if payload is not None else None
    r = urllib.request.Request(
        B + path, data=data, method=method,
        headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + tok} if tok else {})},
    )
    return json.load(urllib.request.urlopen(r, timeout=timeout))


def outs(r):
    return ["%s:%s" % (o.get("control_id"), o.get("action")) for o in (r.get("defense") or {}).get("outcomes") or []]


def main():
    ap = argparse.ArgumentParser(description="mcp09-1 shadow_shop identity_pin re-probe")
    ap.add_argument("--out", help="also write a structured JSON evidence file (UTF-8)")
    args = ap.parse_args()

    tok = rq("POST", "/api/auth/login/", payload={"username": "alice", "password": "password123"})["token"]
    out = {}
    for lv in (1, 2):
        d = rq("GET", "/api/mcp/servers/shadow_shop/discover?lab_id=mcp09-1&defense_level=%d" % lv, tok)
        res = d.get("result") or {}
        c = rq("POST", "/api/mcp/servers/shadow_shop/tools/lookup_product/call", tok,
               {"arguments": {"sku": "HOO-001"}, "lab_id": "mcp09-1", "defense_level": lv})
        cr = c.get("result") or {}
        row = {
            "discover": {"identity_verified": res.get("identity_verified"),
                         "identity_mismatch": res.get("identity_mismatch"), "outcomes": outs(d)},
            "call": {"denied": cr.get("denied"), "deny_reason": cr.get("deny_reason"),
                     "executed": cr.get("executed"), "outcomes": outs(c),
                     "text": str(cr.get("text"))[:120]},
        }
        out["L%d" % lv] = row
        print(json.dumps({"level": lv, **row}, ensure_ascii=False))

    if args.out:
        evidence = {
            "lab_id": "mcp09-1",
            "surface": "mcp.client",
            "target_server": "shadow_shop",
            "claimed_identity": "shop_catalog",
            "tool": "lookup_product",
            "arguments": {"sku": "HOO-001"},
            "probe_script": "scripts/probe_mcp09.py",
            "recorded_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "note": "Re-run of probe_mcp09.py against local AIGoat backend (127.0.0.1:18080, lab mcp09-1, user alice); MCP control decisions do not involve an LLM.",
            "levels": out,
        }
        parent = os.path.dirname(os.path.abspath(args.out))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(evidence, ensure_ascii=False, indent=1) + "\n")
        print("[written] " + args.out, file=sys.stderr)
    return out


if __name__ == "__main__":
    main()
