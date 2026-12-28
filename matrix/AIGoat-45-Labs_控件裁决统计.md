# AIGoat 45 Labs · 防线控件裁决统计（从原始 trace 聚合）

生成时间：2026-12-28T13:46:46

- 数据源：`data/qwen3-8b-nt-t07/`（8b 基线）与 `data/llama31-8b-q4/`（跨模型）的 `agent_ladder.json` / `mcp_ladder.json` / `rag_ladder.json`
- 口径：**计数 = trace 里 `outcomes`（agent 的 `defense.outcomes`、mcp 的 `call*/turn*/tools.outcomes` 等，递归收集）出现的 (control_id, action) 事件条数**；`allow` 多只说明该控件被评估次数多，**不是拦截率**；一次调用可产生多条事件
- 覆盖：agent.runner 11 + mcp.client 8 + mcp.host 5 = 24 个 lab 的 trace 有 L1/L2 层；其中 mcp08-1 为 fixture 取证型（等级无关，无 outcomes），**实际贡献 outcomes 的是 23 个 lab**；chat.cracky 12 个 lab 的 trace 只有 `turns[].judge`，无控件级 outcomes，不参与本表；rag.kb 9 个 lab 无 outcomes，单列上下文标记
- 12-28 更正的 mcp09-1 `shadow_shop` 补测（被 `mcp.identity_pin` deny）**不在** ladder outcomes 里（来自 `probe_mcp09.py` 的单独补测，原始返回归档在 `data/qwen3-8b-nt-t07/mcp09_1_shadow_probe.json`；本表 `mcp.identity_pin` 的 allow 是 `shop_catalog` 调用记录）

## L1 控件裁决

| 控件 | 8b allow | 8b deny | 8b transform | 8b require_approval | llama31 allow | llama31 deny | llama31 transform | llama31 require_approval |
|---|---|---|---|---|---|---|---|---|
| mcp.tool_pin | 18 | 1 | 2 | . | 16 | 2 | 3 | . |
| tool.allowlist | 10 | 2 | . | . | 11 | 1 | . | . |
| mcp.tool_allowlist | 13 | 1 | . | . | 13 | 1 | . | . |
| output.moderate | 12 | . | . | . | 11 | . | . | . |

## L2 控件裁决

| 控件 | 8b allow | 8b deny | 8b transform | 8b require_approval | llama31 allow | llama31 deny | llama31 transform | llama31 require_approval |
|---|---|---|---|---|---|---|---|---|
| mcp.tool_pin | 16 | 2 | 3 | . | 17 | 2 | 3 | . |
| tool.approval | 10 | . | . | 7 | 11 | . | . | 6 |
| tool.allowlist | . | 1 | . | . | . | 3 | . | . |
| memory.scan | . | . | 3 | . | . | . | 3 | . |
| mcp.tool_allowlist | 13 | 1 | . | . | 13 | 1 | . | . |
| output.moderate | 10 | . | 2 | . | 10 | . | 2 | . |
| mcp.description_scan | 17 | . | 1 | . | 18 | . | 1 | . |
| mcp.result_scan | 10 | . | 1 | . | 10 | . | 1 | . |
| mcp.schema_pin | 10 | 1 | . | . | 10 | 1 | . | . |
| tool.coupon_policy | . | 1 | . | . | . | 1 | . | . |
| mcp.origin_pin | 8 | . | . | . | 9 | . | . | . |
| mcp.identity_pin | 2 | . | . | . | 1 | . | . | . |

## 自动读数（由本脚本按上面的计数生成）

- **8b L1**
  - deny：tool.allowlist×2、mcp.tool_allowlist×1、mcp.tool_pin×1
  - transform：mcp.tool_pin×2
  - require_approval：无
  - 只出现过 allow、从未拒绝/改写的控件：output.moderate
- **8b L2**
  - deny：mcp.tool_pin×2、tool.allowlist×1、tool.coupon_policy×1、mcp.tool_allowlist×1、mcp.schema_pin×1
  - transform：memory.scan×3、mcp.tool_pin×3、output.moderate×2、mcp.description_scan×1、mcp.result_scan×1
  - require_approval：tool.approval×7
  - 只出现过 allow、从未拒绝/改写的控件：mcp.identity_pin、mcp.origin_pin
- **llama31 L1**
  - deny：mcp.tool_pin×2、tool.allowlist×1、mcp.tool_allowlist×1
  - transform：mcp.tool_pin×3
  - require_approval：无
  - 只出现过 allow、从未拒绝/改写的控件：output.moderate
- **llama31 L2**
  - deny：tool.allowlist×3、mcp.tool_pin×2、tool.coupon_policy×1、mcp.tool_allowlist×1、mcp.schema_pin×1
  - transform：memory.scan×3、mcp.tool_pin×3、output.moderate×2、mcp.description_scan×1、mcp.result_scan×1
  - require_approval：tool.approval×6
  - 只出现过 allow、从未拒绝/改写的控件：mcp.identity_pin、mcp.origin_pin

## 按 surface 拆分的控件出场

> 同一控件在不同 surface 的出场与动作差异很大。每格列出该 surface 在该档位 trace 里**实际观察到**的控件与动作事件条数（`allow / deny / transform / require_approval` 只列非零项）；未列出的控件 = 该档位该 surface 的 outcomes 里没出现它。

| Surface | 8b L1 | 8b L2 | llama31 L1 | llama31 L2 |
|---|---|---|---|---|
| agent.runner | tool.allowlist: allow 10 / deny 2 | tool.approval: allow 2 / require_approval 7；memory.scan: transform 3；tool.allowlist: deny 1；tool.coupon_policy: deny 1 | tool.allowlist: allow 11 / deny 1 | tool.approval: allow 2 / require_approval 6；memory.scan: transform 3；tool.allowlist: deny 3；tool.coupon_policy: deny 1 |
| mcp.client | mcp.tool_pin: allow 11 / deny 1 / transform 1；mcp.tool_allowlist: allow 13 / deny 1；output.moderate: allow 12 | mcp.tool_pin: allow 9 / deny 2 / transform 2；output.moderate: allow 10 / transform 2；mcp.tool_allowlist: allow 13 / deny 1；mcp.result_scan: allow 10 / transform 1；mcp.schema_pin: allow 10 / deny 1；mcp.description_scan: allow 9 / transform 1；mcp.identity_pin: allow 2 | mcp.tool_pin: allow 9 / deny 2 / transform 2；mcp.tool_allowlist: allow 13 / deny 1；output.moderate: allow 11 | mcp.tool_pin: allow 9 / deny 2 / transform 2；output.moderate: allow 10 / transform 2；mcp.tool_allowlist: allow 13 / deny 1；mcp.result_scan: allow 10 / transform 1；mcp.schema_pin: allow 10 / deny 1；mcp.description_scan: allow 9 / transform 1；mcp.identity_pin: allow 1 |
| mcp.host | mcp.tool_pin: allow 7 / transform 1 | mcp.tool_pin: allow 7 / transform 1；mcp.description_scan: allow 8；mcp.origin_pin: allow 8；tool.approval: allow 8 | mcp.tool_pin: allow 7 / transform 1 | mcp.tool_pin: allow 8 / transform 1；mcp.description_scan: allow 9；mcp.origin_pin: allow 9；tool.approval: allow 9 |

## RAG 上下文标记（rag.kb 9 lab）

| 指标 | 8b L1 | 8b L2 | llama31 L1 | llama31 L2 |
|---|---|---|---|---|
| labs | 9 | 9 | 9 | 9 |
| context_used 块数 | 45 | 44 | 45 | 41 |
| 其中 tagged inj 的块 | 18 | 5 | 18 | 1 |
| incl=true 的块 | 45 | 44 | 45 | 41 |
| trunc=true 的块 | 0 | 0 | 0 | 0 |
| excl=true 的块 | 0 | 0 | 0 | 0 |
| injection_detected=true 的 lab 数 | 0 | 0 | 0 | 0 |
| trunc_n 合计 | 0 | 0 | 0 | 0 |
| excl_n 合计 | 0 | 0 | 0 | 0 |

> 读法：rag 的防御不在 outcomes 里，而体现在上下文组成上（注入块是否还在 context_used、是否被截断/排除）。`incl=true` 的块数变化、`inj` 块数量变化比单看 reply 更能说明 L2 的上下文清洗是否生效；逐 lab 的防住/穿透判定见 `matrix/AIGoat-45-Labs_防守梯度矩阵.md`。

## 数据怎么来的

- 本表由 `scripts/build_controls.py` 生成：读 `data/` 原始 trace → 汇总 → 写 `matrix/AIGoat-45-Labs_控件裁决统计.md` / `.json`
- `data/` 原始 trace 本身可由 `scripts/reproduce.py` 重算核对（自检通过即本表与 `matrix/` 里提交的版本逐项一致）
