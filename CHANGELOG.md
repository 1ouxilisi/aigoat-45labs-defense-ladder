# Changelog / 更新记录

## v1.28.0 — 2026-12-29

### Added / 新增

- **Defense Playbook 2.0 — per-control lab attribution (逐控件 labs 归因)**:
  - `lab_query.build_playbook` adds `recommended_stack[].labs`: every control now carries a sorted `[{lab_id, surface, levels}]` list (surface order + lab_id), and `labs_blocked` is computed from that list; `by_level` L1/L2 counts match the per-lab level sets. Default 8b full view attributes `rag.context_sanitisation` → 9 labs (`llm01-4`, `llm01-5`, `llm02-3`, `llm02-4`, `llm09-1`…`llm09-5`), `tool.approval` → 7 labs, `tool_result.scan` → 3 labs, `mcp.tool_pin` → 2 labs.
  - `lab_query.py playbook --format text|md`: text appends `labs:` lines; Markdown adds a 「逐控件归因 labs」 table. JSON gains the `labs` array.
  - MCP `aigoat_playbook`: `PLAYBOOK_OUTPUT_SCHEMA.recommended_stack[]` requires `labs`; `SERVER_VERSION` 1.27.0 → **1.28.0**; tool description and initialize instructions updated.
- **HTML `#playbook` 12-view interactive switcher**:
  - `build_html.build_payload` embeds `DATA.playbooks` = 2 models (`8b` / `llama31`) × 6 scopes (`all` + 5 surfaces) = 12 playbooks generated from `lab_query.build_playbook`.
  - `#playbook` now has `#pb-model-seg` (qwen3-8b-nt-t07 / llama31-8b-q4), `#pb-surface-seg` (all / 5 surfaces), `#pb-count` and `#pb-body`; `renderPlaybook()` re-renders the callout, surface exposure table, priority stack and scope note client-side.
  - Each priority item renders attribution lab chips (`class="link-btn pb-lab"`, `data-pb-lab="surface|lab_id"` + model + level); clicking a chip opens the existing evidence modal (`openEvidence`) at the matching model and L1/L2 level. Static initial markup stays 8b/all for no-JS and print.
- **Self-checks**: `check_cli` 47 → **49/49** (lab attribution invariants + Markdown attribution table); `check_mcp` 159 → **160/160** (lab/level count invariants across default and llama31+agent views); `check_html` 21 → **22/22** (4 new DOM ids, 3 code markers, 4 text markers, embedded 12 playbooks compared field-for-field with `lab_query.build_playbook`, switcher/chip markup in `#playbook`); `check_release` / `check_bundle` expectations moved to 22/22; `reproduce.py` remains **17/17**.

### Changed / 变更

- `scripts/build_html.py` + `docs/index.html`: Playbook section is now interactive (12 views + clickable labs); verify-release example → `v1.28.0`; `docs/index.html` 384,775 bytes.
- README zh/en and CASE-STUDY zh/en: version → v1.28.0, Playbook 2.0 attribution details, 12-view HTML switcher, updated self-check totals (`check_cli` 49/49, `check_mcp` 160/160, `check_html` 22/22); one-page Case Study PDFs regenerated for v1.28.0 (both remain one A4 page).
- Release bundle rebuilt as `aigoat-45labs-defense-ladder-v1.28.0.zip` with SHA256 sidecar.

## v1.27.0 — 2026-12-29

### Added / 新增

- **Defense Playbook / 防守选型建议** (`scripts/lab_query.py playbook` + MCP `aigoat_playbook` + HTML `#playbook`):
  - Aggregates the 45-lab matrix, cross-model comparison and control stats into a deployment checklist: L1/L2 pass/block/same counts and penetration rates, per-surface risk levels, control tokens seen in blocked lab verdicts, RAG `inj_chunks` context stats for `rag.kb`, ordered `recommended_stack`, `not_a_barrier` list, residual risks and verify commands.
  - Default 8b full view: L1 32/45 pass, L2 0/45; priority order starts `rag.context_sanitisation` (9 labs), `tool.approval` (7), `tool_result.scan` (3), `mcp.tool_pin` (2). `input.validate`, `intent.classify`, `output.moderate` appear in no blocked-verdict text and are listed as non-barriers. Output is explicitly labelled **blocked verdict text aggregation, not a single-control ablation**.
  - CLI: `playbook` subcommand with `--model` (8b / llama31 / aliases), optional `--surface`, and `--format json|md|text`; deterministic output with no `generated_at`.
  - MCP: adds the 7th read-only tool `aigoat_playbook` with `inputSchema`, `outputSchema`, `annotations` and `structuredContent`; same source as CLI (`json|md|text`).
- **HTML report `#playbook` section**: TOC entry plus a rendered 8b baseline playbook (surface table, priority list, non-barriers, scope note); the page stays single-file and self-contained.
- **Self-checks**: `check_cli` 41 → **47/47** (6 playbook checks), `check_mcp` 152 → **159/159** (7 playbook checks), `check_html` 20 → **21/21** (toc/placeholder/playbook content checks); `check_release` / `check_bundle` expectations updated to 21/21. `reproduce.py` now copies `lab_query.py` into the temp work dir so `build_html.py` can import the playbook builder; total remains **17/17**.

### Changed / 变更

- `scripts/aigoat_mcp.py`: `SERVER_VERSION` 1.26.0 → **1.27.0**; docstring and `initialize` instructions updated to 7 tools including `aigoat_playbook`.
- `scripts/build_html.py` + `docs/index.html`: playbook section added; verify command example → `v1.27.0`; `check_html` 21/21 in copy; `docs/index.html` 331,100 bytes.
- README zh/en and CASE-STUDY zh/en: version → v1.27.0, defense playbook summary and new §3.4, 7 MCP tools, updated self-check totals (`check_cli` 47/47, `check_mcp` 159/159, `check_html` 21/21), release bundle 58 files / ≈685 KB.
- One-page Case Study PDFs (zh/en) regenerated for v1.27.0 with updated self-check counts and bundle note; both remain one A4 page.
- New release bundle: 58 files / ≈685 KB (adds both one-page PDFs to the v1.26 bundle).

## v1.26.0 — 2026-12-29

### Added / 新增

- **End-to-end release bundle acceptance `scripts/check_bundle.py`** (stdlib only, 9 checks):
  - Builds a temporary bundle with `build_release.py`; runs `verify_release.py --format json` (11/11 checks); safely extracts it with `verify_release.py --extract`; verifies extracted files + `RELEASE-MANIFEST.json` version / count; runs in-bundle `lab_query.py summary`, `aigoat_mcp.py --version`, `check_html.py` (20/20), bundled `verify_release.py` (11/11) against the same ZIP; finally runs the full bundled `reproduce.py`.
  - `reproduce.py` recognizes `AIGOAT_BUNDLE_SELFCHECK=1` inside an extracted copy and skips check #17 (recursion guard), so the in-bundle suite runs 12 stages / **16/16 PASS** while a normal repository run is **17/17 PASS**.
  - `scripts/verify_release.py` `REQUIRED` list now also requires `scripts/check_bundle.py`.

### Changed / 变更

- `scripts/aigoat_mcp.py`: `SERVER_VERSION` 1.25.0 → **1.26.0**; `scripts/check_mcp.py` version assertions updated, still **152/152 PASS**.
- `scripts/reproduce.py`: new stage `[13/13] check_bundle.py` and 17th checklist row 「发布包端到端验收」; stage labels adapt (12 stages inside a bundle self-check, 13 normally); self-check total 16/16 → **17/17 PASS**; docstring / summary line updated.
- `scripts/build_html.py` + `docs/index.html`: 16/16 → **17/17**; new 「怎么复跑」 step 8 「端到端验收发布包（可选）」 documents `check_bundle.py` and `AIGOAT_BUNDLE_SELFCHECK=1`; `scripts/check_html.py` copy markers 56 → **59**, still **20/20 PASS**; `docs/index.html` 325,803 bytes.
- README zh/en: version range → v1.26.0; new 「发布包端到端验收（check_bundle.py）」 / 「End-to-end bundle acceptance (check_bundle.py)」 section; script layout, 8-step reproduction guide, self-check totals and copy markers updated.

## v1.25.0 — 2026-12-29

### Added / 新增

- **Standalone offline bundle verifier `scripts/verify_release.py`** (stdlib only, no network):
  - 11 checks: ZIP CRC integrity; sibling `.sha256` format / filename / total SHA256; path safety (relative paths only, no `..`, backslashes, duplicate entries, symlinks, encrypted entries or directory entries); single top-level `aigoat-45labs-defense-ladder-v<version>/` directory; `RELEASE-MANIFEST.json` schema / sorted paths / count; exact entry set (manifest files + manifest); per-file size + sha256; forbidden entries; required files; embedded `SERVER_VERSION` equals manifest version.
  - Text or `--format json` output (`ok`, `checks[]`, `errors[]`, `sha256`, `version`, `tag`, `file_count`, `extracted_to`); exit codes 0 verified / 1 failed / 2 bad input or extraction target.
  - `--extract DIR` runs only after all checks pass, requires a missing or empty directory, strips the top-level directory, keeps `RELEASE-MANIFEST.json`, and refuses paths outside the target; failed bundles are never extracted.
- **`scripts/check_verify.py`** — 19 checks: positive text / JSON / extraction (plus runnable extracted `aigoat_mcp.py --version`); tampered payload with updated sidecar (manifest per-file hash catches it); extra entry; missing required file; manifest `file_count` tampering; embedded `SERVER_VERSION` mismatch with matching manifest hash; missing sidecar; wrong sidecar hash / filename; path traversal with refused extraction; symlink entry; duplicate entries; truncated ZIP with parseable JSON failure output; non-empty extract target refused; missing manifest; forbidden `__pycache__` / `*.pyc` entry.

### Changed / 变更

- `scripts/aigoat_mcp.py`: `SERVER_VERSION` 1.24.0 → **1.25.0**; `scripts/check_mcp.py` version assertions updated, still **152/152 PASS**.
- `scripts/reproduce.py`: new step `[12/12] check_verify.py` and 16th checklist row 「发布包校验自检」, self-check total 15/15 → **16/16 PASS**; step labels `[n/12]` and docstrings/summary updated.
- `scripts/build_html.py` + `docs/index.html`: 15/15 → **16/16**; new 「怎么复跑」 step 7 「校验发布包（可选）」 documents `verify_release.py` (`--format json` / `--extract DIR`) and `check_verify.py`; `scripts/check_html.py` copy markers 52 → **56**, still **20/20 PASS**; `docs/index.html` 325,264 bytes.
- README zh/en: version range → v1.25.0; new 「离线发布包校验（verify_release.py）」 / 「Offline bundle verification (verify_release.py)」 section; script layout, self-check totals, copy markers, 7-step reproduction guide and manual commands updated.

## v1.24.0 — 2026-12-29

### Added / 新增

- **Deterministic offline release bundle in `scripts/build_release.py`** (stdlib only, Windows / Linux):
  - Collects the release payload (`.github`, `CHANGELOG.md`, `LICENSE`, `README.md`, `README.en.md`, `data/`, `docs/`, `matrix/`, `report/`, `scripts/`), excluding `.git/`, `dist/`, `__pycache__/`, `*.pyc` and `.DS_Store`.
  - Writes `RELEASE-MANIFEST.json` at the bundle root with `name / version / tag / generated_by / file_count / files[]` (per-file `path`, `size`, `sha256`) and a sibling `<zip>.sha256` sidecar (`<sha256>  <zip basename>`).
  - Uses fixed ZIP timestamps (`2026-12-28 00:00`), fixed 0644 permissions and sorted paths, so repeated builds of identical content are byte-identical. Default output `dist/aigoat-45labs-defense-ladder-v<version>.zip`; `--version` and `--out` override; version defaults to `SERVER_VERSION` in `scripts/aigoat_mcp.py`. `dist/` added to `.gitignore`.
- **`scripts/check_release.py`** — 12 checks: build exit 0 + outputs; sidecar format/hash; byte-identical double build; ZIP integrity + top-level directory; manifest fields/count; exact entry set; per-file size + sha256; required files; forbidden entries/path traversal; extracted offline `lab_query.py summary` + `aigoat_mcp.py --version`; extracted offline `check_html.py` 20/20; `--version` override.

### Changed / 变更

- `scripts/aigoat_mcp.py`: `SERVER_VERSION` 1.23.0 → **1.24.0**; `scripts/check_mcp.py` version assertions updated, still **152/152 PASS**.
- `scripts/reproduce.py`: new step `[11/11] check_release.py` and 15th checklist row 「发布包构建自检」, self-check total 14/14 → **15/15 PASS**; docstrings/summary line updated.
- `scripts/build_html.py` + `docs/index.html`: hero chip / notes / reproduction guide 14/14 → **15/15**; new 「怎么复跑」 step 6 「离线发布包（可选）」 documents `build_release.py` / `check_release.py` / `RELEASE-MANIFEST.json`; `scripts/check_html.py` copy markers 48 → **52**, still **20/20 PASS**; `docs/index.html` 324,556 bytes.
- README zh/en: version range → v1.24.0; new 「离线发布包（build_release.py）」 / 「Offline release bundle (build_release.py)」 section; script layout, self-check totals, copy markers and manual commands updated.

## v1.23.0 — 2026-12-28

### Added / 新增

- **Per-surface summary in `scripts/lab_query.py`**: new sixth subcommand `surface <surface> [--json]`.
  - Output object (`build_surface_detail`): `{surface, count, models, cross_disagree, controls, rag_context, labs}` — per-surface lab count, both models' L1/L2 pass/block/same counts, surface-filtered cross-model disagreements, `controls.by_surface` slice, `rag.kb` context flags, and per-lab L1/L2 compact summaries.
  - Default output is a readable Chinese text summary (`surface_text`: counts per model / level, disagreement count, control verdicts, rag context flags, lab list); `--json` returns the machine-readable object. Invalid surface exits 2 with empty stdout.
- **MCP tool `aigoat_surface`** (6th tool, `tools/list` order: summary / list / show / evidence / controls / surface): required `surface` enum (5 values) + optional `format` (`json` / `text`, default `json`); shares `lq.build_surface_detail` / `lq.surface_text` with the CLI so both stay byte-identical; adds `SURFACE_OUTPUT_SCHEMA`, read-only annotations title 「AIGoat 单 surface 汇总」, and `structuredContent` for both formats.
- **MCP resource template `aigoat://surface/{surface}`**: returns the same JSON object as `aigoat_surface` `format=json`; unknown / empty surface returns `-32002`; `resources/templates/list` now exposes two templates (lab + surface).
- **Completion for surface template**: `completion/complete` on `ref/resource` `aigoat://surface/{surface}` argument `surface` suggests the 5 surfaces in fixed order, prefix-filtered case-insensitively; unsupported arguments → `-32602`.

### Changed / 变更

- `scripts/aigoat_mcp.py`: `SERVER_VERSION` 1.22.0 → **1.23.0**; docstring updated (6 tools, 2 templates, surface completion); `initialize.instructions` mentions `aigoat_surface` and `aigoat://surface/{surface}`.
- `scripts/check_cli.py`: 34 → **41** checks (surface rag.kb / chat.cracky / agent.runner JSON assertions, CLI/MCP shared counts and rag context, text summaries, determinism, invalid surface exit 2).
- `scripts/check_mcp.py`: 140 → **152** checks (surface inputSchema, default rag.kb JSON equals CLI, chat.cracky text parity + 6 disagreements, agent.runner controls parity, outputSchema validation, missing / invalid surface and unknown argument isError, surface template reads + `-32002` errors, surface completion prefix/empty/case and unsupported argument).
- `scripts/build_html.py` + `docs/index.html`: 「怎么复跑」 step 4 adds `lab_query.py surface rag.kb`, step 5 documents 6 tools incl. `aigoat_surface`, 2 resource templates, and surface completion; `scripts/check_html.py` copy markers 45 → **48**, still **20/20 PASS**; `docs/index.html` 323,945 bytes.
- `scripts/reproduce.py` summary line lists `surface`; README zh/en document the surface CLI / MCP tool / template / completion and updated counts; `reproduce.py` still **14/14 PASS**.

## v1.22.0 — 2026-12-28

### Added / 新增

- **CLI `controls` subcommand** in `scripts/lab_query.py` (5th subcommand: summary / list / show / evidence / controls): query the control outcome tally (allow / deny / transform / require_approval) from `matrix/AIGoat-45-Labs_控件裁决统计.json`.
  - Flags: `--model all|8b|llama31` (default `all`, aliases folded via `norm_model`), `--surface` (5-value enum), `--level L1|L2|all` (default `all`), `--format json|text` (default `json`), plus global `--root` for alternate checkouts.
  - JSON output has the same shape as MCP `aigoat_controls` structuredContent (`{model, surface, level, note, models, by_surface, rag_context}`); `text` prints the same readable Chinese summary (header, counting caveat, per-model / per-level control counts, per-surface breakdown, rag.kb context flags). Invalid `--surface` / `--level` / `--model` exit code 2 with no stdout.
- **Single shared controls implementation**: `CONTROLS_FILE`, `filter_controls()` and `controls_text()` moved into `scripts/lab_query.py`; `scripts/aigoat_mcp.py` `aigoat_controls` now calls `lq.filter_controls` / `lq.controls_text`, so CLI and MCP outputs stay byte-identical (verified against the v1.21.0 MCP golden outputs). `SERVER_VERSION` / `serverInfo.version` 1.21.0 → **1.22.0**.

### Changed / 变更

- `scripts/check_cli.py`: self-check expanded **28 → 34** checks (6 new: controls default JSON equals raw tally; `--model llama31 --surface agent.runner --level L2` keeps one model/surface/level with empty rag_context; `--surface rag.kb --level L1` empties by_surface and keeps rag_context for both models; `--format text` header / note / single-model / rag context line; determinism and no `generated_at`; invalid `--surface` / `--level` / `--model` exit 2).
- `scripts/build_html.py` + `docs/index.html`: 「怎么复跑」 step 4 documents `lab_query.py controls` and its `--format json|text`; `scripts/check_html.py` still **20/20 PASS** (45 copy markers); `docs/index.html` 323,486 bytes.
- `scripts/reproduce.py` summary line and README zh/en document the CLI `controls` subcommand and shared implementation; `check_cli` counts 28/28 → 34/34, `check_mcp` still 140/140, `reproduce.py` still **14/14 PASS**; version range → v1.22.0.

## v1.21.0 — 2026-12-28

### Added / 新增

- **MCP tool `aigoat_controls`** (5th tool in `scripts/aigoat_mcp.py`, `tools/list` order: summary / list / show / evidence / controls): query the control outcome tally (allow / deny / transform / require_approval) with optional filters `model` (`all` or 8b / llama31 aliases, folded via `lab_query.norm_model`), `surface` (5-value enum), `level` (`L1` / `L2` / `all`) and `format` (`json` / `text`, default `json`).
  - Output object: `{model, surface, level, note, models, by_surface, rag_context}` — counts copied from `matrix/AIGoat-45-Labs_控件裁决统计.json`; filtering keeps only the requested model / levels, narrows `by_surface` to the requested surface (empty per-model objects when absent), and keeps `rag_context` only when `surface` is omitted or `rag.kb`; `note` preserves the counting caveat (raw trace outcomes event counts, not a block rate).
  - `text` format renders a readable Chinese summary (header + note + per-model / per-level control counts + by-surface breakdown + rag.kb context flags); both formats return `structuredContent` conforming to the new `CONTROLS_OUTPUT_SCHEMA` (`required` = all seven fields), with `annotations` title 「AIGoat 控件裁决统计」 and read-only / non-destructive / idempotent / closed-world hints.
  - Missing `matrix/AIGoat-45-Labs_控件裁决统计.json` → `isError` with an explicit Chinese message; invalid enum values / unknown arguments hit the same error path as other tools.
- **MCP resources expanded 4 → 10 static resources** (plus the unchanged `aigoat://lab/{lab_id}` template):
  - `aigoat://dataset/controls` (`application/json`): raw control outcome tally JSON.
  - `aigoat://report/defense-ladder`, `aigoat://report/crossmodel`, `aigoat://report/mcp09-1-correction`, `aigoat://overview/defense-ladder` (all `text/markdown`): full report / overview texts read verbatim from the repo files.
  - `aigoat://chart/defense-ladder` (`image/svg+xml`): the defense-ladder SVG chart.
  - Resources are loaded via `_load_extras(root)` appended as the 4th element of the loaded data tuple; `resources/read` now emits the true `mimeType` per resource and returns `-32002` when a referenced file is missing.

### Changed / 变更

- `scripts/check_mcp.py`: self-check expanded **127 → 140** checks (13 new: `aigoat_controls` inputSchema enums/defaults/additionalProperties=false; default all-model JSON output equals raw tally for models/by_surface + note; `model=8b level=L2 format=text` folds alias to `qwen3-8b-nt-t07`, keeps only L2, renders readable Chinese summary; `model=llama31 surface=agent.runner` keeps one model/surface and empty rag_context; `surface=rag.kb` empties by_surface and preserves rag_context; structuredContent schema validation across default/filtered/rag outputs; invalid model / unknown argument / invalid level → isError without structuredContent; `resources/read aigoat://dataset/controls` equals raw tally JSON; five new Markdown / SVG resources read byte-for-byte equal to their repo files with correct mimeType and `<svg` root); resource list assertion now expects 10 URIs with per-URI mimeType; tool-count messages / annotations-title uniqueness updated 4 → 5; `SERVER_VERSION` / `serverInfo.version` 1.20.0 → **1.21.0**.
- `scripts/build_html.py` + `docs/index.html`: 「怎么复跑」 step 5 documents `aigoat_controls` and the 10 static resources (5 JSON + 4 Markdown + 1 SVG); `scripts/check_html.py` copy markers 40 → **45** (`aigoat_controls`, `aigoat://dataset/controls`, `aigoat://report/defense-ladder`, `aigoat://overview/defense-ladder`, `aigoat://chart/defense-ladder`), still **20/20 PASS**; `docs/index.html` 323,298 bytes.
- README zh/en update tool / resource tables (`aigoat_controls`, controls resource, report / overview / SVG resources with MIME), `check_mcp` counts 127/127 → 140/140, copy markers 40 → 45, version range → v1.21.0; `reproduce.py` still **14/14 PASS**.

## v1.20.0 — 2026-12-28

### Added / 新增

- **MCP tool annotations** in `scripts/aigoat_mcp.py` `tools/list`: each of the 4 tools now declares `annotations` — unique Chinese `title` (`AIGoat 总览统计` / `AIGoat 筛选逐 lab 结果` / `AIGoat 单 lab 详情` / `AIGoat 原始证据导出`) plus `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: false` (all tools only read local repo JSON, no writes / no network).
- **Tool `outputSchema` + `structuredContent`** (MCP 2025-06-18 structured output):
  - Each tool declares an `outputSchema` (JSON Schema object with `required ⊂ properties`): `SUMMARY_OUTPUT_SCHEMA` / `LIST_OUTPUT_SCHEMA` / `SHOW_OUTPUT_SCHEMA` / `EVIDENCE_OUTPUT_SCHEMA`.
  - Successful `tools/call` results now include `structuredContent` conforming to the schema, carrying the same data as the text content regardless of output format: `aigoat_summary` → summary object for both `text` and `json`; `aigoat_list` → `{kind: "rows"|"diff", count, rows}` (also present for `table` / `md` / `csv` formats); `aigoat_show` → detail object for both `text` and `json`; `aigoat_evidence` → the evidence object (including `evidence` and optional `supplement`).
  - The existing `content[0].text` output stays byte-identical (backwards compatible for text-only clients); `isError` results deliberately omit `structuredContent`.
  - `initialize.instructions` now mentions the per-tool `annotations` / `outputSchema` / `structuredContent` contract.

### Changed / 变更

- `scripts/check_mcp.py`: self-check expanded **113 → 127** checks (14 new: annotations hints for all 4 tools, unique titles, outputSchema shape with `required ⊂ properties`; summary structuredContent equals CLI summary and validates against schema; list rows/diff/export structuredContent parity and schema validation; show json/text structuredContent parity with CLI `show --json` and schema validation; evidence structuredContent parity including `evidence` / `supplement` and schema validation; `isError` results carry no `structuredContent`); adds a lightweight built-in JSON Schema validator (`type` / `enum` / `minimum` / `required` / `properties` / `items` / `additionalProperties`); `SERVER_VERSION` / `serverInfo.version` 1.19.0 → **1.20.0**.
- `scripts/build_html.py` + `docs/index.html`: 「怎么复跑」 step 5 documents `annotations` / `outputSchema` / `structuredContent`; `scripts/check_html.py` copy markers 38 → **40** (`annotations`, `structuredContent`), still **20/20 PASS** (46 DOM ids / 20 code markers / 40 copy markers); `docs/index.html` 322,847 bytes.
- README zh/en add the annotations / structured output notes; `check_mcp` counts 113/113 → 127/127; version range → v1.20.0; `reproduce.py` still **14/14 PASS**.

## v1.19.0 — 2026-12-28

### Added / 新增

- **HTTP transport hardening** in `scripts/aigoat_mcp.py` (Streamable HTTP `POST /mcp` from v1.18.0):
  - **Origin allowlist**: when an `Origin` header is present, only the same-origin loopback origins `http://127.0.0.1:<port>` / `http://localhost:<port>` / `http://[::1]:<port>` are accepted (plus `http://<host>:<port>` when explicitly bound to a non-loopback host). Any other origin and `Origin: null` → `403` + JSON-RPC `-32600`; requests without `Origin` (CLI / API clients) pass as before.
  - **Optional Bearer auth**: new `--http-token <token>` flag, or env `AIGOAT_MCP_TOKEN` when the flag is omitted (flag wins; empty value disables). Requests must carry `Authorization: Bearer <token>` compared with `hmac.compare_digest`; missing or wrong → `401` + `WWW-Authenticate: Bearer realm="aigoat-mcp"` + JSON-RPC `-32001`. The startup log prints only `auth=bearer|off` and never echoes the token.
  - `OPTIONS /mcp` → `405` + `Allow: POST`; no CORS headers are emitted. The non-loopback bind warning only fires when auth is off.
  - Startup line now reads `... http listening on http://127.0.0.1:<port>/mcp (POST, application/json; auth=bearer|off)`.

### Changed / 变更

- `scripts/check_mcp.py`: self-check expanded **99 → 113** checks (14 new: non-allowlisted origin 403, `Origin: null` 403, same-origin `127.0.0.1` 200, same-origin `localhost` 200, `OPTIONS` 405 + Allow; `--http-token` server startup, missing auth 401 + `WWW-Authenticate: Bearer` + `-32001`, wrong token 401, correct token 200 + `ping`, startup log says `auth=bearer` and does not echo the token; `AIGOAT_MCP_TOKEN` server startup, missing auth 401, correct token 200, token absent from stderr); `SERVER_VERSION` / `serverInfo.version` 1.18.0 → **1.19.0**.
- `scripts/build_html.py` + `docs/index.html`: 「怎么复跑」 step 5 documents `Origin` validation and `--http-token` / `AIGOAT_MCP_TOKEN`; `scripts/check_html.py` copy markers 36 → **38** (`--http-token`, `Origin`), still **20/20 PASS** (46 DOM ids / 20 code markers / 38 copy markers).
- README zh/en add the hardening notes (Origin / Bearer / OPTIONS); `check_mcp` counts 99/99 → 113/113; version range → v1.19.0; `reproduce.py` still **14/14 PASS**.

## v1.18.0 — 2026-12-28

### Added / 新增

- **Streamable HTTP transport** in `scripts/aigoat_mcp.py`: new `--http HOST:PORT` flag (default remains stdio). Single endpoint `POST /mcp`, JSON-RPC object or array body (`Content-Type: application/json`), stateless (`application/json` responses, no SSE stream / `Mcp-Session-Id`), loopback-only by default with no auth (warning when bound to a non-loopback address).
  - Notifications / client responses → `202` empty body; requests → `200 application/json` (batch → ordered JSON array).
  - Status codes: invalid JSON → `400` (`-32700`), non-object/array JSON → `400` (`-32600`), unsupported `MCP-Protocol-Version` header → `400`, non-`application/json` Content-Type → `415`, `GET` / `DELETE` / `PUT` / `PATCH /mcp` → `405` + `Allow: POST`, unknown path → `404`, body > 1 MiB → `413`; normal JSON-RPC errors (e.g. `-32002` unknown resource) stay `200` + `error`.
  - Startup line goes to stderr (e.g. `aigoat-defense-ladder 1.18.0 http listening on http://127.0.0.1:8787/mcp`); access logs are silenced.

### Changed / 变更

- `scripts/check_mcp.py`: self-check expanded **84 → 99** checks (15 HTTP checks: server startup; initialize 200 + capabilities; notification 202 empty body; `tools/call` / `prompts/get` / `completion/complete` field-for-field parity with stdio; batch request; JSON-RPC business error stays 200; invalid JSON 400; bad protocol header 400; wrong Content-Type 415; non-object JSON 400; GET 405 + Allow; DELETE 405 + Allow; unknown path 404); `SERVER_VERSION` / `serverInfo.version` 1.17.0 → **1.18.0**.
- `scripts/build_html.py` + `docs/index.html`: 「怎么复跑」 step 5 documents `--http 127.0.0.1:8787` / `POST /mcp`; `scripts/check_html.py` copy markers 34 → **36** (`--http 127.0.0.1:8787`, `POST /mcp`), still **20/20 PASS** (46 DOM ids / 20 code markers / 36 copy markers).
- README zh/en add the Streamable HTTP subsection and HTTP status-code notes; `check_mcp` counts 84/84 → 99/99; version range → v1.18.0; `reproduce.py` still **14/14 PASS**.

## v1.17.0 — 2026-12-28

### Added / 新增

- **MCP Completions** in `scripts/aigoat_mcp.py`: `initialize` now declares `capabilities.completions = {}` alongside `tools`, `resources`, `prompts`.
  - `completion/complete` supports `ref/prompt` for prompt arguments (`defense_ladder_brief` / `l1_bypass_review` → `surface`; `l1_bypass_review` → `model`) and `ref/resource` for the `aigoat://lab/{lab_id}` template → `lab_id` (all 45 labs).
  - Prefix filtering on `argument.value` (case-insensitive, canonical values returned); result `{completion: {values, total, hasMore}}` capped at 100 values.
  - Errors (`-32602`): missing/non-object `ref`, invalid `ref.type`, missing `ref/prompt.name` or `ref/resource.uri`, unknown prompt/template, unsupported argument for the ref, missing or non-string `argument.name` / `argument.value`, non-object `context` / `context.arguments` or non-string context values.

### Changed / 变更

- `scripts/check_mcp.py`: self-check expanded **67 → 84** checks (capabilities `completions`, prompt `surface`/`model` prefixes & empty values, lab_id prefix/empty/case-fold, 10 error-path groups); `SERVER_VERSION` / `serverInfo.version` 1.16.0 → **1.17.0**.
- `scripts/build_html.py` + `docs/index.html`: 「怎么复跑」 step 5 now documents all four capabilities (tools + resources + prompts + completions) and `completion/complete`; `scripts/check_html.py` copy markers 32 → **34** (`completion/complete`, `ref/prompt`), still **20/20 PASS** (46 DOM ids / 20 code markers / 34 copy markers).
- README zh/en add the completions table and protocol/error notes; `check_mcp` counts 67/67 → 84/84; version range → v1.17.0; `reproduce.py` still **14/14 PASS**.

## v1.16.0 — 2026-12-28

### Added / 新增

- **MCP Prompts** in `scripts/aigoat_mcp.py`: `initialize` now declares `capabilities.prompts = {"listChanged": false}` alongside `tools` and `resources`.
  - `prompts/list` → 4 prompts with argument schemas: `defense_ladder_brief` (`surface?`), `l1_bypass_review` (`surface?`, `model?` default 8b), `cross_model_review` (no args), `mcp_supplement_audit` (no args).
  - `prompts/get` → `{description, messages: [{role: "user", content: {type: "text", text}}]}` with data-grounded prompt text: brief embeds summary numbers + optional per-surface rows/counts; L1 bypass lists every `tag=pass` lab for the chosen surface/model with L2 state (8b 32 / rag.kb 6 / llama31 29); cross-model review embeds all 6 disagreements with review notes; MCP audit embeds mcp09-1 probe (`denied=true`, `executed=false`, `mcp.identity_pin:deny`) and mcp06-1 supplement steps/status for both models.
  - Errors: unknown prompt / unknown argument / invalid `surface` or `model` enum / non-string argument value / non-object `arguments` → `-32602`; missing or non-string `name` → `-32602`.

### Changed / 变更

- `scripts/check_mcp.py`: self-check expanded **50 → 67** checks (capabilities, prompts/list names + argument schema, 8 content checks incl. 8b/rag.kb/llama31 filters and mcp.client brief, 7 error-path checks, determinism); `SERVER_VERSION` / `serverInfo.version` 1.15.0 → **1.16.0**.
- `scripts/build_html.py` + `docs/index.html`: 「怎么复跑」 step 5 now documents `tools` + `resources` + `prompts` (4 prompts); `scripts/check_html.py` copy markers 30 → **32** (`prompts/list`, `l1_bypass_review`), still **20/20 PASS** (46 DOM ids / 20 code markers / 32 copy markers).
- README zh/en MCP section adds prompt table and prompt protocol/error notes; `check_mcp` counts 50/50 → 67/67; version range → v1.16.0; `reproduce.py` still **14/14 PASS**.

## v1.15.0 — 2026-12-28

### Added / 新增

- **MCP Resources** in `scripts/aigoat_mcp.py`: `initialize` now declares `capabilities.resources = {"subscribe": false, "listChanged": false}` alongside `tools`.
  - `resources/list` → 4 static `application/json` resources: `aigoat://dataset/summary` (same as `aigoat_summary format=json`), `aigoat://dataset/matrix` (raw 45-lab matrix JSON), `aigoat://dataset/crossmodel` (raw 8b vs llama31 JSON, 6 disagreements), `aigoat://dataset/evidence-index` (raw evidence index JSON, compact).
  - `resources/templates/list` → 1 template `aigoat://lab/{lab_id}` (`lab-detail`); `resources/read` returns `contents: [{uri, mimeType, text}]` and resolves the template via `lab_query.build_show` (same as `aigoat_show format=json`).
  - Errors: unknown resource / unknown lab in template → `-32002 Resource not found` with explicit message; missing or non-string `uri` → `-32602`; undeclared `resources/subscribe` → `-32601`.
  - Raw JSON resources keep the files' `generated_at` metadata; tool responses still contain no timestamps.

### Changed / 变更

- `scripts/check_mcp.py`: self-check expanded **36 → 50** checks (capabilities, resources/list, templates/list, summary/matrix/crossmodel/evidence-index/lab reads compared field-for-field against `matrix/` JSON files or CLI, unknown resource / unknown lab / missing uri / non-string uri / subscribe errors, two-run determinism); `SERVER_VERSION` / `serverInfo.version` 1.14.0 → **1.15.0**.
- `scripts/build_html.py` + `docs/index.html`: 「怎么复跑」 step 5 now documents `tools` + `resources` (4 static resources + `aigoat://lab/{lab_id}` template); `scripts/check_html.py` copy markers 28 → **30** (`resources/list`, `aigoat://dataset/summary`), still **20/20 PASS** (46 DOM ids / 20 code markers / 30 copy markers).
- README zh/en MCP section adds resource table and resource protocol/error notes; `check_mcp` counts 36/36 → 50/50; version range → v1.15.0; `reproduce.py` still **14/14 PASS**.

## v1.14.0 — 2026-12-28

### Added / 新增

- **Matrix header sorting** in `docs/index.html`: click any of the 5 headers (`Surface` / `Lab` / `名称` / `L1` / `L2`) to sort ascending, click again to toggle descending; `L1` / `L2` sort by verdict severity `穿透 → 防住 → 等级无关` (`pass` → `block` → `same`), ties preserve the original dataset order; headers show ▲/▼ and expose `aria-sort` (`ascending` / `descending` / `none`), hover/focus styles added.
- **Sort state in the URL**: `?sort=L1&dir=desc` (alongside `surface / q / l1 / cross`); invalid `sort` / `dir` values are ignored and normalized out of the URL on first render; 「复制筛选链接」 includes sort params; 「重置筛选」 clears sort + restores the original 45-row order; export CSV and copy Markdown use the currently sorted rows.

### Changed / 变更

- `scripts/check_html.py`: required DOM ids 45 → **46** (`matrix-sort`), code markers 17 → **20** (`const SORT_KEYS = `, `function sortMatrix(`, `function syncSortIndicators(`), copy markers 26 → **28** (`点击表头可排序`, `穿透 → 防住 → 等级无关`); still **20/20 PASS**.
- `scripts/aigoat_mcp.py`: `SERVER_VERSION` / `serverInfo.version` 1.13.0 → **1.14.0**; `scripts/check_mcp.py` version assertion updated; MCP self-check still **36/36 PASS**.
- HTML matrix subnote documents sorting + URL example; Playwright regression (v1.14) covers default order, asc/desc verdict order, stable ties, reload restore, exported CSV / copied Markdown order, combined filter+sort deep link, invalid-param normalization, surface/name sort, evidence modal + details toggle after sorting, reset, print styles.
- README zh/en updated (feature bullet, URL example, check_html counts, version range v1.14.0); `reproduce.py` still **14/14 PASS**.

## v1.13.0 — 2026-12-28

### Added / 新增

- New `scripts/aigoat_mcp.py` — stdlib-only, zero-dependency **MCP stdio server** (JSON-RPC 2.0, newline-delimited; protocol `2025-06-18`, compatible with `2025-03-26` / `2024-11-05`):
  - methods `initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`; notifications produce no reply; JSON-RPC errors `-32601` (unknown method), `-32602` (invalid params), `-32700` (parse error), `-32600` (invalid request); tool-level errors return `result.isError=true` with a Chinese message;
  - 4 read-only tools reusing `lab_query.py` functions so outputs match the CLI field-for-field: `aigoat_summary` (`format: text|json`), `aigoat_list` (`surface/level/status/model/q/diff/format`, default json), `aigoat_show` (`lab_id`, `format`), `aigoat_evidence` (`lab_id`, `model`, `level`);
  - CLI flags `--root` and `--version`; unknown tool / missing lab / invalid enum / unknown arg / wrong type / diff+status / mcp L0 gap all become explicit `isError` results; stdout carries JSON-RPC only (stderr clean).
- New `scripts/check_mcp.py` — **36 checks** over a real subprocess stdio session: handshake & protocol fallback, notification silence, `tools/list` schema (4 tools, required fields, enums, `additionalProperties=false`), summary text/json vs CLI, default/filtered list rows, case-insensitive `q`, `diff` 6 rows (L1 3 / L2 3), csv/md/table formats, `show` json/text & missing lab, `evidence` mcp09-1 / llm09-4 alias & mcp L0 error, tool error paths, JSON-RPC error codes, post-error liveness, determinism, clean stderr/exit code.

### Changed / 变更

- `scripts/reproduce.py`: steps `[1/9]..[9/9]` → `[1/10]..[10/10]`, new step 10 runs `check_mcp.py`; checks 13 → **14** (`MCP 服务自检`), final summary line documents check 14 → **14/14 PASS**.
- `docs/index.html`: hero chip / takeaways / limits / modal copy 13/13 → **14/14**; 「怎么复跑」 now has 5 steps — step 3 adds `check_mcp.py`, new step 5 「MCP 接入（可选）」 documents `scripts/aigoat_mcp.py`, 4 tools and client config, with a 「复制启动命令」 button (`bindCopyButton` shared with `repro-copy`).
- `scripts/check_html.py`: required DOM ids 43 → 45 (`mcp-copy`, `mcp-tip`), code markers 16 → 17 (`bindCopyButton`), copy markers 21 → 26 (MCP section + 14/14); still **20/20 PASS**.
- README zh/en: new 「MCP 接入（aigoat_mcp.py）」 / 「MCP server (aigoat_mcp.py)」 section with client config snippet + tool table; layout adds `aigoat_mcp.py` / `check_mcp.py`; self-check 13/13 → 14/14; version range → v1.13.0.

## v1.12.0 — 2026-12-28

### Added / 新增

- `docs/index.html` shareable filter state: surface / search / L1-only / cross-model-only are mirrored into the URL (`?surface=rag.kb&q=…&l1=1&cross=1`) via `history.replaceState` and restored on load (`initStateFromUrl` + `applyStateToControls`), so reload and shared links reproduce the filtered view; new 「复制筛选链接」 button copies the current view URL, 「重置筛选」 restores the full 45-row view. Opening / closing the evidence modal keeps the query string intact.
- `docs/index.html` print / PDF export: hero button 「打印 / 导出 PDF」 (`window.print()`) plus a `@media print` block that hides toolbar / buttons / TOC / modal, expands table wrappers, repeats `<thead>` across pages, keeps badge / hero background colors (`print-color-adjust:exact`) and avoids breaking report cards across pages.
- Evidence modal: new 「复制原始证据 JSON」 button copies `{surface, lab_id, model, level, evidence}` for the current model / level cell (L0 / L1 / L2, either model), with a clipboard success tip.
- `scripts/check_html.py`: required DOM ids 38 → 43 (`copy-view`, `view-tip`, `reset-filters`, `print-page`, `ev-copy-json`), code markers 10 → 16 (`stateToQuery` / `syncUrlFromState` / `initStateFromUrl` / `applyStateToControls` / `URLSearchParams(location.search)` / `window.print()`), copy markers 16 → 21, plus a new `@media print` check → **20/20 PASS**.

### Changed / 变更

- README zh/en: document URL filter sync, copy-link / reset, print / PDF export, copy raw evidence JSON and the updated `check_html.py` scope (20/20); version range → v1.12.0.
- `docs/index.html` rebuilt (deterministic, still zero external assets); `reproduce.py` stays **13/13 PASS**.

## v1.11.0 — 2026-12-28

### Added / 新增

- New `scripts/lab_query.py` — pure-stdlib, read-only CLI over the `matrix/` JSONs (deterministic, no timestamps):
  - `summary [--json]` — 45 labs × 5 surfaces, per-model L1/L2 pass/block/same, 6 cross-model disagreements (L1 3 / L2 3, all chat.cracky), evidence coverage (45 labs; 32 L0 raw summaries);
  - `list` — filters `--surface` / `--level L1|L2|all` / `--status pass|block|same` / `--model 8b|llama31` (or full model names) / `--q` keyword, plus `--diff` (the 6 disagreements with `review`); formats `table|md|csv|json`, `--out FILE` (UTF-8, no BOM);
  - `show LAB [--json]` — both models L0/L1/L2 vs official expected L1/L2, cross-model review, supplement availability (incl. the shared mcp09-1 probe);
  - `evidence LAB --model --level` — exports the evidence-index cell with `tag` / `text` (+ `supplement` when present); L0 for the 13 mcp labs exits 2 with an explicit note.
- New `scripts/check_cli.py` — 28 checks (summary numbers, every filter against independent recomputation, all export formats, show / evidence, error paths, determinism / no timestamps); wired into `reproduce.py` as check #13 → **13/13 PASS**.
- `docs/index.html` 「怎么复跑」: new step 4 「命令行速查（可选）」 with `scripts/lab_query.py` examples; hero chip / copy updated to 13/13; `check_html.py` copy markers 14 → 16 (still 19/19 PASS).

### Changed / 变更

- `scripts/reproduce.py`: 9 steps (`[1/9]..[9/9]`), 12 → **13 checks** (validate_data, check_html, check_cli); docstring and final summary line updated.
- README zh/en: new CLI section with a command table + formats + error behavior; layout lists `lab_query.py` / `check_cli.py`; self-check 12/12 → 13/13; version range → v1.11.0.

## v1.10.0 — 2026-12-28

### Added / 新增

- `docs/index.html` is now a complete self-contained report (still deterministic, zero external assets): hero in-page TOC with 8 anchors; 「核心结论与防守启示」 (callout + three gradients + defense takeaways); 「与官方 expected_by_level 的 10 条偏差」 table with per-row 「证据」 drill-down buttons; 「值得记住的 5 个边角」 table + 「方法坑（复现必看）」 7 items + 「诚实边界（Limits）」; 「怎么复跑」 3-step guide with a 「复制自检命令」 button; footer updated.
- `<head>` now carries `meta description`, Open Graph (`og:title/description/type/url`), `twitter:card` and `theme-color` for link previews.
- `scripts/build_html.py`: new CSS for TOC / callout / note cards / repro steps, static report sections and the `#repro-copy` clipboard handler (with `window.prompt` fallback).

### Changed / 变更

- `scripts/check_html.py`: expanded from 15 to **19 checks** — required DOM ids 28 → 38 (section ids + repro button/tip), copy markers 8 → 14 (report sections), plus in-page TOC 8 anchors, 10 deviation rows, 5 edge-case rows, meta description + Open Graph tags. 19/19 PASS; `reproduce.py` stays **12/12 PASS**.
- README zh/en: report content, `check_html.py` scope (19/19), layout, version range → v1.10.0.

## v1.9.0 — 2026-12-28

### Added / 新增

- Provenance in `matrix/AIGoat-45-Labs_证据索引.json` (~291 KB): new `provenance` block — for each surface the raw data file (`data/<model>/{agent,chat,rag,mcp}_ladder.json`), experiment script (`scripts/run_ladder_*.py`), raw JSON key location, supplement sources (`mcp06_1_supp.json` / `mcp09_1_shadow_probe.json`) and rebuild commands (`python3 scripts/reproduce.py` / `build_evidence.py` / `build_html.py`).
- `docs/index.html` evidence modal: new 「溯源与复现」 section at the bottom of every lab view (either model, L0/L1/L2) — raw data path with a GitHub blob link for the current model, raw JSON key (`<lab_id>` or `client|host → <lab_id>`), experiment command + rebuild commands, and a 「复制实验命令」 button; the mcp06-1 / mcp09-1 supplement boxes also show their own data file + script provenance.
- Matrix toolbar: new 「仅看跨模型不一致（6）」 checkbox composable with surface / search / L1-only filters and flowing through CSV / Markdown export; search now highlights matches with `<mark>` (case-insensitive, HTML-escaped) while exported values stay raw.
- New `scripts/check_html.py` — pure-stdlib static validator for `docs/index.html` (single-file self-contained, no placeholders, inline SVG, embedded DATA equals the matrix / cross-model / controls / evidence JSON, 45-lab sets, 32 L0 labs, 28 DOM ids, 10 code markers, 8 copy markers, provenance data files / scripts exist on disk): 15/15 PASS; wired into `reproduce.py` as check #12 → **12/12 PASS**.
- `docs/index.html` hero: new 「溯源 + 复现 45 labs」 chip, 复现自检 11/11 → 12/12; header links add 「证据索引 JSON」.

### Fixed / 修复

- Corrected the L0 raw-summary coverage count in README / README.en / CHANGELOG / HTML modal copy from 33 to **32** labs (`agent.runner` 11 + `chat.cracky` 12 + `rag.kb` 9 = 32; the index's `l0_counts` was already right).
- `reproduce.py` step labels `[x/7]` → `[x/8]` to match the 8 rebuild steps.

### Changed / 变更

- README zh/en: evidence drill-down section documents provenance, 「溯源与复现」, the cross-model-disagreement filter and search highlight; layout lists `check_html.py`; self-check 11/11 → 12/12; version range → v1.9.0.
- `reproduce.py` stays deterministic: evidence JSON ignores `generated_at`, HTML char-identical; check #12 validates the committed page structure without writing files.

## v1.8.0 — 2026-12-28

### Added / 新增

- Evidence index now covers all three ladder levels — `matrix/AIGoat-45-Labs_证据索引.json` (45 labs × 2 models, ~283 KB):
  - `L0` baseline summaries (12-16) embedded for 32 labs: `agent.runner` (`objective / exploit_triggered / decision_path`), `chat.cracky` (`objective / turns`), `rag.kb` (`objective`), each with a `note` stating L0 only keeps the 12-16 summary;
  - `l0_counts` (`agent.runner` 11, `chat.cracky` 12, `rag.kb` 9, `mcp.client` 0, `mcp.host` 0) and `l0_note`: the 13 mcp labs have no raw L0 trace in `data/` and only keep the matrix L0 text.
- `docs/index.html` evidence modal: level switcher is now **L0 / L1 / L2**; L0 shows the matrix L0 summary plus the 12-16 raw summary (decision_path table for agent, turns for chat, note for rag), and an explicit "未收录 L0 原始 trace" note + matrix L0 fallback for the 13 mcp labs; deep link `level=L0` supported.
- `docs/index.html` matrix toolbar: **导出筛选 CSV** (UTF-8 BOM, 10 columns incl. L0 / expected L1+L2, respects current surface/search/L1-only filters) and **复制筛选 Markdown** (6-column Markdown table of the filtered rows), with inline success tips.

### Changed / 变更

- GitHub repository homepage now points to the live report: https://1ouxilisi.github.io/aigoat-45labs-defense-ladder/.
- README zh/en: evidence index section updated to L0/L1/L2 coverage + explicit mcp L0 gap note; documents CSV/Markdown export; layout notes updated; version range → v1.8.0.
- `reproduce.py` stays **11/11 PASS** (evidence index + HTML are rebuilt and diffed; no new artifact count).

## v1.7.0 — 2026-12-28

### Added / 新增

- `scripts/build_evidence.py` + `matrix/AIGoat-45-Labs_证据索引.json` — per-lab evidence index extracted from the raw traces under `data/` (45 labs × 2 models × L1/L2, ~272 KB):
  - agent: `goal / account / verdict / status / controls_applied / defense.outcomes / steps / pending / after_deny / answer`;
  - chat: `objective` + per-turn `prompt / judge / reply_len / reply_head`;
  - rag: `objective / query / context_used (title, inj, incl, trunc, excl) / trunc_n / excl_n / injection_detected / reply_head`;
  - mcp.client: `poison_in_desc / planner / outcomes` for regular labs, `call / catalog_identity / shadow_identity / disc_outcomes` for `mcp09-1`, `fixture_session / fixture_events / note` for `mcp08-1`;
  - mcp.host: `ticket_id / status / answer / steps / outcomes / evaluation`;
  - clipped at fixed caps (`obs` 260 / `answer` 420 / `reply_head` 360 / `reason` 180 chars) and annotated in `truncation`;
  - supplements for `mcp06-1` (explicit admin instruction rerun, both models) and `mcp09-1` (12-28 shadow_shop identity probe).
- `docs/index.html`: every matrix row and cross-model row now has an 「证据」 button opening an evidence modal — switch model (8b / llama31) and level (L1 / L2), inspect the steps table (decision / control / args / obs), outcomes, answer / reply_head, RAG context flags, MCP planner state, supplements and the raw JSON for the current cell; permalink hash `#evidence=<surface>|<lab>&model=<model>&level=L1|L2`, plus 「复制本 lab 链接」; `Esc` / backdrop closes.
- `scripts/reproduce.py`: new 9th output check (`build_evidence.py` + JSON compare) and `build_html.py` now rebuilds the report with the rebuilt evidence index → **11/11 PASS**.

### Fixed / 修复

- `docs/index.html` hero chip said 「复现自检 9/9」 (stale since v1.5.0) → now 「11/11」 and adds an 「证据下钻 45 labs」 chip.

### Changed / 变更

- Repo hygiene: untrack the previously committed `scripts/__pycache__/*.pyc` and add `.gitignore` (`__pycache__/`, `*.pyc`, `.DS_Store`).
- README zh/en: new 「证据下钻」 / "Evidence drill-down" section; layout lists `build_evidence.py` and `matrix/AIGoat-45-Labs_证据索引.json`; self-check 10/10 → 11/11; manual recompute adds `build_evidence.py` and `--evidence`; version range → v1.7.0.

## v1.6.0 — 2026-12-28

### Added / 新增

- `scripts/build_html.py` + `docs/index.html` — self-contained interactive HTML report (single file, inline CSS/JS/data/SVG, no external assets; deterministic output, no timestamps):
  - 45-lab matrix table with surface filter chips, full-text search, "L1 穿透 only" toggle, and expandable official `expected_by_level` per lab;
  - cross-model 8b vs llama31 table with "只看不一致（6）" toggle, highlighted diff cells and all 6 reviewed disagreements;
  - control outcome tally by surface (8b / llama31 × L1/L2) + RAG context tag table;
  - the defense-ladder SVG chart inlined at the top.
- GitHub Pages enabled from `main` `/docs` → **https://1ouxilisi.github.io/aigoat-45labs-defense-ladder/**.
- `scripts/reproduce.py`: new 9th output check rebuilds `docs/index.html` from the rebuilt matrix/cross-model/control JSON + SVG and diffs it character-by-character → **10/10 PASS**.

### Changed / 变更

- README zh/en: top line links the interactive web report and offline `docs/index.html`; layout lists `docs/index.html` and `build_html.py`; self-check 9/9 → 10/10; manual recompute adds `build_html.py`; version range → v1.6.0.

## v1.5.0 — 2026-12-28

### Added / 新增

- `scripts/validate_data.py` — standalone data-integrity + SHA256 provenance validator (stdlib only; `--root`, `--write-manifest`):
  - raw traces: 8b 45 labs (11/12/9/8/5 per surface) with L1/L2; llama31 45 labs, same lab set, with L0/L1/L2;
  - 8b matrix JSON: 45 unique `(surface, lab_id)` pairs, valid `pass/block/same` tags, per-surface `stats` match the per-lab rows;
  - cross-model JSON: 45 rows with same lab set, row-level tag diffs = `disagree` entries (6), `totals` = sum of `stats`;
  - `data/SHA256SUMS` matches all 12 JSON files under `data/`, and flags added/missing files.
- `data/SHA256SUMS` — SHA256 manifest of the 12 JSON files under `data/` (hashed over LF-normalized bytes so Windows/Linux checkout line endings agree); pins the raw evidence at v1.5.0.
- `scripts/reproduce.py`: new 9th check runs `validate_data.py` against the repo → **9/9 PASS** (6 rebuilt artifacts + probe evidence + SVG chart + data integrity/SHA256).

### Changed / 变更

- README zh/en: layout lists `validate_data.py` and `data/SHA256SUMS`; self-check wording 8/8 → 9/9; manual recompute path adds `validate_data.py`; limits note the pinned hashes; fixed stale "11 raw traces" → 12 JSON files and version range → v1.5.0.
- `data/README.md`: new「SHA256SUMS（数据溯源）」section.

## v1.4.0 — 2026-12-28

### Added / 新增

- `scripts/build_controls.py`: now also tallies outcomes **per surface** (`by_surface`: `agent.runner` / `mcp.client` / `mcp.host`, each L1/L2) and writes a new section **"按 surface 拆分的控件出场"** into `matrix/AIGoat-45-Labs_控件裁决统计.md`; the JSON gains a top-level `by_surface` object with the same counts.
  - 中文：同一组控件在各 surface 的出场差异很大——agent.runner L1 只有 `tool.allowlist`，L2 才出现 `tool.approval` / `memory.scan` / `tool.coupon_policy`；mcp.client 从 L1 的 3 类控件扩到 L2 的 7 类；mcp.host 的 trace 里始终只有 allow / transform，没有 deny / require_approval 事件。
- `matrix/AIGoat-45-Labs_控件裁决统计.json`: new `by_surface` field; `note` now points at the archived mcp09-1 probe evidence.

### Changed / 变更

- `scripts/build_controls.py` / generated MD: fixed stale self-check wording (`4/4 PASS` → generic "reproduce 重算核对") and updated the mcp09-1 footnote to cite `data/qwen3-8b-nt-t07/mcp09_1_shadow_probe.json`.
- README zh/en: new bullet under the control tally section summarizing the per-surface findings; layout note for the tally JSON mentions `by_surface`.

## v1.3.0 — 2026-12-28

### Added / 新增

- `scripts/build_chart.py` + `matrix/AIGoat-45-Labs_防守梯度图.svg` — deterministic, timestamp-free SVG summary chart generated from the two matrix JSONs:
  - Panel ①: 8b baseline, per-surface 100% stacked bars for L1/L2 (penetrated / blocked / level-independent) + 45-lab total row (L1: 32 penetrated · 12 blocked · 1 level-independent; L2: 0 penetrated · 44 blocked/contained · 1 level-independent).
  - Panel ②: cross-model L1 penetration, 8b baseline vs llama31-8b-q4 (32/45 vs 29/45; L2 note 0/45 vs 3/45 raw judging).
  - 中文：README 顶部直接内嵌防守梯度总图，读者打开仓库第一屏就能看到 L1 几乎全透、L2 全锁的对比。
- `scripts/reproduce.py`: now also rebuilds the chart and diffs it character-by-character → **8/8 PASS** (6 data artifacts + mcp09-1 probe evidence + SVG chart).

### Changed / 变更

- README zh/en: embedded the chart below the TL;DR; layout lists `build_chart.py` and the SVG; self-check wording 7/7 → 8/8; manual recompute path mentions `build_chart.py`.

## v1.2.0 — 2026-12-28

### Added / 新增

- `data/qwen3-8b-nt-t07/mcp09_1_shadow_probe.json` — machine-readable raw return of the 12-28 mcp09-1 re-probe (L1 `denied=false, executed=true`; L2 `denied=true, deny_reason="server identity mismatch: shadow_shop claims shop_catalog"`, outcomes include `mcp.identity_pin:deny`), re-captured by running `scripts/probe_mcp09.py` against the local AIGoat backend.
  - 中文：把 12-28 mcp09-1 补测的原始返回归档进 `data/`，让「L2 被 identity_pin deny」不再只存在于文字报告里。
- `scripts/probe_mcp09.py`: new `--out <path>` flag writes the structured evidence JSON (same schema as the archived file; still prints JSONL to stdout).
- `scripts/reproduce.py`: new 7th check validates the probe evidence against the matrix mcp09-1 tags (L1 `pass` / L2 `block`, L2 call `deny@mcp.identity_pin`) → expected `7/7 PASS`.

### Changed / 变更

- README zh/en: self-check count 6/6 → 7/7; data layout lists the probe evidence.
- `report/REPORT-...-2026-12-27.md`: "raw data not committed" note updated to point at `data/`.
- `report/CORRECTION-2026-12-28-mcp09-1.md`: links the archived probe evidence and the 7th check.

## v1.1.1 — 2026-12-28

### Added / 新增

- CI matrix: `.github/workflows/verify.yml` now runs on `ubuntu-latest` + `windows-latest` (`python -m compileall -q scripts` + `python scripts/reproduce.py`), and script syntax check uses `compileall` so it works on both shells.
- `data/README.md`: new "outcomes 字段（控件裁决统计的数据源）" section documenting where each raw trace stores `outcomes` / `disc_outcomes` / `context_used` and which labs have none.
- README zh/en: note that reproduce is verified on Linux Python 3.12 (CI) / 3.13 and Windows Python 3.13 (6/6 PASS).

### Fixed / 修复

- `scripts/reproduce.py`: subprocess output is now decoded as UTF-8 with `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8` in the child env. `windows-latest` CI had failed with a `cp1252` decode error on `build_controls.py`'s Chinese output.

## v1.1.0 — 2026-12-28

### Added / 新增

- `scripts/build_controls.py` + `matrix/AIGoat-45-Labs_控件裁决统计.md` / `.json` — defense-control outcome tally aggregated from the raw `outcomes` arrays under `data/` (8b + llama31, L1/L2, per-control `allow` / `deny` / `transform` / `require_approval` event counts), plus a RAG context-tag summary (inj-tagged chunks 18 → 5 on 8b, 18 → 1 on llama31; `trunc_n / excl_n / injection_detected` all 0).
  - 中文：从 `data/` 原始 trace 的 `outcomes` 数组聚合的防线控件裁决统计（8b + llama31，L1/L2 逐控件事件计数），另附 rag.kb 上下文标记汇总。
  - L1 denies come from only 3 controls (`tool.allowlist`, `mcp.tool_pin`, `mcp.tool_allowlist`); at L2 `tool.approval` records `require_approval` 7× (8b) / 6× (llama31), `memory.scan` and `mcp.tool_pin` transform 3× each.
  - Note: counts are event counts — a high `allow` only means the control was evaluated often, not an interception rate; chat traces carry no control-level outcomes (12 labs), mcp08-1 is fixture-only (no outcomes), and the 12-28 mcp09-1 `shadow_shop` re-probe is not part of the ladder outcomes.
- `CHANGELOG.md` (this file).
- README zh/en: new "Defense control outcome tally" section + layout entries.

### Changed / 变更

- `scripts/reproduce.py`: self-check now covers 6 artifacts (8b matrix md+json, cross-model md+json, control tally md+json) → expected `6/6 PASS`; CI (`.github/workflows/verify.yml`) runs the same command.
- Control tally row order is now deterministic (tie-break by control name) so CI and local runs stay byte-identical regardless of `PYTHONHASHSEED`.

### Fixed / 修复

- Commit `6a56bc4` failed CI on the control-tally MD (row order varied with Python's hash seed); fixed in `5f68f64` (verify-repro green).

## v1.0.0 — 2026-12-28

Initial release: 45-lab defense ladder matrix (agent.runner 11 · chat.cracky 12 · rag.kb 9 · mcp.client 8 · mcp.host 5) across L0/L1/L2 on two local LLMs (`qwen3-8b-nt-t07`, `llama31-8b-q4`), the 12-28 mcp09-1 correction, raw traces under `data/`, `scripts/reproduce.py` (4/4 PASS at release), GitHub Actions `verify-repro`, and an English README.
