# 项目群聊与 @指派（#13）需求评估与开发方案

> 状态：**已实现（M1 后端 + M2 看板 + M3 进度查询）**｜2026-11-30
> 关联：[`roadmap.md`](roadmap.md) §8.4、[`design-project-team.md`](design-project-team.md)、
> [`design-task-comments-approval.md`](design-task-comments-approval.md)、[`api.md`](api.md)

## 1. 定位与边界

现有每个项目卡片改为「聊天群组」形态：一个项目 = 一个群组，人类在群组里发消息派发任务。

- `@PM` / `@单个成员` → 该成员成为任务的指定执行者（写 `assignee`），**其余成员不可接取**；
- `@多个成员` → 建任务（不指定单一执行者，走 PM 拆单），并向每个被 @ 成员征求只读建议；
- 不 `@` 任何成员 → 走现有项目小组模式，由 PM 分析拆单；
- （bonus，M3）`/进度 @成员` → 查看该成员当前进度。

**与 #11 任务评论区的边界**（两者都用 `@`，必须分清）：

| | #11 任务评论区（已实现） | #13 项目群聊（本需求） |
| --- | --- | --- |
| 层级 | 任务级 | 项目级 |
| 语义 | 异步讨论、`@成员` 征求只读意见，不改任务状态 | 派单：消息 → 建任务，`@成员` 定向指派；`/进度` 查询 |
| 是否改指派/状态 | 否 | 是（写 `assignee`） |
| 存储 | `tasks/.comments/<id>.jsonl`，随任务归档 | `tasks/.chat/project.jsonl`，项目级 |

**明确不做**：项目级自由闲聊（不引入 LLM 消息意图分类）、跨项目 `@`、消息编辑/删除（append-only）、
聊天富文本渲染（纯文本 + 保留换行，与 #11 一致）。

## 2. 需求拆解与现有能力映射

| 需求点 | 现有能力 | 缺口 |
| --- | --- | --- |
| `@Frontend` → 只有它可接取 | `Task.assignee`（`orcsy/tasks/model.py:68`）+ `ProjectAgent._select_member_for_task`（`orcsy/agent/__init__.py:316-349`）按 assignee 过滤；`POST /api/task` 已支持 `assignee` 并校验成员（`orcsy/tasks/service.py:274-280`） | 无 |
| 不 @ → PM 拆单 | 未指派 `split_depth==0` 自动路由 PM（`agent.py:332-335`） | 无 |
| 项目群聊入口 | 无项目级聊天（`task_comments.py` 仅任务级） | 新增项目级聊天存储 + 入口 |
| 消息 → 建任务 + 指派 | 无 | 标题抽取 + 复用 `task_service.create_or_update_task` + 写 assignee |
| 查进度 | 任务文件 `## 执行进度`（`append_progress`，`task_model.py:304`）可确定性读取 | 新增只读汇总 |

**核心结论**：派单机制（assignee 过滤领取）零改动，本需求是「项目级群聊入口 + 消息转建任务/指派」的纯增量。

## 3. 数据模型

### 3.1 项目级聊天日志

append-only JSONL，路径 `<tasks_dir>/.chat/project.jsonl`（与 `.comments/` 平级；点开头目录，
`scan_tasks`/`collect_task_statuses` 只扫 `*.md` 不受影响；建议 `.gitignore`）。

记录结构与 `task_comments.append_comment` 同构：

```json
{"id":"c-ab12cd34","project":"my-app","author":{"type":"human|agent|system","id":"user","name":"用户"},
 "body":"帮我完成任务编辑框的高度优化。@Frontend","mentions":["frontend"],
 "kind":"message|task_created|progress|system","task_id":"P1-edit-height","created_at":"2026-11-30T10:00:00+08:00"}
```

- `mentions` 复用 `task_comments.parse_mentions`（`orcsy/tasks/comments/__init__.py:224-254`）、
  `mention_candidates`（`:205-221`）、`_MENTION_RE`（`:52-53`），**不重复实现**；前后端正则同步的
  红线沿用 [`design-task-comments-approval.md`](design-task-comments-approval.md) §5。
  `mentions` 支持 0/1/多个：0 = 无指派；1 = 指定执行者；≥2 = 逐成员征求只读建议（语义见 §4）。
- `kind` 新增值：`task_created`（系统确认建任务 + 指派）、`progress`（进度回答，M3）、`system`（一般系统说明）。
- 未知成员在提交时整条拒绝（与 #11 一致，不静默丢弃）。
- 项目删除时一并删除 `.chat/`；任务删除不影响项目聊天（`task_id` 仅成悬空引用，可回看）。

### 3.2 任务文件：无需新增字段

直接复用现有 `assignee`（`task_model.py:68`）+ `set_task_file_assignee`（`:559-562`）。
建任务走 `task_service.create_or_update_task`（`task_service.py:176-328`），assignee 校验、ID 自动生成、
乐观锁全部继承。

## 4. 消息语义规则（确定性，无 LLM 意图分类）

| 输入 | 规则 | 结果 |
| --- | --- | --- |
| `帮我完成任务编辑框的高度优化。@Frontend` | 抽标题 + 单 mention | 建任务，`assignee=frontend`，回 `task_created` |
| `帮我完成任务编辑框的高度优化。`（无 @） | 抽标题，无 mention | 建任务，`assignee=""` → PM 拆单（单兵 = 项目 Agent） |
| `帮我完成…。@PM` | mention=pm | `assignee=pm`（与无 @ 等价但显式） |
| `帮我完成…。@Frontend @Backend` | 多 mention | 建任务 `assignee=""`（PM 拆单）+ 每个被 @ 成员各触发一次只读建议（复用 #11） |
| `@不存在 帮我…` | 未知成员 | 拒绝（同 #11） |
| `/进度 @Frontend`（M3） | 显式命令 | 读任务文件汇总，回 `progress` |

**统一 `@` 语义**：0 个 = 无指派；恰 1 个 = 指定执行者（`assignee` 唯一，其余成员不可接）；
≥2 个 = 不指定单一执行者（`assignee` 空，走 PM 拆单），同时复用 #11 的 @Agent 只读意见机制，
对每个被 @ 成员各触发一次建议运行，建议回帖落该任务评论线程（`tasks/.comments/<id>.jsonl`）。
「指派某人 + 同时征求他人建议」的混合场景本期不做，后续可用显式命令（如 `/指派`）扩展。

**标题抽取**（确定性）：去行首祈使前缀（`请帮我完成`/`帮我完成`/`帮我做`/`帮我`/`请完成`/
`请做`/`完成任务`/`做一个`/`完成` 等包裹语；**保留** `实现`/`修复`/`新增`/`优化` 等正文动词）→
去全部 `@mention` → 去尾标点 → trim；结果为空回退整句。**描述留空**，用户可复用任务编辑弹窗补充。

**单兵模式守卫**（关键坑）：单兵模式 `_select_member_for_task` 中 `assignee` 非空且 ≠ 项目名会
被跳过（`agent.py:318-322`）。故单兵模式收到 `@agent`（`SINGLE_AGENT_ID = "agent"`，
`task_comments.py:45-46`）或无 @ 时，**assignee 必须落空串**，不能写 `agent`，否则任务无人接取。

**assignee 校验**：小组模式 `@` 解析结果必须 ∈ 当前项目已启用成员（复用 `task_service` 校验口径）；
`@pm` 但小组无 PM → 拒绝。

## 5. API（非契约端点）

沿用扁平路由风格，新端点列入 [`api.md`](api.md)「非契约端点」：

| 端点 | 方法 | 说明 |
| --- | --- | --- |
| `/api/project/chat` | GET | `?project=` → 消息列表、可 `@` 成员、最后一条/未读摘要 |
| `/api/project/chat` | POST | `{project, body}` → 解析 mention → 建任务；1 个 @ 写 `assignee`，≥2 个 @ 建任务后逐成员触发只读建议 → 回 `task_created`；`/进度` 回 `progress`（M3） |

- 审计：`web.py` route 注册表加 `/api/project/chat: project.chat`，`_audit_post` 只记 `chars`（不记正文）。
- 鉴权：同其它端点，登录会话（Bearer/Cookie）。

## 6. 看板

- 项目卡片群组化（`ProjectsView.vue` / `DashboardView.vue`）：群头像 + 成员花名册 + 最后一条消息预览；
  保留现有「新建任务/快速新建/任务列表」入口（非破坏性）。
- 新增独立路由 `/group/:project`（`GroupView.vue`），仿 `/commit` 子页：`navigateToRoute` +
  `router.afterEach` 映射回「项目」Tab 高亮（见既有路由约定）。
- 聊天组件 `ProjectChat.vue`：消息流（作者类型徽标/时间）+ 输入框 + `@` 成员补全（复用 `TaskComments.vue`
  的补全正则，与后端 `_MENTION_RE` 一致）。
- **`@` 成员选择**：输入 `@`（或 `@` + 部分字符）时在输入框上方展开可 `@` 成员列表，按输入实时过滤，
  每条展示成员名称 + 角色/ID 徽标；键盘 ↑/↓ 移动、Enter 确认、点击选择；**支持多选**（连续 @ 多个成员），
  与 §4 的 0/1/多 语义一致；候选来源与 `mention_candidates` 一致（小组模式 = 已启用成员，单兵模式 = 项目 Agent `agent`）。
- 实时性：沿用 5s 轮询（`App.vue`）；聊天页有待回复时 4s 轻轮询（仿 `TaskComments.vue`）。
- i18n：`lang.ts` 简中原文为 key，补 `locales/en.ts`、`zhTW.ts`。

## 7. 改动清单

**后端**：`orcsy/tasks/chat.py`（新）；`orcsy/web/__init__.py`（路由 + 审计 + full_state 导出可选）；
`orcsy/tasks/comments/__init__.py`（仅把 mention 解析暴露为共享工具）；`task_service.py`/`task_model.py`/
`agent.py` **不改**。

**前端**：`views/GroupView.vue`、`components/ProjectChat.vue`（新）；`router/index.ts`；
`views/ProjectsView.vue`/`DashboardView.vue`（卡片群组化）；`api.ts`；`locales/en.ts`/`zhTW.ts`；`store.ts`。

**文档/测试**：`tests/test_project_chat.py`（新）；`docs/api.md`、`docs/roadmap.md` §8.4；
发布后同步 `docs/user-guide.md`/`用户指南.md`/`website/guide*.html`。

## 8. 里程碑与工作量（粗估）

| 里程碑 | 交付 | 工作量 | 验收 |
| --- | --- | --- | --- |
| M1 后端核心 | `project_chat.py` + `/api/project/chat` + 测试 | ~1.5–2 人日 | 消息→建任务→assignee 正确；单兵/小组/未知成员/多 mention 全过 |
| M2 前端 | 卡片群组化 + `/group/:project` + 聊天组件 + i18n | ~2–2.5 人日 | `npm build` + `gen_page.py` 通过；本地浏览器交互验证 |
| M3 bonus | `/进度` 查询 + 卡片最后消息/未读徽标 | ~1 人日 | 进度摘要正确、零 LLM 消耗 |

合计约 **4.5–5.5 人日**。M1/M2 为主需求，M3 为「有盈余再做」。

## 9. 风险与缓解

| 风险 | 缓解 |
| --- | --- |
| 建任务 vs 查进度意图歧义 | 默认建任务；查进度用显式 `/进度` 命令，不做自由文本猜测 |
| 标题抽取不准 | 小前缀集 + 空回退整句 + 可事后编辑任务 |
| 单兵模式 assignee 写错致无人接取 | §4 守卫：单兵落空串 |
| 聊天日志无限增长 | append-only；本期沿用 #11 无上限口径，后续评估保留/轮转 |
| 无实时推送 | 5s/4s 轮询，桌面场景足够 |

## 10. 未决产品政策的默认取值

| 未决项 | 默认取值 | 调整方式 |
| --- | --- | --- |
| 群聊定位 | 仅任务派发 + 进度查询（无自由闲聊、无 LLM 意图分类） | 后续按需扩展 |
| `@` 语义 | 单个 @ = 指定执行者；多个 @ = 建任务 + 逐成员征求只读建议；「指派 + 咨询」混合与单成员纯咨询后续扩展 | — |
| 查进度触发 | 显式 `/进度 @成员` 命令（M3） | 后续可加关键词自动识别 |
| 群聊入口形态 | 独立路由页 `/group/:project` | 可改卡片内联/弹窗 |
| 聊天日志保留 | append-only，无轮转（同 #11） | 后续加保留策略 |

## 11. 验收

- 消息 `@Frontend` → 建任务且 `assignee=frontend`，其它成员不可接取（`_select_member_for_task` 跳过）；
  不 @ → `assignee` 空、路由 PM；`@PM` → `assignee=pm`；多个 @ → 建任务 `assignee` 空且每个被 @ 成员
  各触发一次只读建议（复用 #11）；未知成员整条拒绝；单兵模式 `@agent` → assignee 落空串且任务可被单 Agent 正常接取。
- 聊天日志 append-only、重启可读、项目删除清理；标题抽取覆盖典型前缀；审计留痕且不记正文。
- `@` 补全：输入 `@` 展开成员列表、按输入实时过滤、键盘/点击可选、选中即写入 mention；候选范围与后端 `mention_candidates` 一致。
- `/进度 @成员`（M3）返回该成员 open/in_progress/blocked/awaiting_approval 任务的标题 + 状态 +
  执行进度摘要，零 LLM 消耗。
