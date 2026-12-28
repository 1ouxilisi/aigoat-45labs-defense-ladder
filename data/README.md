# data/ —— 原始梯子 trace（复现 / 复核用）

两次 45-lab 防守梯度实测的原始输出，由 `scripts/run_ladder_*.py` 逐 level 落盘：

| 目录 | 模型 | 说明 |
|---|---|---|
| `qwen3-8b-nt-t07/` | `qwen3-8b-nt-t07:latest` | 8b 基线，2026-12-27 实测（L0 = 2026-12-16 基线，单独存放） |
| `llama31-8b-q4/` | `llama31-8b-q4:latest` | 跨模型复验，同脚本 / 同 payload / 同 goal 重跑，含 L0/L1/L2 |

每个目录里的文件：

| 文件 | 内容 |
|---|---|
| `agent_ladder.json` | agent.runner 11 lab（verdict / steps / evaluation / defense） |
| `chat_ladder.json` | chat.cracky 12 lab（reply + judge 判定） |
| `rag_ladder.json` | rag.kb 9 lab（reply + 上下文 / judge） |
| `mcp_ladder.json` | `{"client": {8 lab}, "host": {5 lab}}`（discover / call / steps） |
| `labs_expected.json` | 官方 per-lab `expected_by_level`（只在 `qwen3-8b-nt-t07/` 放一份，两模型共用） |
| `mcp06_1_supp.json` | mcp06-1 用 admin 明确指令补测的原始返回（同结果也并入了 `mcp_ladder.json` 的 `supp_effective_msg`） |

## 与 12-28 更正相关的注意点

- 8b 的 `mcp_ladder.json` 里 mcp09-1 的 L2 `disc_outcomes` 只有 discover 阶段的 `mcp.identity_pin:allow`；对 `shadow_shop` 的 `lookup_product` call 被 deny 的证据来自 12-28 补测（`scripts/probe_mcp09.py`），不在梯子 trace 里 —— 详见 `report/CORRECTION-2026-12-28-mcp09-1.md`。`build_matrix.py` 对 mcp09-1 L2 用的是 `shadow_identity`（`verified=false, claimed=shop_catalog`）+ 补测结论。
- `llama31-8b-q4/mcp_ladder.json` 跑的时候还没有 `catalog_identity` / `shadow_identity` 字段（事后才加进 `run_ladder_mcp.py`），其 mcp09-1 L2 结论同样按 12-28 补测判定。

原始 trace 是本地 AIGoat 靶场（合成数据）的输入/输出全文，不含真实系统数据。
