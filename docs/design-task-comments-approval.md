# 任务评论区（#11）与任务级人类审批门（#12）设计与落地

> 状态：**已实现（默认关闭， opt-in）**｜2026-11-30
> 关联：[`roadmap.md`](roadmap.md) §8.3、[`design-risk-approval.md`](design-risk-approval.md)、
> [`design-review-agent.md`](design-review-agent.md)、[`api.md`](api.md)

## 1. 定位与边界

两者构成「人在回路」的协同底座，都作用于**任务维度**：

| | #11 任务评论区 | #12 任务级人类审批门 |
| --- | --- | --- |
| 时机 | 任务全生命周期，异步、不打断执行 | **执行前**，决定「做不做」 |
| 形态 | 任务级持久化评论线程，`@` 小组成员征求只读意见 | 任务挂起为 `awaiting_approval`，等人同意/拒绝 |
| 与风险审批的关系 | 无 | 风险审批在**合入前**（变更级 quorum），两者独立、可同时开启、互不替代 |

**明确不做**：评论修改/删除（append-only）、未读跨设备同步、评论富文本渲染
（按纯文本 + 保留换行展示，不做 HTML 渲染）、跨项目 `@`、按角色/账号的审批权限
（审批人模型沿用「看板登录会话」单用户模型，RBAC 属 1.x 风险审批 2D）。

## 2. 未决产品政策的默认取值

roadmap §8.1 列出的未决项，本轮按下列默认值实现。它们是**可配置或可后改的默认值**，
不是已确认的长期承诺：

| 未决项 | 默认取值 | 调整方式 |
| --- | --- | --- |
| `@` 可触发的 Agent 范围 | 仅本项目：小组模式 = 已启用成员（按成员 ID 或名称）；单兵模式 = 项目 Agent 一个候选（`agent`） | 后续按需求扩展（跨项目、按角色） |
| 意见是「仅建议」还是可阻断 | **仅建议**：@Agent 回复只是评论，不改任务状态、不占执行锁 | — |
| 单任务并发 / 每日预算 | 单任务并发 1、全局并发 2、单任务每日 20 次、单次最多 8 轮只读探索 | `task_comments` 节 |
| 审批人范围 | 看板登录会话（含未开鉴权的本机访问）；**API Key 不可代批**（与风险审批同规则） | 1.x 账号/RBAC |
| 超时默认值与到期动作 | 默认不超时（`timeout_minutes: 0`）；可配 1~10080 分钟，动作 `block`（转受阻）/ `reject`（视为拒绝）/ `remind`（仅提醒一次，继续等待） | `task_approval` 节 |
| 拒绝后去向 | 置 `blocked`（`block_reason: approval_rejected`），人工可重新入队；**重新入队会再次触发审批** | — |
| 批量审批 | API 支持 `ids` 数组；看板本轮只做逐条审批 | — |

## 3. 数据模型

### 3.1 评论（#11）

按任务 sidecar 持久化，append-only JSONL：

- 活跃任务：`<tasks_dir>/.comments/<task_id>.jsonl`
- 已归档：`<tasks_dir>/.comments/done/<task_id>.jsonl`（随任务归档/回迁一起移动）

每行一条记录：

```json
{"id": "c-ab12cd34", "task_id": "P1-fix-login", "author": {"type": "human|agent|system", "id": "user", "name": "用户"},
 "body": "markdown", "mentions": ["backend"], "reply_to": "", "run_id": "", "kind": "comment|approval_request|approval_decision|approval_reminder|mention_status",
 "created_at": "2026-11-30T10:00:00+08:00"}
```

- `mentions` 是解析后的成员 ID 列表（去重保序）；未知成员在提交时**整条拒绝**并报错，
  不静默丢弃（避免「以为 @ 到了其实没有」）。
- `reply_to` 指向被回复的评论 ID；@Agent 的回复 `reply_to` = 触发它的那条评论。
- `.comments/` 以点开头：`scan_tasks`/`collect_task_statuses` 只扫 `*.md`，天然不受影响；
  目录位于项目仓库内，是否纳入版本管理由项目自己决定（建议 `.gitignore`）。
- **归档/终态只读**：已归档或 done/cancelled 的任务 GET 仍可回看线程；POST 发表返回
  400（与看板只读态一致）；征求意见期间被归档的在途 `@` 由运行器回一条终态说明并
  消费（说明并回归档 sidecar，不在归档任务上消耗 token）。
- **采纳进正文**：评论区对执行器不可见（讨论与依据），正文才是唯一真值；「采纳到
  正文」把评论追加进正文「补充需求（评论区采纳）」节（在「## 执行进度」之前，已有
  该节则节内追加），Agent 下轮执行即见。仅 open / awaiting / blocked 可用；awaiting
  采纳视为编辑——批准凭证作废、写回 `open`、重新触发审批；in_progress / 终态 / 归档
  拒绝（执行中改正文会撞租约指纹）。采纳后在评论线程回一条系统说明，正文与线程
  互为对照。

### 3.2 任务文件新增字段（#12）

- frontmatter `requires_human_approval: true | false`，缺省 = 继承全局开关。
- 新状态 `awaiting_approval`。任务文件是唯一真值：处于该状态即「有待审批」，
  无需额外的审批请求表，进程重启后自然恢复。
- **批准凭证** `approval_granted: <审批决定评论ID>`：人类同意时写入。
- 审批请求/决定的原文落在评论区（`kind=approval_request` / `approval_decision`），
  决定同时写入任务正文「## 执行进度」节，任务文件自身即可读。

#### 为什么需要批准凭证

任务标注了 `requires_human_approval: true` 时，「同意 → 回 open → 下一轮调度」会
让闸门**再次**看到「open + 标注 true」而重新挂起——同意永远放行不了，变成死循环。
凭证让闸门区分「还没批」和「刚批过」：

| 时刻 | 凭证状态 | 效果 |
| --- | --- | --- |
| 挂起 | 清除 | — |
| 人类同意 | 写入（值 = 决定评论 ID） | 闸门放行 |
| 调度器领取（标 in_progress） | **消费（删除）** | 批准只对紧接的那一次执行有效 |
| 看板编辑任务 | 消失（整体重写 frontmatter） | 改了内容就得重新审批 |
| 拒绝 / 超时 | 不存在 | 转 `blocked`；重新入队再次触发审批 |

因此返工（审查不通过）→ 重新入队、受阻 → 人工重开，都会**重新**触发审批；凭证只在
「同意 → 紧接的一次执行」之间短暂存在。`approval_granted` 与 `status`、`requeue_seq`
一样列入租约指纹的系统字段（`claims._SYSTEM_KEYS`），消费凭证不会触发
`fingerprint_changed` 误判。

### 3.3 配置

```yaml
task_approval:
  enabled: false            # 全局开关：未标注的任务是否等待审批
  timeout_minutes: 0        # 0 = 不超时；1~10080
  timeout_action: block     # block | reject | remind

task_comments:
  enabled: true
  max_concurrent: 2         # 全局在途 @Agent 运行数
  max_per_task: 1           # 单任务并发
  max_per_task_daily: 20    # 单任务每日 @Agent 运行上限
  max_turns: 8              # 单次只读探索轮数上限
```

两个节都是可选键、默认值保持现有行为（审批门关、评论开），不升 `config_version`。

## 4. 状态机（#12）

```
                 触发条件成立（任务标注 > 全局开关）
open ───────────────────────────────────────────▶ awaiting_approval
  ▲                                                   │
  │ 同意（意见必填）                                   │ 拒绝 / 超时(block|reject)
  └───────────────────────────────────────────────────┤
                                                      ▼
                                                   blocked（block_reason=approval_rejected / approval_timeout）
awaiting_approval ──人工撤销──▶ cancelled
```

触发判定：

| 任务标注 | 全局开关 | 结果 |
| --- | --- | --- |
| `true` | 任意 | 等待 |
| `false` | 任意 | 不等待 |
| 未标注 | 开 | 等待 |
| 未标注 | 关 | 不等待 |

- 挂起发生在**调度器领取时、建 worktree 与调用模型之前**：等待期零 token、零 worktree。
- 不等待的任务不产生任何审批记录，行为与现在完全一致。
- 同意 → `open`（写入 `requeue_seq` 插队 + 批准凭证，下一轮放行一次）；拒绝 → `blocked`。
- 通用状态接口不允许直接写成 `awaiting_approval`（必须经审批接口，保证留痕）。
  等待中的任务被人工改回 `open` 不会绕过审批：没有批准凭证，下一轮扫描重新触发。

## 5. @Agent 运行（#11）

```
人类评论含 @成员 ──▶ 解析 mention ──▶ 入内存队列（持久化真值 = 评论文件里
                                          「有 mention 且无对应回复」的 (评论, 成员) 对）
      ┌──────────────────────────────────────────┘
      ▼
MentionRunner（后台线程池） ──▶ 只读工具循环 ──▶ 回帖（author.type=agent）
```

- **幂等去重**：回复的存在即消费凭证。同一评论里同一成员只跑一次；进程重启后
  重新扫描评论文件，未回复的 mention 自动续跑，已回复的不再跑。
- **只读**：工具集固定为 `list_dir / find_files / read_file / grep / read_skill / finish`，
  在主工作区根目录运行，不建 worktree、不注册任务控制（不占执行锁、不响应「强制停止」）。
- **上下文**：任务标题与正文 + 被回复线程的最近评论（截断）+ 当前 diff
  （优先取最近一次 run 的 `diff.patch` 工件，否则取主工作区 diff）+ 成员角色提示词。
- **预算**：并发与每日上限见 §3.3；项目当日预算已耗尽时直接回帖说明，不调用模型。
  用量以 `kind=comment` 记入用量台账。
- **留痕**：每次运行是一个独立 run（`role` = 成员 ID），事件进运行台账；
  评论增删与审批决定进审计日志（只记元数据，不记正文）。
- **脱敏**：沿用 LLM 出口统一脱敏；评论文件与任务文件一样保留作者原文。
- **失败**：模型调用失败时回一条 `kind=mention_status` 的说明评论，不无限重试。
- **停机**：`Scheduler.stop()` 联动 `MentionRunner.stop()`（Ctrl+C / 托盘退出 /
  更新重启的 `_cleanup` 与 atexit 都汇聚到它）——不再拾取新 @、取消尚未开始的
  排队项，并置位全部在途 `stop_event`，运行在工具/轮次边界协作退出（`llm` 的
  三处检查点抛 `TaskStopped`，按 cancelled 收尾）。被中断的 @ 不回帖，mention
  留在待回复队列，下次启动自动续跑；进程退出等待以「一次在途模型调用」为上界。
  对已停机运行器重新注入解析器（新 Scheduler 实例）即恢复服役（重建线程池）。

#### `@` 的解析规则（前后端必须一致）

`@` 前面不能是字母/数字/下划线/`@`（避免把邮箱 `a@b` 当成提及），但**允许紧跟 CJK 文字**——
中文没有词间空格，「想听听@张三」是最自然的写法。看板 `TaskComments.vue` 的补全正则与
后端 `task_comments._MENTION_RE` 实现同一规则，改动任一处必须同步另一处。

> 实现时的坑：Python 的 `\w` 在 Unicode 下**包含汉字**，用 `(?<!\w)` 会把「想听听@」判成
> 非提及；必须用显式的 ASCII 类 `(?<![A-Za-z0-9_@])`。

#### 单兵模式

没有启用项目小组时，唯一可 `@` 的候选是「项目 Agent」（ID 固定为 `agent`）。此时成员的模型
配置取自执行器：`TaskExecutor.llm` **就是 `LLMConfig` 本身**（执行器内部
`LLMClient(self.llm)` 直接拿它当配置），不是带 `.cfg` 的客户端对象。

#### 运行器拿到的 Agent 名单

调度器内部按**列表**持有 Agent，看板按**映射**持有。运行器的 `_safe_agents()` /
`scan_pending()` 统一把两种形态归一成 `{项目名: Agent}`，调用方不必关心。

### 5.1 实现过程中由测试 / 真实走查抓到的缺陷（留档防回归）

| 现象 | 根因 | 守卫 |
| --- | --- | --- |
| 同意后任务永远放行不了（同意 → open → 再次挂起） | 没有批准凭证，闸门无法区分「没批」和「刚批过」 | `approval_granted` 凭证（§3.2）；`test_task_approval` |
| 放行后执行完成却 `blocked`：`fingerprint_changed` | 领取时消费凭证改写了任务文件，租约指纹把系统字段当成了用户内容 | `claims._SYSTEM_KEYS` 加入 `approval_granted` |
| 归档时评论文件没跟着走 | `move_comments` 源/目标方向写反 | `test_task_comments` 存储检查 |
| 调度周期开头的 `@` 续跑静默失败 | `run_cycle` 把列表传给了要映射的 `scan_pending` | 两种形态归一；列表形态的测试 |
| 单兵模式 `@agent` 回「成员已不在小组」 | 测试替身把执行器 llm 写成 `.cfg` 形态，与真实对象不一致（假阳性） | 改用**真实** `ProjectAgent` 跑单兵路径 |
| 中文后接 `@` 不触发补全 / 后端解析不到 | 见上文 `\w` 含汉字 | 前后端各自的正则回归用例 |
| 待审批任务不出现在顶栏角标 | 角标只数了工具审批与风险审批 | `App.vue` 的 `pendingApprovals` 计入任务审批 |
| 每日上限回帖把 mention 永久消费，「明日自动恢复」落空 | 上限说明带 `mention_of`，被 `pending_mentions` 当成已答 | 可恢复说明（上限）不带 `mention_of` 留在待回复队列 + 每对每日一条防刷屏守卫；`runs_today` 只数真实 agent 回复；终态说明（离组/预算/失败）保持消费（`test_task_comments`） |
| 审批端点 ID 未过合法性校验（`../` 可拼出目录外路径） | `/api/task/comments` 有 `task_path` 校验，审批端点直接 `find_task` | 共享 `task_model.TASK_ID_RE`：request 抛 400、respond 单条进 failed（`test_task_approval`） |
| 同意后未插队（设计说写 `requeue_seq`，主路径没写） | 早期断言经由「拒绝→手工重开」间接路径恰好带上了残留值，掩盖了主路径缺失 | `respond()` 同意分支显式写 `requeue_seq`（系统字段不进指纹）（`test_task_approval`） |
| 挂起写盘失败会放行执行（fail-open） | `gate_if_needed` 直接返回 `_suspend` 的结果 | 写失败也返回 True 跳过本轮（fail-closed，下轮重试）（`test_task_approval`） |

## 6. API

沿用仓库现有的扁平路由风格（项目与任务 ID 走 body/query，而非路径参数）。
新端点先列入 `api.md` 的「非契约端点」：

| 端点 | 方法 | 说明 |
| --- | --- | --- |
| `/api/task/comments` | GET | `?project=&id=` → 评论列表、可 `@` 成员、未读的 mention 状态 |
| `/api/task/comments` | POST | `{project, id, body, reply_to?}` 发表评论；含 `@` 时入队 |
| `/api/task/approval/request` | POST | `{project, id}` 对 open 任务发起审批（人工挂起） |
| `/api/task/approval` | POST | `{project, id 或 ids, approved, comment}`；`comment` 必填；API Key 调用返回 400 |

## 7. 看板

- 任务弹窗新增「评论」区：评论流（作者类型徽标、时间、回复关系）、输入框、
  `@` 弹出成员补全（键盘上下选择、回车确认）；有待审批时顶部显示同意/拒绝按钮
  与意见输入（必填）。
- 任务卡片：`awaiting_approval` 状态标签（待审批）与评论数徽标。
- 顶栏「待审批」弹窗新增「任务审批」分区，与工具审批、风险审批并列。
- 设置页「调度与看板」新增「任务审批门」卡片（全局开关、超时时长、到期动作）。
- 任务编辑弹窗新增三态选项「执行前人工审批：跟随全局 / 必须 / 不需要」；
  PM 的 `create_tasks` 工具同步支持 `requires_human_approval`。

## 8. 验收

对应 roadmap §8.3 的验收条目，测试见 `tests/test_task_comments.py`、
`tests/test_task_approval.py`：

- #11：评论持久、重启可读、归档后可查；`@` 后出现回复且工作区无改动；
  未知成员报错；重复投递不重复回复；每日上限生效；审计与 run 有留痕。
- #12：四种组合判定正确；不等待的任务不产生审批记录；等待中的任务不建 worktree、
  无 token 消耗；同意后恢复执行；拒绝后不合入；意见入库；超时动作生效；
  重启后待审批可恢复；API Key 不可代批。
