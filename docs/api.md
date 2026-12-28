# Orcsy 看板 HTTP API 契约（1.0 稳定化 S3）

> **冻结范围**：本文件列出的端点属于 1.0 起向后兼容的稳定面——字段只增不改名，
> 删除/改名需先经过 deprecation 窗口（至少一个大版本）。未列出的端点（内部
> 调试、实验特性）不在契约内，随时可能变化。
>
> 状态：v0.28.0（对应路线图 S3）

## 通用约定

- **认证**：登录后获得两套等价凭据，任选其一随请求携带：
  1. `Authorization: Bearer <token>`（看板把 token 存 localStorage/sessionStorage）；
  2. HttpOnly Cookie（登录时由服务端 Set-Cookie，浏览器自动携带）。
  未认证访问受保护端点返回 `401`，响应体 `{"ok": false, ...}`。
- **限流**：登录失败按真实客户端 IP 熔断（X-Forwarded-For 链以受信代理解析，
  见 `web.trusted_proxies`）；锁定期间 `POST /api/login` 返回 `401`，响应
  `{"ok": false, "message": "尝试次数过多，账号已临时锁定，请 15 分钟后再试"}`。
- **请求体**：均为 `application/json`；错误返回 `{"ok": false, "message": "<原因>"}`，
  校验类错误为 `400`，冲突（任务乐观锁）为 `409`。
- **免登录端点**：`/`、`/index.html`、`/api/auth`、`/api/system/endpoints`、
  `/manifest.webmanifest`、`/appicon.png`、`/sw.js`、`/offline.html`。

## 稳定端点（冻结）

### 状态与会话

| 端点 | 方法 | 说明 |
| --- | --- | --- |
| `/api/auth` | GET | 认证状态：`{"ok", "app", "enabled", "authed"}`；看板启动首查 |
| `/api/login` | POST | `{password, remember_me?}` → `{ok, token, expires_in}`；失败按 IP 熔断 |
| `/api/logout` | POST | 注销当前会话 |
| `/api/state` | GET | 全量看板状态（项目/任务/用量/配置回显），含 `secret_store` 凭据后端与 15s 缓存的 `runner_health`；`?summary=true` 移动端轻量摘要 |
| `/api/logs` | GET | 轻量日志尾部（最多 60KB，`{ok, log_tail}`）；移动端日志区展开期间的实时刷新用，不带全量状态 |
| `/api/activity` | GET | 实时 Agent 行动轨迹快照（OBS-04，纯内存无磁盘 I/O，鉴权同 `/api/state`）：`?project=&include_recent=1&max_steps=20`；返回 `revision`、`server_time`、`summary`（active_agents/active_tasks/active_projects/waiting_approval/recent_agents/truncated）与 `agents[]`（agent_id/project/task_id/task_title/run_id/agent_kind/role/agent_name/model/parent_agent_id/display_name/focus/status/phase/turn/started_at/updated_at/current/last_result/last_model_metrics/steps/is_recent）；目标与摘要脱敏截断，`max_steps` 非整数返回 400；模型调用步与 `last_model_metrics` 含 `metrics`：`prompt_tokens/completion_tokens/cached_tokens/cache_write_tokens/duration_ms/input_tps/output_tps/cache_hit_rate` |
| `/api/metrics` | GET | 成本/质量/返工闭环指标：`?project=&days=1~180&compare=1`；含单位合格补丁成本、返工率、取消率、P95、缓存命中、等待时间、人工修订时间与审查问题采纳/误报率；响应含版本与口径定义，可直接导出 |
| `/api/replan` | GET | ORC-01 计划快照/重规划历史：`?project=&limit=100`；返回任务数、失败数、重规划次数、history 与计划任务清单 |
| `/api/runs/detail` | GET | 单 run 回放：`?project=&run_id=&offset=&limit=&agent=`；`agent` 按 actor/agent_name/role 过滤消息级事件；响应新增 `review_issues`（含 issue_id/criterion/evidence/repro_command/verified/disposition 等）与 `review_summary`/`review_verdict` |
| `/api/config` | POST | 分块保存设置（`{llm?, scheduler?, web?, ...}`；键缺失=保持现值）。`web.auth_password` 清空且无 `api_keys` 时，非回环 host 自动收回 `127.0.0.1`（关闭手机远程连接，消息中说明） |
| `/api/settings/profiles` | GET | 配置场景预设（T-04）：返回 `recommended` 与 3 档只读预设 `personal_fast` / `intranet_trusted` / `strict_team` 的元信息、`toggles` / `enabled` / `disabled`、`budget_defaults` 与 `project_defaults` |
| `/api/settings/apply-profile` | POST | `{profile}` 应用指定配置预设：保留已有 LLM 凭据/引用与 projects 列表，热重载调度器并写审计日志 `settings.apply_profile`；非法预设名返回 400 |

### 调度与任务

| 端点 | 方法 | 说明 |
| --- | --- | --- |
| `/api/scan` | POST | 立即触发一轮调度扫描 |
| `/api/task` | POST | 新建/编辑任务：`{project, id(空=自动), title, priority, status, description, assignee?, depends_on?, requires_human_approval?, base_version?, force_overwrite?}`；`id+base_version` 不符 → `409`。`requires_human_approval` 三态：`true` 必等审批 / `false` 不等 / `null` 或省略 = 清除标注跟随全局开关 |
| `/api/task/batch-create` | POST | 任务源 M1 批量添加：`{project, text?, items?: [{title, priority, description?}], defaults?: {priority, assignee, labels}, skip_duplicates?, include_archived?, dry_run?}`；`text` 每行一个标题（支持 Markdown 列表符与行首 `[P1]`/`P1:`），`items` 为看板逐行输入的 `{title, priority, description?, source?}`；返回 `created/skipped/errors/items` 与逐行 `line/status/reason/body_chars`。`dry_run=true` 只预览不写盘；审计只记行数与开关，不记标题/正文 |
| `/api/task/import-markdown` | POST | 任务源 M1 文档导入：`{project, files: [{name, content}], defaults?, skip_duplicates?, include_archived?, dry_run?}`；仅接受 `.md`/`.markdown`，单文档 ≤200 KB、单批 ≤50 个且总大小 ≤400 KB；标题优先取 frontmatter `title`，其次首个一级标题（ATX/Setext），否则用文件名；其余内容写入任务正文，frontmatter `priority` 仅合法 `P0`~`P4` 时生效。`dry_run=true` 返回识别出的 `title/priority/description/source/body_chars` 供预览；导入正文会清理保留的 `<!-- orcsy:... -->` 系统节标记；审计只记文档数与开关，不记文件名/标题/正文 |
| `/api/task/status` | POST | 任务状态变更（不接受 `awaiting_approval`，见下方状态域说明）；`cancelled` / `blocked` / `done` 改回 `open` 即重新入队（清除上一轮 `finished_at`、写 `requeue_seq`，已归档任务回迁 `tasks/`），执行中任务拒绝直接改状态 |
| `/api/task/delete` / `/api/task/clear` | POST | 删除 / 清空任务（连同其评论） |
| `/api/task/reorder` | POST | 任务排序 |
| `/api/task/stop` | POST | 强制停止执行中的任务 |
| `/api/task/transaction` | GET | 任务最近一次（或 `run_id` 指定）事务摘要：状态/base_commit/isolation/worktree_exists/rollbackable/进程端口计数 |
| `/api/task/rollback` | POST | 人工回滚任务事务 `{project, id, run_id?}`：恢复 worktree 到事务基线并清理进程/端口；仅看板登录会话，API Key 拒绝；执行中/已回滚/worktree 不存在时 400 |
| `/api/task/review/disposition` | POST | 人工逐条接受/驳回 AI 审查意见 `{project, id, run_id, issue_id, action: accept\|reject, reason?}`；驳回理由必填；仅看板登录会话，API Key 拒绝；执行中任务 400。写回该 run 的 `review.json`，追加 `review_issue_disposition` 事件与审计 `task.review_disposition`；返回 `{issue, blocking_remaining, rejected, all_blocking_rejected}` |
| `/api/project` | POST | 新建/编辑项目（含小组、专属模型/审查覆盖、合入前 CI 门禁 `ci`、确定性质量门 `quality_gate` 与外部知识引用 `knowledge_refs`；`original_name` 供改名） |
| `/api/project/delete` / `/api/project/discard` / `/api/project/resume` | POST | 移除 / 丢弃 / 熔断恢复 |
| `/api/project/commit` | POST | 人工把关提交：`{project, message, push?}` |
| `/api/project/task-sources/test` | POST | 第三方任务源「测试连接」：`{project, source, credential?}`；草稿配置 + 草稿凭据（留空时对已保存来源按 `source.id` 回查已存凭据引用）；不保存、不写任务；返回 `{ok, message, ...}` |
| `/api/project/task-sources/scopes` | POST | 列出任务源可选面板/项目：`{project, source, credential?}` → `{ok, scopes: [{id, name, parent}]}`；不保存、不写任务 |
| `/api/project/task-sources/sync` | POST | 手动同步任务源：`{project, source_id, preview?, item_ids?}`；`preview=true` 只返回 `items`（含 `exists` 标记）不落盘；`item_ids` 勾选导入；返回 `{ok, project, source_id, total, imported?, skipped?, failed?, errors?, last_run_at?}`；写审计 `task_source.sync`（只记导入/跳过/失败数量） |

### 连接与系统信息

| 端点 | 方法 | 说明 |
| --- | --- | --- |
| `/api/system/endpoints` | GET（免登录） | 可达地址清单与鉴权开关（连接向导用；不含凭据） |
| `/api/system/qr` | GET（需登录） | `?url=` → SVG 连接二维码 |

### 变更语义承诺

- `POST /api/config` 的**键缺失 = 保持现值**（全部分区一致）——看板分块保存
  与第三方脚本的局部更新都依赖此语义，变更需走 deprecation 流程。
- `POST /api/config` 的 `update.channel` 取 `latest` / `stable`（非法值返回 `400`）；
  缺键保持现值。通道只影响 Orcsy 程序自更新；手动导入本地安装包不受限制。
- 任务状态域：`open / in_progress / done / blocked / cancelled`，外加审批挂起态
  `awaiting_approval`（2026-11-30 新增，见 [`design-task-comments-approval.md`](design-task-comments-approval.md)）。
  **这是对原「五状态固定」承诺的一次显式扩展**，兼容性约定如下：
  - 消费方**读取**任务列表/`GET /api/task` 时可能遇到 `awaiting_approval`，应按「未在执行、
    等待人工」处理，**不要**当成非法状态丢弃或报错；不识别时按 `open` 之外的静止态展示即可。
  - 消费方**写入** `POST /api/task/status` 不能直接设成 `awaiting_approval`（返回 `400`）；
    挂起只能经 `/api/task/approval/request`，保证每次挂起都有审批请求留痕。
  - 未启用任务审批门（默认关闭）时不会产生该状态，既有工作流不受影响。
- `/api/task` 的乐观锁：编辑已有任务时可携带最近一次 `GET /api/task`
  返回的 `version_token` 作为 `base_version`；提供基准且版本不符时返回
  `409` 与最新任务内容（`latest_task`）。未提供基准时直接保存；
  `force_overwrite: true` 可跳过版本比对。
- `POST /api/project` 的 `ci` / `quality_gate` 键缺失 = 保持原值（兼容旧调用方）；
  显式 `null` = 清除。`runner` 取 `builtin`（默认）或 `external`；external 时
  `harness` 必须引用配置顶层 `harnesses` 注册表中的名称，否则返回 `400`。`ci.steps[].command` 为 argv 数组（不经 shell）且须在项目命令
  白名单内；非法结构/重复步骤名/超时越界返回 `400`。`quality_gate.fail_on` 取
  `major`（默认，blocker/major 阻断）或 `blocker`，`exclude` 为相对项目根的 glob 数组。
  两者默认关闭，未配置时任务执行与合入行为完全不变。
- `POST /api/project` 的 `team.members[]` 支持成员级 `runner`（`""` 继承项目 /
  `builtin` / `external`）与 `harness`（external 时必须引用注册表）；键缺失 = 保持该成员
  原值，显式 `""` = 清除覆盖；`produces_code` 缺键同样保持原值。`GET /api/state` 的
  `team.members[]` 返回原始覆盖值，`team_members_effective[]` 返回最终生效的
  `runner` / `harness`（不产出代码的角色已回落 `builtin`）。
- `POST /api/project` 的 `task_sources` 键缺失 = 保持原值（新建项目可省略，旧调用方不受影响）；
  显式 `[]` = 清空。每项结构见 [`design-task-sources.md`](design-task-sources.md) §4
  （`id/type/label/enabled/base_url/scope/filters/mapping/options/pull`）。凭据：
  请求里的明文 `credential` 只在保存时写入 SecretStore，配置文件只存 `credential_ref`；
  未回传 `credential` 且未给 `credential_ref` 时沿用已保存来源的引用；`GET /api/state`
  的 `task_sources[]` 不回传 `credential_ref`，只出 `credential_configured` 标记与 `sync`
  状态；`GET /api/state` 另出 `task_source_types`（已注册适配器 `{type, key, label}`）。
  当前内置适配器：`azure_devops`（短键 `ado`）与 `zentao`（短键 `zt`，REST API v1 18.x+；`scope.object` 为 `task` 时按 `execution_id` 拉任务、为 `story`/`bug` 时按 `product_id` 拉需求/Bug，详见 [`design-task-sources.md`](design-task-sources.md) §5.1）。
- `POST /api/project` 的 `knowledge_refs` 键缺失 = 保持原值；显式 `null` 或 `[]` = 清空。每项结构见 [`design-knowledge-references.md`](design-knowledge-references.md) §2（`id/title/description/kind/path|url/enabled`，单项目最多 50 条，`id` 为 `[a-z0-9][a-z0-9_-]{0,39}` 且唯一）；`kind=file/dir` 的 `path` 必须是项目根内相对路径（禁止绝对路径、`..` 与 `.git`），`kind=url` 只接受 http(s)、必须有主机名且不得带用户名/密码。`GET /api/state` 项目对象的 `knowledge_refs` 返回规范化条目（无凭据）；URL 主机随项目配置自动派生进出网白名单。

## 已知非契约端点（会变，勿依赖）

任务评论区与任务审批门（0.x 节奏演进，稳定后再评估纳入冻结面）：
`/api/task/comments`（GET 列表 / POST 发表，`@成员` 触发只读意见；POST 对已归档或
终态（done/cancelled）任务返回 `400`——只读回看）、
`/api/task/adopt-comments`（POST `{project, id, comment_ids}` 把评论采纳进任务正文
「补充需求」节；仅 open/awaiting_approval/blocked 可用，awaiting 采纳即编辑——
凭证作废、写回 `open` 重新触发审批），
`/api/task/approval/request`（POST 人工发起审批）、`/api/task/approval`
（POST `{project, id | ids, approved, comment}`，`comment` 必填；**API Key 不可代批**，返回 `400`）。

项目群聊与 @指派（0.x 节奏演进，稳定后再评估纳入冻结面）：
`/api/project/chat`（GET `?project=` → 消息列表 + 可 `@` 成员 + 最后一条摘要；POST
`{project, body}` → 解析 `@成员` → 建任务并写 `assignee`：0 个 @ 走 PM 拆单、1 个 @
定向指派该成员、≥2 个 @ 建任务并逐成员征求只读建议；未知成员/空消息返回 `400`）。

`/api/eval/*`（清单预览/后台报告/工件包下载）、`/api/llm/*`、`/api/mirror/*`、`/api/skill/*`、`/api/update/*`、`/api/browse`、
`/api/mkdir`、`/api/artifact`、`/api/audit`、`/api/egress`、`/api/guide`、
`/api/approval`、`/api/risk-approval`、`/api/risk-approval/callback/*`、
`/api/runlog/*`、`/api/dashboard/*`、`/api/backup`、
`/api/archive` 等仍按 0.x 节奏演进，
1.0 后逐一评估是否纳入冻结面。
