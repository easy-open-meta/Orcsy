# Agent 行动轨迹外化（OBS-04）开发方案

> 状态：**已实现（2026-12-18，OBS-04）**｜2026-12-18
> 需求原文：**Agent 行动轨迹外化。目前看板只有运行日志可以了解 Agent 在干什么，但是这并不直观，用户希望能看到所有 Agent 在干嘛，比如 Agent1 正在跑测试、2 在调某某 tools，让用户知道 Agent 有在干活。**
> 编号：**OBS-04（暂定）**（实施前复核全仓无占用；用户可见界面不展示内部编号）
> 关联：[`roadmap.md`](roadmap.md)、[`design-agent-loop-assessment.md`](design-agent-loop-assessment.md)（OBS-03 委派遥测）、[`design-task-subagents.md`](design-task-subagents.md)（子代理机制）、[`design-review-agent.md`](design-review-agent.md)（审查 Agent）、[`design-project-team.md`](design-project-team.md)（并行波次）、[`design-runlog-dir-migration.md`](design-runlog-dir-migration.md)（RunLog 目录/回放）、[`design-data-masking.md`](design-data-masking.md)

## 1. 需求评估与结论

### 1.1 用户问题

看板目前对「Agent 正在做什么」只有两种可见性：

1. **运行日志区**：`logs/orcsy.log` 的尾部文本，按时间倒序混排所有项目/角色/工具/模型调用，面向排障而非日常巡检；并行任务、子代理、审查 Agent 的日志交错在一起，用户无法快速判断「谁在干什么」。
2. **任务卡片状态**：只有 `open / in_progress / blocked / ...` 级别的状态，`in_progress` 期间看不出当前是读代码、改文件、跑测试还是等模型返回。

因此用户虽然知道有任务在执行，但缺少「Agent 确实在干活」的直观反馈；尤其项目小组并行波次（多任务同时跑）、`delegate_explore` 子代理并发、独立审查阶段时，这种不透明感更强。

### 1.2 评估结论

**值得做，建议排 P2，可独立交付，预计 4.5～6 人日。**

本需求本质是**实时投影层**而非新存储系统。底层已经具备大部分素材：

- RunLog 已有按 run 的结构化事件流（`chat` / `model_call` / `tool_call` / `tool_result` / `progress` / `review_start` 等）与 `/api/runs`、`/api/runs/detail` 历史回放；
- CTX-03 `task_state` 已有任务级 `phase` / `last_progress` / `revision`；
- 调度器支持多项目并行（`scheduler.max_parallel_agents`），项目小组支持 `parallel_worktree` 同波次多任务并行；
- `ProjectAgent.active_roles` 已记录正在执行任务的成员；
- 子代理与审查 Agent 的循环均复用 `LLMClient.run_task_loop`，只需补活动上下文。

真正缺的是：**低延迟、结构化、按 Agent 维度的实时快照**，以及能够展示每个 Agent 当前动作的看板面板。

### 1.3 方案选型

| 方案 | 做法 | 结论 |
|---|---|---|
| A. 前端解析 `log_tail` | 从日志文本正则提取工具/模型行 | ❌ 非结构化、并行/子代理日志混杂、误判率高，且 5s 全量 `/api/state` 节奏不适合实时展示 |
| B. 轮询 RunLog 磁盘事件 | 每次请求扫描活跃 run 的 `events.jsonl` | ❌ 磁盘 I/O 随轮询放大；`tool_call` 目前在工具完成**后**才写入，无法表达「正在跑测试」；子代理无独立 run |
| C. 直接并入 `/api/state` | 在 5s 全量状态里增加 activity 字段 | ❌ 放大已有全量 payload（桌面端还带 60KB 日志尾部）；活动面板需要更快节奏，二者生命周期不同 |
| D. **进程内 ActivityRegistry + 独立轻量 API + 看板面板** | 执行链路旁路更新内存注册表，`GET /api/activity` 读取快照；RunLog 继续做历史回放 | ✅ **推荐**：零磁盘轮询、毫秒级、天然支持并行线程、可独立开关、不破坏现有状态与台账 |

MVP 不引入 SSE/WebSocket：当前 HTTP 服务为 `ThreadingHTTPServer`，长连接会占用线程并引入反代缓冲、EventSource 自定义鉴权头受限等问题；2 秒轮询已能满足巡检体验，后续真有亚秒需求再升级。

## 2. 现状盘点与代码锚点

| 模块/位置 | 现状 | 与本需求的缺口 |
|---|---|---|
| `orcsy/runlog/__init__.py` | `RunRecorder` 写 `events.jsonl`；事件类型含 `run_start/chat/model_call/tool_call/tool_result/progress/review_*` 等；`/api/runs`、`/api/runs/detail` 按 run 回放；支持 `runlog.enabled=false` | 主要面向历史证据与事后回放；无跨 Agent 实时聚合视图；`tool_call` 只有完成后的 `ok/ms/preview`；无 `tool_start` 状态；子代理无事件 |
| `orcsy/llm/__init__.py` | `run_task_loop` 中 `_step_llm` 完成后发 `chat`/`model_call`；`dispatch_tool` 完成后 `rec.tool_event(...)`；`on_progress` 在工具**执行前**回调 | 缺少工具执行开始/结束的实时句柄；无按 Agent 区分；模型等待期间没有「请求中」状态；思考/正文面向回放，不宜直接当实时动作标签 |
| `orcsy/tasks/state.py`（CTX-03） | `.state/<task>.json` 有 `phase`、`summary`、`last_progress`、`revision`、checkpoint；`_PHASE_BY_TOOL` 把工具映射到 `exploring/editing/testing/debugging/planning/finishing` | 只有单任务一份摘要，无当前动作耗时/成功失败/多 Agent 并列；不包含审查/子代理/合并等阶段；`last_progress` 仍是原始进度行，不是面向用户的语义描述 |
| `orcsy/executor/__init__.py` | `run_task` 创建 RunLog recorder，注入 `LLMClient.event_sink`；有 `_rec_event`；CI/质量门/安全审查/风险审批/合并/事务等多阶段 | 无统一的「阶段活动」出口供实时面板消费；长非 LLM 阶段（审查、合并、审批等待）在实时视图会停留在上一个工具调用 |
| `orcsy/runtime/review.py` | `review_task` 复用调用方的 `run_recorder`，`client.event_sink = run_recorder.event` | 审查 Agent 没有独立的实时身份/活动行，事件 actor 仍是执行 run 的 actor；看板无法区分「主 Agent」与「审查 Agent」 |
| `orcsy/runtime/subagent.py` + `tools_task.py` | `delegate_explore` 并行 2～4 个只读子代理，各自 `run_task_loop`，受轮次/停止/预算约束 | 子代理线程无 recorder、无事件出口；父 Agent 的工具调用结束前完全看不到子代理活动 |
| `orcsy/agent/__init__.py` + `scheduler.py` | `active_roles` 仅记录 `task_id -> member_id`；`parallel_worktree` 波次内多任务各开线程，多项目可 `max_parallel_agents` 并行 | 只有任务级成员映射，缺角色/模型/动作/耗时；并行波次之间无统一活动视图 |
| `dashboard/src/store.ts` + `App.vue` | 5 秒轮询 `/api/state`；页面隐藏/弹窗时暂停；移动端用 `summary=true` 轻量响应 | 没有独立活动数据源；5 秒且全量 payload 过重；`log_tail` 仅文本 |
| `dashboard/src/views/DashboardView.vue` | 仅展示 `runningProjects`（含 `in_progress` / `awaiting_approval` / `active_roles`）项目卡片与底部运行日志 | 无 Agent 动作行、轮次、耗时、最近步骤、子代理/审查展示 |
| `dashboard/src/components/Dialogs.vue` | 任务详情内有运行记录列表与 `/api/runs/detail` 事件回放、审查问题裁决 | 适合作为历史回放入口；实时面板应可跳转任务详情/运行记录，而非重造回放 UI |

## 3. 设计目标与非目标

### 3.1 目标

1. **一屏看清所有在干活的 Agent**：跨项目、跨任务、跨角色（PM/后端/前端/QA）、审查 Agent、动态子代理均可见。
2. **动作可读**：用「运行测试 · pytest …」「编辑文件 · src/app.py」「搜索代码 · …」等语义化短句代替裸工具名/日志行。
3. **实时感**：工具/模型开始时即出现「运行中」与递增计时；完成/失败即时切换，不需要等日志落盘。
4. **可追溯**：展开可见最近步骤，点击可进入任务详情/运行记录查看完整回放。
5. **零侵入**：旁路失败绝不影响执行；不改变任务状态机、不增加持久化格式、不要求开启 RunLog。
6. **有界与安全**：固定上限快照、脱敏截断、不暴露思考正文/完整工具输出/密钥。

### 3.2 非目标（本期不做）

- 不做 SSE/WebSocket 流式推送（默认 2s 轮询）；
- 不做跨实例/多进程共享活动页（单实例内存注册表；多实例留待后续）；
- 不做客户端 token 级模型输出流式（模型调用只显示等待状态与耗时，不展示逐字正文）；
- 不在实时面板展示完整 reasoning/思考内容（历史回放仍可在 RunLog 查看既有记录）；
- 不替换 RunLog、任务 Markdown 进度或 CTX-03 sidecar，不新增长期配置项；
- 不做独立的活动历史库/时序数据库。

## 4. 总体架构

```
执行链路
  LLMClient (model call start/end, tool start/end, finish/stop)
  TaskExecutor (task begin/end + stage: review/ci/quality/security/merge/approval)
  review_task (独立 review agent)
  subagent fan-out (每个 subagent 独立活动，parent_agent_id 关联)
  ProjectAgent / Scheduler (并行任务与波次，天然多线程调用)
        │  旁路调用，异常静默，不做磁盘 I/O
        ▼
ActivityRegistry（orcsy/activity/__init__.py，进程内单例，RLock，有界环形步骤）
        │  snapshot()
        ▼
GET /api/activity（鉴权同 /api/state；纯内存；Cache-Control: no-store）
        │  看板可见时 2s 轮询（页面隐藏暂停；失败退避）
        ▼
Dashboard「Agent 行动轨迹」面板（分组/实时计时/展开步骤/子代理嵌套）
        │
        └── 点击任务 → 现有任务详情 / RunLog 回放（历史证据）
```

职责边界：

| 数据/能力 | 职责 |
|---|---|
| **ActivityRegistry** | 实时「现在谁在干什么」；进程内、短生命周期、可丢失 |
| **RunLog** | 完整历史证据与事后回放（`chat`/`tool_call`/`tool_result` 等）；保留期与容量策略不变 |
| **CTX-03 `task_state`** | 任务级紧凑进度摘要与断点恢复状态；phase 词汇与活动模块共享/对齐 |
| **任务 Markdown 进度** | 随任务归档的长期进度文本，保持现有行为 |
| **`/api/state`** | 保持 5s 全量状态与项目/任务列表，不塞入高频活动数据 |

## 5. 数据模型

### 5.1 ActivityRegistry 快照

```json
{
  "ok": true,
  "revision": 184,
  "server_time": "2026-12-18T15:00:12+08:00",
  "summary": {
    "active_agents": 4,
    "active_tasks": 2,
    "active_projects": 1,
    "waiting_approval": 0
  },
  "agents": [
    {
      "agent_id": "demo-calc:P2-1-Add-helper:20261218-145900-a1b2c3:backend",
      "project": "demo-calc",
      "task_id": "P2-1-Add-helper",
      "task_title": "Add helper with tests",
      "run_id": "20261218-145900-P2-1-Add-helper-a1b2c3",
      "agent_kind": "task",
      "role": "backend",
      "agent_name": "后端开发",
      "model": "DeepSeek-V4-Flash",
      "parent_agent_id": null,
      "status": "running",
      "phase": "testing",
      "turn": 12,
      "started_at": "2026-12-18T15:01:02+08:00",
      "updated_at": "2026-12-18T15:02:05+08:00",
      "current": {
        "id": "act-42",
        "action": "run_test",
        "tool": "run_command",
        "target": "pytest tests/test_watchdog.py -q",
        "status": "running",
        "started_at": "2026-12-18T15:02:00+08:00"
      },
      "last_result": {
        "ok": true,
        "summary": "12 passed",
        "duration_ms": 840
      },
      "steps": [
        {
          "seq": 41,
          "at": "2026-12-18T15:01:58+08:00",
          "action": "edit_file",
          "tool": "edit_file",
          "target": "orcsy/executor/__init__.py",
          "status": "ok",
          "duration_ms": 12
        }
      ]
    }
  ]
}
```

### 5.2 Agent 类型

- `agent_kind = "task"`：单兵模式 Agent 或项目小组成员（PM/backend/frontend/qa）；一个执行中的任务一条记录。
- `agent_kind = "review"`：独立审查 Agent；有独立模型、轮次、工具调用与审查结果；通过 `task_id` / `run_id` 关联任务，`parent_agent_id` 可指向执行 Agent（若仍在活动）或为 `null`。
- `agent_kind = "subagent"`：`delegate_explore` 派生的只读探索子代理；`parent_agent_id` 指向主 Agent；各自维护独立 `current` / `steps`，看板缩进在父 Agent 下展示。

`agent_id` 组成包含 `run_id`（任务 run）与角色/子代理名序号，确保同一任务重跑、不同项目同名任务、并行波次不冲突。

### 5.3 状态与阶段枚举

`status`（生命周期）：

- `running`：活跃执行；
- `waiting_approval`：等待工具/任务/风险审批；
- `done` / `blocked` / `stopped` / `error`：终态（可短暂保留后移除）。

`phase`（当前工作性质，复用并对齐 CTX-03）：

- `exploring` / `editing` / `testing` / `debugging` / `planning` / `finishing`；
- 新增/补充：`waiting`（等待模型响应）、`reviewing`（独立审查）、`merging`（合并/落地/门禁）、`approval`（等待人工审批）。

`current.status`：`running` / `ok` / `fail` / `intercepted` / `stopped`；`steps` 中每条记录同样带终态与耗时。

### 5.4 动作语义化描述器

后端集中提供 `describe_activity(tool_name, args) -> (action_key, tool, target, phase)`，前端按 `action_key` 做三语翻译，不直接展示裸工具名。`target` 统一去 worktree 绝对路径前缀、截断约 100～120 字符并脱敏。

| 触发 | `action_key` | 展示样例 |
|---|---|---|
| `run_command` + 测试命令（复用 `runlog._TEST_CMD_RE`：pytest/vitest/jest/go test/cargo test/dotnet test/…） | `run_test` | `运行测试 · pytest tests/test_watchdog.py -q` |
| `run_command` + build/typecheck | `run_build` | `构建/类型检查 · npm run build` |
| `run_command` + lint（ruff/eslint/…） | `run_lint` | `代码检查 · ruff check .` |
| `run_command` + 其他 | `run_command` | `执行命令 · git status` |
| `read_file` / `edit_file` / `write_file` / `multi_edit` / `delete_file` / `move_file` | `read_file` / `edit_file` / `write_file` / … | `编辑文件 · orcsy/executor/__init__.py` |
| `list_dir` / `find_files` / `grep` / `code_map` | `browse_dir` / `find_files` / `search_code` / `code_map` | `搜索代码 · "ActivityRegistry"（orcsy/）` |
| `delegate_explore` | `delegate_explore` | `派生探索子代理 · 3 个（后端接口 / 数据库 / 前端）` |
| `browser_*` | `browser_action` | `浏览器操作 · 打开 http://...` / `点击元素` |
| `http_request` / `web_fetch` / `read_skill` | `http_request` / `web_fetch` / `read_skill` | `请求 API · GET api.example.com` / `读取技能 · …` |
| `dev_server_*` / `session_*` / `update_*` | `dev_server` / `session_bus` / `project_memory` | `启动开发服务 · npm run dev` |
| `create_tasks` / `reassign_task` / `report_bug` / `finish` | `plan_tasks` / `reassign_task` / `report_bug` / `finish` | `拆分任务 · 4 个子任务` |
| LLM 请求进行中 | `call_model` | `等待模型响应 · DeepSeek-V4-Flash（第 12 轮，已等待 8s）` |
| 审查阶段 | `review_code` | `审查代码 · 检查 diff / 复现测试` |
| 流程阶段 | `ci_gate` / `quality_gate` / `security_review` / `premerge_test` / `merge_code` / `land_code` / `wait_approval` | `CI 门禁 · lint / 类型 / 测试`、`等待人工审批 · run_command` |

未知工具/动作回退为 `调用工具 · <tool_name>`；命令、路径、URL 等只展示必要目标摘要，不展示完整工具输出。

### 5.5 有界策略

- 每 Agent `steps` 环形保留最近 **20** 条；`target` ≤120 字符、`summary` ≤120 字符；
- 全局活动 Agent 上限 **200**（超出按最近更新截断并在 `summary.truncated` 标注）；
- 完成后从活跃集合移除；可选保留最近 **5 秒**的完成条目（或最近 N 条 `recent`）供视觉收尾，避免闪烁；
- 不把步骤/活动历史写入磁盘。

## 6. 后端实现

### 6.1 新增 `orcsy/activity/__init__.py`

建议接口（具体命名实现时按代码风格微调）：

```python
class ActivityRegistry:
    def begin_agent(self, *, project, task_id, task_title, run_id,
                    agent_kind="task", role="", agent_name="", model="",
                    parent_agent_id=None, display_name="") -> ActivityHandle: ...
    def snapshot(self, *, project="", include_recent=False, max_steps=20) -> dict: ...

class ActivityHandle:
    agent_id: str
    def start(self, *, action, tool="", target="", phase="") -> str: ...
    def finish(self, activity_id, *, ok=True, summary="", duration_ms=0) -> None: ...
    def stage(self, *, phase, action, target="", status="running") -> str: ...
    def end(self, *, status="done", summary="") -> None: ...
```

实现要点：

- 全局单例 `get_activity_registry()`；`threading.RLock` 保护状态；快照构造深拷贝必要字段后立即释放锁；
- 每次 `start`/`finish`/`stage` 递增全局 `revision` 或 Agent 局部 `seq`；`updated_at` 用本地时区 ISO 时间；
- 所有公开方法内部 `try/except` 吞异常（记 debug 日志），保证旁路不阻断 Agent；
- `describe_activity()` / 命令分类复用现有规则，避免两份正则漂移（提取 `runlog._TEST_CMD_RE` 或共享到 `activity.py` 供两边引用）；
- 脱敏复用 `orcsy.runlog.redact_text` 或轻量 masking 调用，禁止写原始敏感参数。

### 6.2 LLM 循环埋点（`orcsy/llm/__init__.py`）

在 `LLMClient` 增加活动上下文/回调（与 `event_sink` 并存，互不依赖）：

1. **模型调用前**（`_step_llm` 之前）：`handle.start(action="call_model", target=f"{provider}/{model} · 第 {turn} 轮", phase="waiting")`；轮次/重试信息随当前动作更新；
2. **模型返回后**：结束当前模型活动（记录输入/输出 token、耗时）；如返回工具调用，开始下一个工具活动；
3. **工具分发前**：`describe_activity(name, args)` → `handle.start(...)`，`phase` 使用与 CTX-03 对齐的工具阶段映射；
4. **工具返回后**（包括 `dispatch_tool` 异常、循环护栏拦截、`TaskStopped`）：`handle.finish(ok, summary, ms)` 写入 `last_result` 与 `steps`；
5. **finish / 重试 / 强制收尾**：
   - `finish` 参数不完整重试：显示 `等待模型响应` 或 `finish 参数补齐重试`；
   - `TaskStopped`：当前活动标 `stopped`，由 executor 结束 Agent（状态 `stopped`）；
   - 循环护栏强制收尾：更新阶段/摘要，不残留“运行测试中”。

> 注意：现有 `on_progress` 在工具执行前已回调并更新 CTX-03/task markdown；实现时复用同一工具描述结果，避免重复解析参数与重复脱敏。

### 6.3 执行器埋点（`orcsy/executor/__init__.py`）

- `run_task` 开头：`begin_agent(kind="task", ...)`，传入 `task.title`、有效模型、角色/成员名、`run_id`；
- `finally`：无论完成、失败、阻断、停止都 `end(status=...)`，防幽灵条目；
- 在关键流程阶段用 `handle.stage(...)` 更新当前动作（同时保留原有进度写入）：
  - 代码提交/合并/落地：`commit_git` / `merge_code` / `land_code`；
  - premerge 重测 / CI / 确定性质量门 / 独立安全审查：`premerge_test` / `ci_gate` / `quality_gate` / `security_review`；
  - 工具/任务/风险审批等待：`wait_approval`（`status="waiting_approval"`），返回后恢复 running；
  - 审查开始/结束：由 `review_task` 自己的活动行负责，或 executor 在调用间隙显示 `review_code`。
- 将 `ActivityHandle` 传入 `LLMClient`、`review_task` 与子代理（也可放入 `ToolContext` / 客户端属性）；外部 Harness 任务至少展示任务级“执行外部 Harness”阶段与模型/工具活动（若 harness 事件能提供）。

### 6.4 审查 Agent（`orcsy/runtime/review.py`）

- `review_task` 开始时 `begin_agent(kind="review", task_id=..., task_title=..., role="review", model=review_llm.model, parent_agent_id=主任务活动 ID)`；
- 审查的 `LLMClient` 挂独立 `ActivityHandle`，读取文件/运行测试/等待模型均独立记录到审查行；
- `finally` 中 `end(status="done" if verdict in (pass/fail) else "error", summary=verdict)`；审查结论作为 `last_result` 摘要。
- 可选增强 RunLog：允许 `RunRecorder.event` 接收 `actor` 覆盖，使历史回放也能区分审查 Agent（不影响实时 MVP）。

### 6.5 子代理（`orcsy/runtime/subagent.py`）

- `run_subagents_fan_out`：为每个 `SubagentTask` `begin_agent(agent_kind="subagent", parent_agent_id=parent_handle.agent_id, display_name=task.name, ...)`；
- `_run_single_subagent`：将子代理 `ActivityHandle` 挂到其 `LLMClient`，沿用 6.2 的模型/工具埋点；
- `finally`：子代理结束 `end(status="done"/"error"/"stopped")`，记录耗时/轮数；
- 父 Agent：`delegate_explore` 工具的 `current` 展示 `派生探索子代理 · N 个`，直到 fan-out 返回；看板将子代理行缩进展示在父 Agent 下；
- 子代理的停止沿父 `stop_event` 传播，停止时同步更新子代理活动为 `stopped`。

### 6.6 调度器（`orcsy/agent/__init__.py` / `scheduler.py`）

- 无需重构并行模型：现有项目级并行（`max_parallel_agents`）和项目小组 `parallel_worktree` 波次已经按任务开线程，`ActivityRegistry` 以 `agent_id` 隔离即可同时展示多项目/多任务；
- 保留 `active_roles` 兼容现有校验/清理逻辑；可把 `parallel_group` 或波次标识附加到活动条目供后续分组；
- 任务启动失败/领取后未执行等路径不创建活动（只有真正执行时 begin）。

### 6.7 与 RunLog / CTX-03 的边界及可选增强

- **实时面板只读 ActivityRegistry**：不依赖 RunLog 落盘，`runlog.enabled=false` 时依然工作；
- **历史回放继续走 RunLog**：现有 `/api/runs`、`/api/runs/detail` 与任务详情中的运行记录保持；实时面板点击任务/“查看运行记录”复用现有入口；
- **可选 RunLog 小幅增强**：`EVENT_TYPES` 增加 `subagent_started`、`subagent_finished`（记录子代理名、父子关系、耗时、轮数/token 摘要，顺带为 OBS-03 委派遥测铺路）；不在实时层每秒写入活动心跳；
- **CTX-03**：继续维护 `.state/<id>.json`；phase 枚举与活动模块对齐；实时面板不把完整 `steps` 写入 sidecar，避免文件膨胀。

### 6.8 并发、清理与容错

- `begin_agent` 返回的句柄必须由 `try/finally` 保证 `end()`；异常路径（LLM 错误、预算超限、审批拒绝、TaskStopped）全部收尾；
- 多线程并发更新（多项目、同波次多任务、子代理线程池）只持有轻量锁，快照复制在锁内完成，锁外做序列化/输出；
- 不设“假超时”自动杀活动；长时间等待模型/命令时前端以 `started_at` 计时展示“已等待 x 秒”，让用户能区分“在等”与“卡死”；
- Registry 为进程内状态，进程重启自动清空，不会出现持久残留幽灵 Agent；
- 所有埋点失败被吞掉，不改变任何任务行为或返回值。

## 7. API 设计

### 7.1 `GET /api/activity`

- 鉴权：与 `/api/state` 相同（Bearer token / 会话 Cookie / API Key 规则复用现有鉴权守卫）；
- 查询参数（可选）：
  - `project=<name>`：只返回指定项目；
  - `max_steps=<n>`：每 Agent 步数，默认 20，上限 20；
  - `include_recent=1`：附带最近完成条目（若实现），默认 0；
- 响应：见 §5.1；`Cache-Control: no-store`；无磁盘 I/O；
- 错误：鉴权失败 401 JSON；无活动返回 `agents: []`、`summary.active_agents: 0`。

### 7.2 前端轮询策略

- Dashboard 挂载时启动独立轮询：
  - 页面可见且当前有活动 Agent 时 **2 秒**一次；
  - 列表为空时可降频到 5～10 秒探测，或由 `/api/state` 中项目状态变化触发立即拉一次；
  - `document.hidden` 暂停；回到可见立即刷新；
  - 请求失败按 2s → 5s → 10s 退避，保留上一帧快照并显示重连提示；
  - 用递增请求序号/AbortController 丢弃过期响应，避免慢请求覆盖新状态；
- 与 `/api/state` 5s 轮询解耦，不改现有 `api.state()` payload；登录页/注销时停止轮询并清空活动状态。

## 8. 看板 UX 设计

### 8.1 入口与布局

- 在 `DashboardView` 统计条下方新增 **「Agent 行动轨迹」** 面板（有活动时展示；空闲时不抢占空间，保留现有空闲提示）；
- 面板按项目分组（项目名 + 活跃 Agent 数）列出活动条目；顶部摘要条显示 `● N 个 Agent 正在执行 · M 个任务 · K 个项目`，等待审批时额外标黄；
- 现有 `runningProjects` 项目卡片保留（任务操作入口不变）；后续可在项目卡片/群聊任务面板复用 `AgentActivityRow` 小组件。

### 8.2 单个 Agent 行

默认态：

```
● 后端开发  backend · DeepSeek-V4-Flash            第 12 轮 · 00:42
  运行测试 · pytest tests/test_watchdog.py -q          运行中 12s
  └ 最近步骤 ▸   [读取 executor.py · 12ms] [编辑 ... · 8ms]
```

- 左侧：运行中 spinner / 等待审批 ⏸ / 失败或阻断 ⚠ / 完成 ✓；
- 角色徽章复用现有 `roleBadge` 语义（PM / BACKEND / FRONTEND / QA / 审查 / 子代理）；
- 任务标题可点击打开现有任务详情；右侧可放“查看运行记录”入口（打开任务详情运行记录区）；
- 时长用本地 1s 计时器基于 `started_at` + `server_time` 校时递增，不额外请求后端。

展开态：

- 最近步骤时间线：时间、动作图标、动作名/目标、耗时、状态（ok / fail / intercepted / stopped）；
- 审查 Agent 以独立行展示（角色徽章「审查」+ 模型 + 审查阶段动作），不与执行 Agent 混淆；
- 子代理缩进在主 Agent 下，每行显示名字与 focus 摘要，并行时各自更新；子代理完成后显示 ✓ 并可折叠。

### 8.3 状态切换与细节

- 工具执行期间从 `start` 开始显示，`finish` 后即时切到下一步；失败/拦截用红色/灰色明确标记并附简短摘要；
- 完成/受阻/停止后在活跃面板保留约 5 秒再消失（或进入可折叠“最近完成”），避免闪一下就消失；
- 无活动时 `Agent 行动轨迹` 收起/隐藏，不显示旧数据；
- 滚动与长标题：父容器固定高度滚动时子项 `flex: 0 0 auto`（沿用已修复的任务面板重叠教训），路径/命令 `overflow-wrap:anywhere`，避免窄屏挤压与重叠。

### 8.4 移动端与三语

- 390px 宽度单列卡片展示，当前动作与目标允许换行省略，展开步骤全宽；
- 所有新增文案进入 `dashboard/src/locales/en.ts` 与 `zhTW.ts`（key 为简中原文，占位符 `{p0}` 风格），后端只返回 action key/tool/target，不返回写死的中文句子；
- 图标统一使用 Material Icons，不引入新 UI 依赖。

## 9. 隐私、安全与性能

1. **脱敏与截断**：`target`、`summary` 经 `redact_text`/masking 与 ≤120 字截断；命令只取首行，路径相对项目根，去掉 worktree 临时绝对路径前缀。
2. **不暴露思考正文/完整工具输出**：实时面板只展示「等待模型响应/思考中」与动作摘要；完整 reasoning 和工具结果仍仅通过现有 RunLog 回放（既有权限）查看。
3. **鉴权**：`/api/activity` 与 `/api/state` 同级鉴权；不放入免登录白名单；不在 URL 中传递敏感参数。
4. **旁路隔离**：埋点异常不改变任务执行、重试、审查、停止与结果；单测覆盖异常句柄。
5. **性能**：快照纯内存，常规 1～10 个 Agent <20KB；上限 200 Agent × 20 步；轮询 2s、页面隐藏暂停、失败退避；不在工具执行热路径做正则重活（仅参数摘要一次）或磁盘 I/O。

## 10. 开发里程碑与工作量

| 阶段 | 内容 | 估时 |
|---|---|---:|
| **M1 基础投影** | 新增 `orcsy/activity/__init__.py`（Registry/Handle/描述器/脱敏/快照/上限）；`LLMClient` 模型等待 + tool start/finish + 拦截/重试/停止埋点；`TaskExecutor` begin/end + 阶段埋点；`GET /api/activity` + 鉴权；单测 | 2 人日 |
| **M2 全类型覆盖** | `review_task` 独立活动行；`subagent.py` 子代理活动与父子关联；执行器审查/CI/质量门/安全/审批/合并/落地阶段；RunLog 可选 `subagent_started`/`subagent_finished` + 测试 | 1.5 人日 |
| **M3 看板呈现** | `AgentActivityPanel.vue` + Dashboard 集成；2s 轮询/暂停/退避/校时；动作语义三语；展开步骤/子代理层级/终态收起；移动端；点击任务与运行记录；`npm run build` + `tools/gen_page.py` | 1.5～2 人日 |
| **M4 验收与文档** | 并发/隐私/性能/断线/停止回归；DevTools 实测（多 Agent 并发 + 子代理 + 审查）；双语用户指南/website 指南、CHANGELOG、roadmap 同步 | 0.5～1 人日 |

**总计约 4.5～6 人日。** 建议优先交付 M1+M3 最小闭环（主 Agent 模型/工具实时动作 + Dashboard 面板），再补 M2 全类型覆盖与 M4 验收。

### 10.1 预计改动文件

- 新增：`orcsy/activity/__init__.py`、`tests/test_activity.py`、`dashboard/src/components/AgentActivityPanel.vue`（或内联于 DashboardView 的独立组件）
- 修改：`orcsy/llm/__init__.py`、`orcsy/executor/__init__.py`、`orcsy/runtime/review.py`、`orcsy/runtime/subagent.py`、`orcsy/agent/__init__.py`（如需 wave 标识）、`orcsy/web/__init__.py`、`orcsy/runlog/__init__.py`（可选事件类型）、`dashboard/src/api.ts`、`dashboard/src/views/DashboardView.vue`、`dashboard/src/locales/en.ts`、`dashboard/src/locales/zhTW.ts`、`orcsy/web/dashboard_html.py`（构建产物）、`tests/` 对应新增/扩展测试、`docs/` 指南与 `CHANGELOG.md`

## 11. 验收标准

1. **并发可见**：`parallel_worktree` 两个任务同时执行时，面板同时显示两个 Agent 的角色、任务、当前动作、轮次与计时，互不覆盖；多项目并行同理。
2. **实时性**：`run_command` 进入 `pytest` 后 2 秒内显示「运行测试 · pytest …（运行中 12s）」，结束后切 ✓ 与耗时；模型等待显示「等待模型响应」及递增耗时。
3. **全类型覆盖**：执行 Agent、审查 Agent、`delegate_explore` 的每个子代理均有独立轨迹；父 Agent 显示子代理数量，子代理行可展开查看其工具步骤；审查结论可见。
4. **生命周期**：完成/受阻/停止/异常后对应 Agent 及时离开活跃区（或短暂完成后移出），无幽灵条目；`runlog.enabled=false` 时实时面板仍正常。
5. **隐私安全**：目标/摘要不含未脱敏密钥；不展示完整工具输出与思考正文；未登录访问 `/api/activity` 返回 401；超长参数被截断。
6. **性能稳定**：`/api/activity` 纯内存、无磁盘 I/O；50 Agent/20 步场景毫秒级响应且 payload 有上限；埋点异常不改变任何任务执行结果。
7. **界面与国际化**：桌面与 390px 移动端无溢出/重叠；简中/繁中/英文三语无缺 key；展开/收起/点击任务详情/运行记录交互正常。
8. **回归**：现有 RunLog 回放、任务进度、并行波次、审查、停止、子代理、CTX-03 等测试全部通过；`npm run build` + `uv run python tools/gen_page.py` 通过。

## 12. 测试计划

- **单元测试**：`ActivityRegistry` begin/start/finish/stage/end、并发线程安全、上限与环形步骤、异常隔离、脱敏/截断、工具描述器（run_command 分类、文件/搜索/browser/http/delegate/finish）；
- **LLM 循环测试**：fake LLM 驱动工具调用，验证 tool start 在进行中可见、finish 更新 `steps`/`last_result`、模型等待开始/结束、`finish` 重试、护栏拦截、`TaskStopped`；
- **执行器/审查/子代理测试**：任务完成/受阻/异常路径均清理活动；审查生成独立 review 活动；3 个并行子代理各有独立活动且父关联正确；并行波次 2 任务同时活动；
- **Web API 测试**：未登录 401；空闲空列表；字段/分页/`max_steps` 上限；假 secret 参数脱敏；`runlog.enabled=false` 仍返回活动；
- **前端验收**：Vue 类型检查 + `npm run build`；DevTools/本地 UI 用 mock `/api/activity` 或实际 fake LLM 任务验证实时切换、计时、展开步骤、子代理缩进、移动端 390px、三语文案；`tools/gen_page.py` 产出同步更新；
- **性能/回归**：构造 50 Agent×20 步骤快照测响应与大小；确认 `on_progress`/RunLog/任务状态不受影响；跑相关现有测试套件（`test_runlog*`、`test_task_state.py`、`test_subagent.py`、`test_watchdog.py`、`test_llm_response_retry.py`、`test_finish_retry.py` 等）。

## 13. 风险与对策

| 风险 | 对策 |
|---|---|
| 埋点覆盖不全，某些阶段仍看不到动作 | 统一描述器 + LLM 循环/执行器集中埋点；未知工具兜底；阶段清单进单测 |
| 多线程竞争/幽灵条目 | Registry 独立锁、快照拷贝、`finally` 清理、`agent_id` 带 run/子代理序号；完成/异常路径测试 |
| 实时信息变成新的日志噪音 | 只展示语义化动作 + 最近 20 步；详细原文/思考留给运行记录；按项目分组与折叠 |
| 模型/命令慢被误认为卡死 | 显示等待状态与持续计时，不设假超时自动判死 |
| 泄露密钥/大段内容 | 脱敏 + 目标截断 + 不展示完整结果/思考正文；不落盘；鉴权同 `/api/state` |
| 轮询增加服务压力 | 2s 轮询、页面隐藏暂停、空闲降频、失败退避、响应大小上限、纯内存无磁盘 I/O |
| `runlog.enabled=false` 影响可用性 | 实时 Registry 独立于 RunLog，始终可用；RunLog 仅作历史回放 |
| 多实例/多进程部署需求 | 当前单实例架构内存 Registry 足够；如后续支持多实例，再引入事件总线/Redis 共享，不提前复杂化 |

## 14. 已确认取值（2026-12-18 拍板）

2026-12-18 用户确认：**全部同意按以下默认取值实施**。

1. **传输方式**：2 秒轮询 `GET /api/activity`（不做 SSE/WebSocket）；
2. **UI 入口**：Dashboard 顶部独立「Agent 行动轨迹」面板（按项目分组）；任务详情/运行记录作为深入入口；
3. **步骤保留**：每 Agent 最近 20 步，全局最多 200 Agent；动作目标/摘要 ≤120 字；
4. **终态展示**：完成后约 5 秒移出（或可选“最近完成”折叠区），不长期占位；
5. **隐私边界**：实时面板不展示 reasoning 正文与完整工具输出，仅显示动作与等待状态；
6. **优先级与范围**：排 P2，先 M1+M3 最小闭环，再补齐 M2 审查/子代理/流程阶段；OBS-04 编号实施前复核。

## 15. 实施记录（2026-12-18）

- 新增 `orcsy/activity/__init__.py`：进程内 `ActivityRegistry` / `ActivityHandle`，按 `agent_kind`（`task` / `review` / `subagent`）与 `parent_agent_id` 关联；环形步骤保留最近 20 条、全局上限 200 Agent、完成后保留 5 秒 `recent`；`describe_activity` 统一语义化动作与目标（文件相对路径、命令/测试/构建/lint 分类、搜索、子代理、浏览器、网络、审批与合入阶段等），目标与摘要经 RunLog 脱敏助手处理并截断（≤120 字，换行折叠）。
- 埋点：`orcsy/llm/__init__.py` 覆盖模型等待/响应、工具开始/完成、护栏拦截、`finish` 参数补齐重试与强制收尾、`TaskStopped` 清理；`orcsy/executor/__init__.py` 包装 `run_task` 增加 Agent 开始/正常结束/异常结束（`finally` 防幽灵条目），并补齐 CI/质量门/安全审查/独立审查/提交/合入/落地/风险审批阶段与审批等待态；`orcsy/runtime/review.py` 以独立 `review` Agent 展示；`orcsy/runtime/subagent.py` 为每个子代理建立独立活动行与父子关联；审批等待（工具门与风险审批）同步 `waiting_approval` 状态。
- RunLog 边界：实时视图只用内存注册表，不依赖 RunLog 落盘（`runlog.enabled=false` 仍可用）；RunLog 仍提供历史回放，并新增 `subagent_started` / `subagent_finished` 事件。
- API：`orcsy/web/__init__.py` 新增 `GET /api/activity`（鉴权同 `/api/state`，纯内存无磁盘 I/O；支持 `project`、`include_recent=1`、`max_steps`，非法 `max_steps` 返回 400 JSON）。
- **每轮模型吞吐/缓存指标（2026-12-18 追加）**：`orcsy/activity/__init__.py` 新增 `build_model_metrics()` 并写入 step.metrics / agent.last_model_metrics（`prompt_tokens`、`completion_tokens`、`cached_tokens`、`cache_write_tokens`、`duration_ms`、`input_tps`、`output_tps`、`cache_hit_rate`；tok/s 按整次请求耗时平均，缓存命中率沿用 `cached_tokens/prompt_tokens` 口径）；`orcsy/llm/__init__.py` 在主循环与强制收尾轮记录每轮 usage 增量与耗时；看板 Agent 行显示最近一轮指标，展开步骤逐轮显示「输出 x tok/s · 输入 y tok/s · 缓存命中 z%」，并附原始 tokens/缓存数/耗时 tooltip；三语 i18n 同步。
- 看板：新增 `dashboard/src/components/AgentActivityPanel.vue` 并挂载到 `DashboardView` 顶部统计条下方；独立 2 秒轮询（页面隐藏暂停、回到前台立即刷新、失败退避、请求序号防乱序）、本地每秒计时、展开最近 20 步、子代理缩进嵌套、审查 Agent 独立行、最近完成区；`api.ts` 增加类型与 `api.activity`；`en.ts` / `zhTW.ts` 补齐三语文案；桌面与 390px 移动端实测无横向溢出/重叠。
- 测试：新增 `tests/test_activity.py`（注册表生命周期/并发/过滤/脱敏截断/动作描述器、LLM 循环实时与停止、审查独立活动、子代理父子与 RunLog 事件、Executor 正常/异常清理），扩展 `tests/e2e_web.py` 覆盖 `/api/activity` 初始/活跃/最近/参数校验；并回归通过 `e2e_fake_llm.py`、`e2e_review.py`、`test_subagent.py`、`test_task_split.py`、`test_watchdog.py`、`test_task_state.py`、`test_orc02_coordinator.py`、`test_obs02_model_routing.py`。
- 同步文档：`docs/api.md`、`docs/roadmap.md`、`CHANGELOG.md`、双语用户指南与 `website/guide*.html`。
