# Agent 主循环对标评估与增量需求（OBS-03 / 流程项 / ECO-03）设计

> 状态：**部分实现**（ECO-03 已随 2026-12-15 落地；OBS-03 与 v2 精化未实现）｜2026-12-15
> 来源：Claude 官方文章《Building agents: when to fold subagents into your main agent loop》
> （claude.com/resources/articles/…/building-agents-when-to-fold-subagents-into-your-main-agent-loop，2026-12-15 评估）
> 关联：[`design-task-subagents.md`](design-task-subagents.md)（委派机制本体）、[`design-metrics.md`](design-metrics.md)（OBS-01 口径）、[`design-evaluation.md`](design-evaluation.md)（ECO-01/02）、[`release-checklist.md`](release-checklist.md)、[`roadmap.md`](roadmap.md) §8.8

## 1. 背景与评估结论

### 1.1 文章核心主张

Anthropic Applied AI 团队的实践文章，面向企业 agent 部署提出：

- **单 agent 循环 + skills + MCP 工具 + 按需知识库**，在质量、成本、延迟上经常同时优于「一个大 prompt」与「多 subagent 编排」两种方案（客户实测：单循环运行时间快约 **2 倍**）；
- subagent 只在满足三条硬条件时保留：①主循环因上下文膨胀出现**可测的性能下降**；②需要**并行处理且用完即弃的全新上下文**；③工具选择困难或系统提示词指令冲突；
- 上下文治理用**渐进披露**（平时只注入 skill/工具的简短描述，需要时才加载全文）；工具数超过 **30~50 个**后选择准确率退化，应按用户意图分组并延迟加载；
- 方法论：**先建 eval（10 个黄金样例起步）→ subagent 作为工具调用建立基线 → 一次只折一个 → 用 eval 数据裁决去留**；结论必须多次运行才作数（实测案例：合并 subagent 引入的回归 2 次运行仅复现 1 次）；
- 反面模式警示：按组织架构复制 agent（Conway 定律）、上下文跨 agent 传递丢细节（电话游戏效应）、规则无限累加互相冲突（Frankenprompt；Claude Code 针对更强模型删减了 **80%+** 系统提示词）、大量无人负责的重叠 subagent。

### 1.2 评估结论

**印证为主，增量为辅。** 逐条对标（§2）后，Orcsy 现有机制与文章实践高度同构，方向无需调整；
文章真正带来的增量收敛为三项小需求：

| 编号 | 名称 | 类型 | 改动面 | 定稿排期（2026-12-15 入路线图 §8.8） |
| :--- | :--- | :--- | :--- | :--- |
| OBS-03 | 委派效果遥测 | 代码级 | runlog 补一个委派事件 + metrics 口径 + 看板卡片 + 单测 | P3（不与 P2 大件抢主线，任意维护窗口可插入） |
| 流程项 | 模型升级提示词审计 | 流程级（零代码） | release-checklist.md 增补条件项 | 已生效（checklist 已随本批入库） |
| ECO-03 | 评测冷启动样例与多次运行指引 | 文档/模板级 | templates/ 起步 eval.yaml + 用户指南双补 | P2 尾文档批次 |

**同时明确不做的三件事**见 §3（防误读护栏）——本评估最重要的产出恰恰是：文章标题容易被读成
「把 PM/后端/前端/QA 折叠成单 agent」，按文章自己的三条保留判据逐条验证后结论是**不折叠**。

## 2. 对标明细：Orcsy 现状 vs 文章建议

| 文章建议 | Orcsy 现状 | 落点 |
| :--- | :--- | :--- |
| 渐进披露：只注入「名称+描述」索引，需要时读全文 | **已同构**。技能库只注入索引，`read_skill` 按需加载全文；LONG_TERM_MEMORY 按需读取、PROJECT_NOTES 首 600+末 900 裁剪注入 | [`skills.py`](../orcsy/agent/skills.py)、[`prompts.py`](../orcsy/agent/prompts.py) `_skills_section` |
| 先把 subagent 作为主循环的工具调用（迁移基线） | **已处于该基线**。`delegate_explore` 即「主循环内的委派工具」，且满足保留条件②（用完即弃的新上下文 + 并行） | [`subagent.py`](../orcsy/runtime/subagent.py)、[`tools_task.py`](../orcsy/tools/task.py) `tool_delegate_explore` |
| 警惕编排层级蔓延 | 子代理深度锁死 1（F1 递归锁死），子代理工具集剔除 `delegate_explore` 与全部写工具 | [`subagent.py`](../orcsy/runtime/subagent.py) |
| harness 层设限（轮次/成本预算、写权限门控） | loop_guard 分层阈值、budget、只读熔断、SEC-06 沙箱与审批门控 | [`loop_guard.py`](../orcsy/runtime/loop_guard.py)、[`budget.py`](../orcsy/runtime/budget.py) |
| eval 基建：黄金样例、留出集、验收命令、多次运行 | **已超配**。ECO-01/02：blind/heldout 划分、`tuning_used` 拒绝、成功率报告、工件导出；缺口仅在冷启动样例与多次运行指引（→ ECO-03） | [`evaluation.py`](../orcsy/runtime/evaluation.py) |
| 中央团队审核工具与质量 | /commit 人工把关、CI/质量门、风险审批 | [`approvals.py`](../orcsy/security/approvals.py)、[`quality_gate.py`](../orcsy/quality_gate/__init__.py) |
| 工具按意图分组；30~50 个后选择退化 | 已按意图分 9 组；默认关闭 browser/dev_server 等 16 个，**默认激活仅 21 个**，未到阈值 | [`tool_specs.py`](../orcsy/tools/specs.py) `TOOL_CATEGORIES`/`DEFAULT_OFF_TOOLS` |
| 电话游戏效应（跨 agent 传递丢细节） | 任务 description ≥20 字、上游交付摘要、session_bus 运行态传递、架构黑板报 | [`task_model.py`](../orcsy/tasks/model.py)、[`session_bus.py`](../orcsy/runtime/session_bus.py) |
| KV Cache 友好的提示词结构 | 通用协议前置形成跨项目共享稳定前缀（文章未细讲、Claude Code 同款优化） | [`prompts.py`](../orcsy/agent/prompts.py) `build_system_prompt`（CTX-02） |

## 3. 明确的非目标（防误读护栏）

1. **不把 PM/后端/前端/QA 折叠为单 agent。** 按文章三条保留判据逐条验证：Orcsy 每任务
   独立上下文用完即弃（判据②成立）、并行波次天然需要可丢弃上下文（判据②成立）、
   审查轮依赖新鲜独立视角（fresh eyes，SEC-06 还做了成员级互斥）——文章「需要共享上下文
   才产生更丰富输出」的折叠条件在审查场景**反向成立**。多角色流水线 + 人工把关是产品形态
   本身，不是文章批判的 org-chart 复制病；文章场景是企业客服型对话 agent，与 Orcsy 的
   长任务 git 工作流编排器不同问题域。
2. **不按更强模型整体删减角色提示词。** 文章「80% 删减」是 Claude Code 单一强模型前提；
   Orcsy 定位任意模型接入（含弱模型），防错指令不能一刀切撤。以流程项（§5）替代：模型档
   变更时**审计**过时与冲突，而非默认删减。
3. **不引入 tool search / 工具延迟加载。** 默认激活 21 个工具低于 30~50 退化阈值，且已按
   意图分组、可整组开关。仅在将来默认激活数逼近 30 时重估。

## 4. OBS-03：委派效果遥测（代码级）

### 4.1 动机与用户价值

文章方法论核心是「**measure, change one thing**」：保留还是收缩 subagent 要靠数据裁决。
Orcsy 有 runlog/budget 基建但缺委派侧指标，导致「2~4 并发子代理的指引是否最优」「委派对
哪类项目最划算」无法回答。补齐后：

- 用户在用量页直接看到委派的 token 占比与效果信号，据此调整委派习惯（或关掉 subagent 组）；
- 后续若要调整 `_subagent_section` 的「2~4 个并发」指引（[`prompts.py`](../orcsy/agent/prompts.py)），
  有基线数据可对比。

### 4.2 口径定义（v1 三项，v2 精化）

沿用 OBS-01 的口径风格（结构性代理，解读保守，不冒充人工判定）：

- `delegation_usage`：运行内 `delegate_explore` 调用次数、每次派生的子代理数分布；
- `delegation_token_share`：委派子代理 token 合计 / 该运行 prompt+completion token 合计；
- `post_delegation_exploration_rounds`：每次委派返回后，主 Agent 到下一个非探索动作或
  任务结束之间，手动调用只读探索工具（`read_file`/`grep`/`list_dir`/`find_files`/`code_map`）
  的轮数。口径为「计数中位数」；后续手动探索轮数持续偏高 = 委派未命中或子代理结论不被
  信任，是最便宜的负向信号。
- v2（仅在 v1 证明有信号后再做）：`delegation_path_overlap`——委派后主 Agent 手动探索
  触达路径与子代理已触达路径的重叠率，需子代理侧记录触达路径集合。

### 4.3 数据面（不改 usage 存储格式）

现有 runlog 事件流已记录主 Agent 每轮 `tool_calls`（名称+参数前 300 字符）与逐次
`tool_result`（[`runlog.py`](../orcsy/runlog/__init__.py) `chat_event`/`tool_result_event`），
`post_delegation_exploration_rounds` 可直接离线计算。**唯一新增记录点**：`tool_delegate_explore`
执行完成时补写一个 `delegation` 事件，字段：子代理数、逐子代理（轮数、耗时、token、工具
调用计数）、汇总结论长度。子代理 token 从 `subagent.py` 的客户端回包聚合，不落 usage.jsonl
新格式。

### 4.4 看板呈现与实现落点

- 复用 OBS-01 的指标卡/趋势图模式，指标页新增「委派」卡（次数、token 占比、后续手动探索
  轮数中位数）；
- 落点：[`tools_task.py`](../orcsy/tools/task.py)（补记事件）、[`subagent.py`](../orcsy/runtime/subagent.py)
  （回传 token 汇总）、[`metrics.py`](../orcsy/runtime/metrics.py)（口径与聚合）、看板指标页。

### 4.5 验收标准

1. 一次含委派的运行结束后，runlog 有 `delegation` 事件且字段完整（脱敏口径与现有事件一致）；
2. 指标页能看到上述三个 v1 指标，无委派的运行不出现空卡片/NaN；
3. 口径进入 [`metrics.py`](../orcsy/runtime/metrics.py) `DEFINITIONS`（中文口径注释），单测覆盖：
   有委派、委派后大量手动探索、无委派三类样例的计算；
4. 指标解释文案注明「结构性代理信号」，不写成人效结论。

## 5. 流程项：模型升级提示词审计（零代码）

### 5.1 动机

文章实证：Claude Code 针对更强模型删减 80%+ 系统提示词，并警示 Frankenprompt（各团队
往提示词各加一句 → 规则冲突、语气不一致）。[`prompts.py`](../orcsy/agent/prompts.py) 的角色
提示词随版本踩坑持续累加（输出协议、防循环、安全提示、委派指引……），只在新增时被审视、
从未在模型能力变化时复审。审计 ≠ 删减：目标是找**过时**与**冲突**，非整体瘦身。

### 5.2 触发条件与审计清单

触发（满足任一即在下个发布前执行一次）：默认/推荐模型档位变更（providers 默认模型、
harness preset 默认模型）、或一次发布内 `prompts.py` 角色段新增规则 ≥3 条。

清单：
- 逐段过角色提示词：为旧模型写的防错指令（格式硬约束、冗长防循环叮嘱）在当前默认模型
  下是否仍必要；
- 新旧规则冲突与重复检查（Frankenprompt）；
- 输出协议与 `finish` 语义一致性；
- 指南注入截断阈值 `guide_max_chars` 是否仍合理；
- 审计结论留档：删了什么/留了什么/为什么（CHANGELOG 或本篇附录）。

### 5.3 落点与验收

- [`release-checklist.md`](release-checklist.md)「Before tagging」增补条件项（含上述触发
  与清单）——**已随 2026-12-15 路线图批次入库**；
- 验收：清单已入库（2026-12-15）；首次触发执行后留档一次审计结论。
- 明确不做：v1 不写自动化审计脚本（提示词语义冲突靠人工，自动 lint 误报率高）。

## 6. ECO-03：评测冷启动样例与多次运行指引（文档/模板级）

### 6.1 动机

ECO-01/02 基建已完整（清单校验、验收执行、报告、工件导出），但用户冷启动成本高：没有
随附样例，`eval.yaml` 要照着 [`design-evaluation.md`](design-evaluation.md) §2 从零写。
文章两个细节同时可补：①「10 个黄金样例即可起步」的运营口径；②多次运行规则——文章实测
案例：合并 subagent 引入的回归 **2 次运行仅复现 1 次**，单次通过/失败都不足以裁决。

### 6.2 起步样例

`templates/` 新增 `eval.yaml` 起步样例（字段严格对齐 `EvalManifest`：name/version/
baseline/project/tasks[id/kind/split/task_id/acceptance/manual_revision_minutes]），含：

- 2 个已填好的示例任务（bugfix + tests 各一，含注释解释 blind/heldout 语义与
  `tuning_used` 红线）；
- 8 个注释形态的占位任务槽，标明「10 个黄金样例即可起步」的口径；
- 样例在文档与看板评测页的可发现入口（新建评测时提示「从模板起步」）。

### 6.3 多次运行规则

写入用户指南评测节与看板评测页提示文案：**同一清单至少完整执行 2 次再下结论；一次
通过与一次失败同时出现时，按失败处理并排查间歇性因素**。这与文章案例对齐，也顺带把
「间歇性回归」写进用户的显式意识（对 Orcsy 自身 e2e 的环境抖动经验同样适用）。

### 6.4 双语与 website 同步

用户指南是双语（`user-guide.md`/`用户指南.md`）且官网由 pandoc 生成——本项触及用户文档
时按既有流程同步：中英双语 + website 再生成，不单独豁免。

### 6.5 验收标准

**已实现并验证（2026-12-15）**：

1. ✅ `templates/eval.yaml` 样例可被 `orcsy eval` 直接加载并通过清单校验——
   `tests/test_evaluation.py` 新增 `check_starter_template` 固化（防格式漂移）；
2. ✅ 用户指南双语文档与看板评测页出现「多次运行」规则（评测页提示行 +
   `docs/用户指南.md` §10.35 + `docs/user-guide.md` §10.35）；
3. ✅ website 指南页同步——因 pandoc 版本换行差异不宜整页重生成，采用手术式拼接：
   新增两段经 pandoc（gfm → html）渲染后插入 `website/guide.html` 与
   `guide-en.html`，diff 恰为 4 行纯插入；无新增标题，TOC 无需重建。

交付面另含：`GET /api/eval/template` 端点（真实 HTTP 服务冒烟通过）、看板「复制起步模板」
按钮（三语 i18n）、`CHANGELOG.md [Unreleased]` 条目、roadmap §8 表行翻转。

## 7. 排期收口（2026-12-15 已入路线图）

**编号裁决**：已核 [`roadmap.md`](roadmap.md)——OBS-03/ECO-03 全仓无占用，立新码，
不并入 OBS-01 v3 / ECO-01 文档补强（既有线口径各自成立，混入会稀释定义）。

**排期裁决**（已写入 roadmap §8 表行与 §8.8 增补节）：**ECO-03 排 P2 尾文档批次
（已随 2026-12-15 当日实现，见 §6.5）**；**OBS-03 排 P3**（委派尚无遥测
数据，先小成本补 v1 三指标；改动面 ~4 文件，任意维护窗口可插入，不与 P2 大件——
任务源 M2~M6、LSP 运行时管理器——抢主线）；**流程项已生效**（checklist 条目随本批
入库，不占排期）。三者互不依赖，可拆开各自单分支交付。

**剩余待确认**：

1. `delegation_path_overlap`（v2 路径级精化）是否立项——建议 v1 数据先跑一段再定；
2. 提示词审计结论是否需要 CHANGELOG 强制留档位——v1 按弹性留档（CHANGELOG 或本篇
   附录），不加重。
