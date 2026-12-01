# 阅读15｜文献知识图谱构建 — 提交说明

## 一句话

交付可被 Agent 加载的 Skill `literature-knowledge-graph` v1.0.0：把论文（JATS XML / 段落 JSON）变成**带句子级证据锚点的实体—关系图谱**，包含跨篇对齐与不合并记录、可执行查询、增量更新，以及 JSON/JSONL/DOT/Mermaid/SVG/PNG/TriG/JSON-LD 导出，并已在两篇真实 CC BY 4.0 论文上跑通、完成平台提交。

## 平台提交

| 字段 | 值 |
|---|---|
| Challenge | `product-arena-10-760d1a0b`（阅读15｜文献知识图谱构建） |
| Attempt | **129903** |
| status | submitted |
| bundleStatus | **ready**，`valid=true`，`completeness=1.0`，`errors=[]` |
| scorecard | executability 1.0 / packaging 1.0 / trace_quality 1.0（trace score 1.0，0 warning） |
| trace | 27 个 typed steps，9 对 tool_call/tool_result，成本 0.054 USD，stdout anchor 命中 |
| GitHub | https://github.com/Sumnesoon/bohrium-reading-15-knowledge-graph （未登录可读，已核验 raw 200） |
| 提交包 | `submission-package.zip`（421 KB，73 条目） |

评分策略为 `human_review_only`，平台分数保持 0/queued 属正常；实际结果由平台用官方 3 个案例运行 Skill 后人工评审。

## 交付物

| 内容 | 路径 |
|---|---|
| Skill 包（安装物） | `submission/` — 31 个文本文件、618 KB（限额 50 文件 / 500 KB 单文件 / 2 MB 总量） |
| Skill 说明 | `submission/SKILL.md`（用途、触发、输入输出、6 步流程、质量门、异常处理、契约映射、维护） |
| 脚本 | `submission/scripts/{kg_common,kg_parse,kg_extract,kg_graph,kg_render,kg_tool,self_test}.py` |
| 词表/schema | `submission/assets/`（8 类实体、14 类关系、对齐规则、node/edge/graph schema、查询模板、result 模板） |
| 方法文档 | `submission/references/`（数据模型、关系词表、证据与溯源、对齐政策、查询手册、边界与失败） |
| 用法/评审 | `submission/USAGE.md`、`submission/REVIEWER_GUIDE.md`、`examples/minimal/`（示例输出标注 EXAMPLE） |
| 真实运行证据 | `out/demo/`（result/graph/queries/validation/alignment/conflicts/provenance/图/manifest） |
| 演示语料与工具 | `demo/input/`、`tools/build_demo_case.py`、`tools/refine_demo.py` |
| 自检 | `python submission/scripts/self_test.py` → **50 passed / 0 failed** |

## 题目四个考核点 → 机制

| 考核点 | 机制 | 可复核证据 |
|---|---|---|
| **抽得准** | 封闭实体词表；每个节点必须有 mention 证据；标签必须能在自身引文中逐字找到（V09）；方法名需模型形状或方法语境才保留 | `validation.json` V09；`nodes.jsonl` |
| **连得对** | 封闭关系词表 + 端点类型约束 + 线索（cue）校验；方向必填；比较/度量类关系必须写 `condition` 与 `condition_reported`；共现不算关系（同一句每对实体最多一条、距离 ≤160 字符、每句 ≤3 条） | V04/V06/V10–V14；`references/relation-vocabulary.md` |
| **对得齐** | 候选按论文拆成 per-source 成员；合并规则 M1–M5（同键、文中缩写、通用后缀、别名表、指标同义）；不合并规则 S1–S6（类型冲突、缩写展开冲突、result 永远按篇作用域、实例守卫、条件作用域、待定）；每次合并/拒绝都带两侧证据与规则 id | `alignment.json`（4 处跨篇合并，含两侧 evidence）；`conflicts.json` |
| **查得到、回得去** | 9 个查询算子（by_label / neighbors / edges_between / path / filter / conflicts / evidence_audit / cross_paper / coverage），每次返回子图 + 每条证据 + `undetermined`；`start/end` 索引归一化段文本，`paragraph_text[start:end]==quote` 由 validate 复算 | `queries.json`；V07/V08；`REVIEWER_GUIDE.md` 第 3 节 |

## 真实演示运行（非正式案例）

- 论文（均 CC BY 4.0，独立两篇）：`10.7717/peerj-cs.2311`、`10.3390/e28010069`
- 132 段 / 531 句；规则草稿 131 节点 / 18 边；Agent 精修后 **90 节点 / 14 边**
- **266 条引文全部 verified，0 repaired，0 unverified**；validation **22/22 通过、0 warning**
- 6 个自动查询中 5 个 answered、1 个 empty 且带原因；图 `graph.png`（Pillow）+ `graph.svg`
- 可靠性：同一输入重复运行 `graph.json` 字节一致（self_test 中断言）
- 跨篇：TACRED / BERT / F1 / MAP 等概念节点带两篇各自证据；结果节点（F1 91.2、F1 72.4 等）按篇作用域，不跨篇合并

## 相对基线的增益设计（平台会做同条件对照）

- 一条命令产出**已校验**的图谱（含证据、查询、导出、`result.json`），Agent 只需做 6 类语义判断，而不是从零摘录、手动合并、手工回查
- 证据不靠自述：引文偏移由脚本复算，改写成转述会被降级为 `repaired` 或判 `unverified`
- 合并/不合并/冲突都有机器可读记录，减少重复合并与返工；增量更新保留既有编号（self_test 断言 `preserved_ids`）
- 契约自适应：`output_contract` 字段名不同也能填（`entities/relations/query_results/citations` 已在 self_test 验证），未知字段留 null 并列入 `contract_unmapped`

## 诚实边界

1. 提交的是 Skill，不是平台三案例的预制答案；三案例结果由平台运行 Skill 产生。
2. 本作品不是论文数值复现，不声称任何论文指标被复现（`characterization.json` 第一处 deviation 明文）。
3. 演示语料未产生跨篇数值冲突：第二篇论文的分数只在 JATS 表格中，Skill 把表格行作为证据暴露，但不在缺少表头归属时把单元格变成数字；冲突机制由自检夹具验证并写入边界说明。
4. PMC JATS 无 `<p id>`：段落 id 为「章节+序号」并逐段记录 `paragraph_id_origin`；**不是 PDF 页码**，代码与校验都禁止把自建页码称原页码（V17）。
5. 表格数值、扫描版 PDF、行内公式线性化（如 `1 × 10−5`）等限制逐条写在 `references/limits-and-failures.md`，不猜测、不补造。

## 复现步骤

```bash
cd submission
python scripts/self_test.py                 # 50 checks
python scripts/kg_tool.py check --package .  # 包限额 + frontmatter + 语法
cd ..
python scripts/kg_tool.py run --case demo/input/case.json --input demo/input \
  --work work/demo --output out/demo        # 等价于 submission/scripts/kg_tool.py
python tools/refine_demo.py                 # Agent 精修（写 work/demo/graph_refined.json）
python submission/scripts/kg_tool.py finish --case demo/input/case.json \
  --work work/demo --output out/demo --graph work/demo/graph_refined.json
```

---

## 重交记录（2026-12-01，按平台“未收到提交包”提示修正）

| attempt | 提交方式 | Worker 预检 | 结果 |
|---|---|---|---|
| 129903 | 平台 API 直传 | Worker 从未收到 | 作废 |
| 130911 | Playground CLI + 自建 ARM zip | 拒绝 `outputs/edges.jsonl`（`.jsonl` 不支持） | 失败 |
| 130918 | CLI | 拒绝 `outputs/evidence-panel.png`（`.png` 不支持） | 失败 |
| 130962 | CLI | 拒绝 `outputs/result.json`（>500 KB） | 失败 |
| 130982 | CLI | 拒绝 `outputs/` 缺顶层 `SKILL.md` | 失败 |
| 130984 | CLI（outputs=Skill 树） | 拒绝 `outputs/VERSION`（无扩展名） | 失败 |
| **130986** | **CLI（outputs=Skill 树，全 `.md/.json/.py/.txt`）** | **通过预检**，`stage=received`、`worker=evaluating` | **进入正式评测** |

关键修正：
1. 交付走 `playground submit --outputs ... --trace <真实会话轨迹>`，bundle 由 CLI 打包并直接送 Worker（`worker_api_base`），不再用平台 API 直传。
2. `outputs/` 顶层必须是 `SKILL.md`：提交目录即 Skill 本体（`SKILL.md` + `scripts/` + `assets/` + `references/` + `examples/` + 说明文档 + 演示 `result.json`）。
3. 受支持资源类型只有文本：`.json` / `.md` / `.py` / `.txt`；`.jsonl`、`.png`、`.dot`、`.mmd`、`.trig`、`.jsonld`、`.svg`、无扩展名文件都不接受 → 图与 `.jsonl` 改为运行时生成（GitHub 留档）。
4. 单文件 ≤ 500 KB：`result.json` 改为紧凑投影（节点只保留首条证据，完整记录在运行时 `graph.json` 中），演示运行 284 KB。
5. 轨迹：本会话 `session.v4.jsonl.zstd` 导出为 conversation-record JSONL（`playground trace validate` → `valid=true`），非手写。

---

## 2026-12-01 重交排查记录（平台 judge 侧）

首次反馈“未收到提交包”已定位并修复：改为 `playground submit` 由 CLI 打包并直传 Worker。
此后逐轮按 Worker 预检修正**提交格式**，最终预检通过、ingress 正常，但 Harbor verifier
仍在评测阶段抛 `RuntimeError`。

| attempt | 提交结构 | 结果 |
|---|---|---|
| 129903 | 平台 API 直传 ARM zip | Worker 未收到 |
| 130911 | CLI + 自建 zip（outputs 含 `.jsonl`） | 预检：`.jsonl` 不受支持 |
| 130918 | CLI + `--skill`（outputs 含 `.png`） | 预检：`.png` 不受支持 |
| 130962 | CLI + `--skill`（outputs 含 `result.json` 793 KB） | 预检：单文件 > 500 KB |
| 130982 | CLI + `--skill`（outputs 无 SKILL.md） | 预检：outputs 缺顶层 `SKILL.md` |
| 130984 | CLI（outputs = Skill 树，含 `VERSION`） | 预检：无扩展名文件不受支持 |
| 130986 | CLI（outputs = Skill 树 + 演示结果，37 文件） | 预检通过 → `Standalone evaluation failed: RuntimeError` |
| 131056 | CLI（outputs = 纯 Skill 树，33 文件） | 预检通过 → `Standalone evaluation failed: RuntimeError` |
| 131993 | CLI + `--skill`（outputs = 证据 JSON） | 预检：outputs 缺顶层 `SKILL.md` |
| 132102 | CLI + `--skill`（outputs = Skill 树） | 已排队（排队 900+），待评测 |

两单已过预检的失败均相同：`STANDALONE_INGRESS ... copied: true` 之后
`Standalone evaluation failed: RuntimeError`，`harbor_status = evaluation_error`，
`harbor_errors = 0`，`countsTowardQuota = false`。同题讨论区 topic 107 已有其他选手报告
阅读15 自 11-23 起连续 9 次同签名失败（topic 112 阅读14、topic 110 写作08、topic 101 阅读01 同现象），
多题/多账号/多天出现，判断为评测侧（harbor-lbg verifier）异常，已按平台提示重交并等待。

包侧已核验：`outputs/` 顶层 `SKILL.md`；仅 `.md/.py/.json/.txt`；单文件 ≤ 500 KB；33 文件约 380 KB；
轨迹 `playground trace validate` = valid（399 事件，来自真实会话 `session.v4.jsonl.zstd`）；
`scripts/self_test.py` 50/50；`kg_tool.py check --package` 0 error。


## 2026-12-01 平台状态复核

Attempt 132102 与本地 2026-12-01 上传包的 SHA-256 一致。平台日志确认已将 33 个文件复制至 `/app/submission`，随后 standalone verifier 抛出 `RuntimeError`。截至本次核验，状态为 `pending_review`，执行状态为 `failed`，没有最终分数。此前已接收的 130986 与 131056 也出现相同的 verifier 错误。

本地重新运行双论文演示，得到 116 个节点、18 条边、317 条可定位引文，22 项校验通过，6 次查询中 5 次返回答案。50 项本地自检全部通过。公开仓库的 `demo/paper-audit/` 保留参数、数值和图表对照记录。
