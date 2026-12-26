# 邮件 / Webhook 告警设计（v1）

> 状态：**已实现（P1 + 审查/熔断/预算事件）**｜2026-12-07
> 关联：[`notify.py`](../orcsy/integrations/notify.py)（本地提醒）、[`approvals.py`](../orcsy/security/approvals.py)、
> [`risk_approval.py`](../orcsy/security/risk_approval.py)、[`task_approval.py`](../orcsy/tasks/approval.py)、
> [`review.py`](../orcsy/runtime/review.py)、[`resilience.py`](../orcsy/runtime/resilience.py)、
> [`design-credential-security.md`](design-credential-security.md)、[`design-egress.md`](design-egress.md)

## 1. 定位与边界

现有提醒只有「本机」：任务完成/受阻/待审批时播提示音 + 托盘气泡
（`notify.py:62-77`，cancelled 不提醒）。人不在电脑前时，需要人工确认的
审批、熔断、审查退回等事件就完全错过。

本设计新增**外部告警**：SMTP 邮件 + HTTP Webhook 两个推送通道，按可配置规则
把「需要人知道或确认」的事件推给提前设定的人。它与本地提醒并存，不替代看板
审批入口。

**不做（v1）**：

- 不做双向审批（Webhook 只通知；批准仍在看板或已有 Approval Provider）。
- 不做短信/IM 专属 SDK；钉钉/飞书/企微/Slack 自定义机器人用通用 Webhook 覆盖，
  预设 payload 模板放 v2。
- 不做多实例通道注册表（v1 各一个全局邮件/Webhook 配置；多通道后期再扩）。

## 2. 事件模型

### 2.1 事件类型与落点

事件分两类：**瞬时事件**（状态一次性变化，落点直接 `emit`）与**状态事件**
（未处理期间持续存在，由扫描线程按间隔检测/重复提醒）。

| kind | 类型 | 触发落点 | 说明 / 可用字段 |
| --- | --- | --- | --- |
| `task_done` | 瞬时 | `ProjectAgent._write_back_result` 的 done 分支（`agent.py:963-1125`） | 项目/任务/标题/commit/summary/run_id |
| `task_blocked` | 瞬时 | 同上 blocked 分支；`agent.py:1063-1067`（wait_retest 超限） | block_reason、block_notes、llm_error、QA 轮次 |
| `review_rejected` | 瞬时 | `_handle_review_fail`（`agent.py:1193-1233`） | 审查/CI/质量门来源、new_round/max_rounds、是否 final（达上限转 blocked） |
| `review_pending` | 瞬时 | `_handle_review_error`（`agent.py:1235-1275`） | 审查失败原因、补审轮次；达上限时同时发 `task_blocked` |
| `approval_pending` | **状态** | 扫描线程 | 工具审批（`ApprovalManager.pending()` `approvals.py:154-164`）、风险审批（`risk_approval.py:162-...`）、会签（`quorum_approval.py:549-...`）、任务级审批（`task_approval.list_pending` `task_approval.py:399`） |
| `project_paused` | **状态** | 扫描线程 | `resilience.project_pause_status()`（`resilience.py:322-339`） |
| `budget_paused` | **状态** | 扫描线程 | `agent.budget_paused`（`agent.py:465-476`），key 带日期 |
| `issue_pull_failed` | 瞬时/状态（默认关） | 扫描线程读 `scheduler.issue_pull_status` | 项目、interval、last_error |
| `review_conflict` | 瞬时（默认开，P2） | `executor._review_active` 冲突分支（`executor.py:844-862`） | 审查模型与任务模型同名导致审查被静默跳过 |

> 实现说明（2026-12-07）：v1 已接入 `task_done` / `task_blocked` / `review_rejected` /
> `review_pending` / `approval_pending` / `project_paused` / `budget_paused`。
> `issue_pull_failed` 与 `review_conflict` 为预留事件（规则默认关、暂不发送），
> 后续按需接入，不影响现有配置兼容。

**为什么任务事件不在 executor 收尾统一发**：executor 收尾时
`result.outcome` 对「审查不通过」一律是 blocked（`executor.py:2062`），
而 agent 层随后可能把它改回 open 返工（`agent.py:1208-1217`）。在 executor
发会误报「任务受阻」。统一在 agent 回写最终状态处发，语义准确；本地
`notify_task_end` 保持原样（其「返工也报受阻」的旧噪音可另行修，不在本设计范围）。

### 2.2 事件上下文（Payload 统一结构）

```json
{
  "id": "evt_20261207_ab12cd34",
  "kind": "approval_pending",
  "level": "warning",
  "occurred_at": "2026-12-07T09:30:00+08:00",
  "project": "orcsy",
  "task_id": "orcsy-123",
  "task_title": "支付回调重试",
  "priority": "P1",
  "status": "awaiting_approval",
  "reason": "等待人工批准执行 run_command",
  "approval": {"type": "tool", "id": "8f2c…", "tool": "run_command",
               "timeout_at": "2026-12-07T09:40:00+08:00"},
  "review": {"verdict": "fail", "round": 2, "max_rounds": 3, "source": "review"},
  "risk": {"level": "high", "files": 12, "additions": 340, "deletions": 87,
           "external_url": "https://gitlab.example.com/…"},
  "link": "http://127.0.0.1:5116/#/projects",
  "summary": "……（≤500 字符，已脱敏）"
}
```

邮件正文使用同一组字段的纯文本排版；Webhook 直接发上述 JSON。
`link` 取 `config.web.public_url`，未配置时用 `http://<监听地址>:<port>`
（`0.0.0.0` 时回退 127.0.0.1 并提示配置 public_url）。任务详情没有独立 URL，
链接落到项目页并附 project/task_id。

## 3. 规则与「触发间隔」

三类间隔，分别解决不同问题：

| 配置项 | 作用 | 默认 |
| --- | --- | --- |
| `scan_seconds` | 状态事件扫描周期（待审批/熔断/预算） | 30s（10~300） |
| `cooldown_seconds` | 同一事件键（kind+project+task[:id]）在该窗口内只发一次，防重复/风暴 | 按事件（见下表） |
| `repeat_interval_seconds` | **未处理的状态事件**每隔多久再提醒一次，直到解决 | 审批 1800s，其余 0 |
| `max_repeats` | 重复提醒次数上限（不含首次；0 = 不重复） | 6 |
| `max_per_minute` | 全局限流（所有通道合计），超出记 suppressed 审计 | 30 |

规则键 = `kind`；每条规则可独立开关、选通道、设间隔、按项目/优先级过滤：

```yaml
alerts:
  enabled: true
  scan_seconds: 30
  max_per_minute: 30
  channels: { email: {...}, webhook: {...} }   # 见 §5
  rules:
    task_done:
      enabled: true
      channels: [email, webhook]
      cooldown_seconds: 0        # 每个完成事件都发；P3 可加摘要窗口
    task_blocked:
      enabled: true
      channels: [email, webhook]
      cooldown_seconds: 300
      projects: []               # 空 = 全部项目
      priorities: []             # 空 = 全部优先级（如 [P0, P1] 只报高优）
    approval_pending:
      enabled: true
      channels: [email, webhook]
      cooldown_seconds: 0
      repeat_interval_seconds: 1800
      max_repeats: 6
    review_rejected:
      enabled: true
      channels: [email, webhook]
      cooldown_seconds: 600
    review_pending:
      enabled: false             # 自动补审多数情况无需打扰
      channels: [email]
      cooldown_seconds: 3600
    project_paused:
      enabled: true
      channels: [email, webhook]
      cooldown_seconds: 0
      repeat_interval_seconds: 3600
      max_repeats: 6
    budget_paused:
      enabled: false
      channels: [email]
      cooldown_seconds: 0
    issue_pull_failed:
      enabled: false
      channels: [webhook]
      cooldown_seconds: 3600
```

默认值原则：**审批/熔断/受阻必须打扰；完成按需求默认开；自动可恢复的
（review_pending、预算软停、Issue 拉取失败）默认关**，避免一上线就刷屏。

### 3.1 状态事件的去重与恢复

- 事件键：`approval:{type}:{id}`（任务级用 `approval:task:{project}:{task_id}`）、
  `paused:{project}`、`budget:{project}:{YYYY-MM-DD}`。
- 首次发现即发；未解决则按 `repeat_interval_seconds` 重发，`max_repeats` 封顶；
  解决（审批消失/项目恢复）后删除键，下一次新事件重新计数。
- 去重状态在内存 dict，落盘 `<state_dir>/alerts_state.json`（`claims_state_dir(config)`
  同目录；原子写、7 天过期清理）。重启不重复轰炸、重复计数可续。
- 瞬时事件同样记录 `cooldown_seconds` 窗口，防止 executor/agent 双路径或重跑重复。

## 4. 配置设计

新增顶层分区 `alerts`（与 `notify` 并列；`notify` 继续管本地声音/托盘）：

```yaml
alerts:
  enabled: false                 # 默认关闭：不配置就不出网
  scan_seconds: 30
  max_per_minute: 30
  channels:
    email:
      enabled: false
      smtp_host: ""
      smtp_port: 465
      security: ssl              # ssl | starttls | none
      username: ""
      password_ref: ""           # 建议 secret://orcsy/alerts/smtp
      from: ""                   # 空 = username
      to: []                     # 收件人，最多 20 个
      subject_prefix: "[Orcsy]"
      verify_tls: true
      timeout_seconds: 15
    webhook:
      enabled: false
      url: ""                    # http(s)，可含 token；回环地址允许（本地桥接）
      secret_ref: ""             # 可选 HMAC 签名密钥（secret://…）
      verify_tls: true
      timeout_seconds: 10
      headers: {}                # 自定义头（如 Authorization）；敏感值放 secret_ref
  rules: { ...见 §3... }
```

校验与写回（按仓库既有教训逐项落实）：

- `config.py`：新增 `AlertConfig`/`AlertEmailConfig`/`AlertWebhookConfig`/
  `AlertRuleConfig`（放在 `NotifyConfig` `config.py:710` 附近）；`AppConfig` 加字段
  （`config.py:1943` 附近）；`load_config` 加解析块（仿 notify `config.py:2862-2870`，
  数字用 `_cfg_int`/`_cfg_bool`、枚举/URL/邮箱/间隔范围强校验）。
- `save_config` **必须**写回 `alerts` 全量（`config.py:3327` 附近；漏写会被任意
  一次看板保存静默重置——update/notify 的历史教训）。
- 密钥：SMTP 密码与回调签名密钥照 LLM `api_key_ref` 方案（`config.py:550-553`、
  `_llm_to_yaml` `config.py:3193-3211`）走 `SecretStore`，config.yaml 只存 ref；
  看板三态保存（缺键=保持、空串=清除、非空=换新，`settings_service.py:145-160`）。
- `config.example.yaml` 与 `orcsy/__main__.py:16` 的 `CONFIG_EXAMPLE` 必须同步
  （`tests/test_config_example.py` 逐字节比对）；`tests/config_samples/config-*.yaml`
  补样本（`tests/test_config_roundtrip.py` 的顶层键覆盖检查会强制）。
- `egress.py::_collect_urls` 追加 webhook URL 主机（`egress.py:345-413`），
  发送时再 `egress.check(url, purpose="alert_webhook")`；SMTP 是 TCP 直连，
  不经过 HTTP 白名单（文档写明）。

## 5. 通道实现

### 5.1 邮件（stdlib，不新增依赖）

- `smtplib.SMTP_SSL`（465）或 `SMTP` + `starttls()`（587）或明文（`none`，
  界面红字警告）；`email.message.EmailMessage` UTF-8 纯文本，先不加 HTML。
- 认证：`username` 非空才登录；密码从 SecretStore 取。`from` 缺省 = username。
- 收件人用 `email.utils.parseaddr` 校验；主题/发件人去掉 CR/LF（防头注入）；
  收件人上限 20、主题 ≤200 字、正文 ≤8000 字。
- 发送在独立 worker 线程；超时 `timeout_seconds`；失败重试 3 次（1s/5s 退避），
  认证失败不重试；错误只写日志/审计，不影响任务。

### 5.2 Webhook

- `httpx.Client(verify=..., timeout=..., follow_redirects=False,
  trust_env=not loopback)`（复用 `providers/base.py:78-103` 的回环处理：
  本机桥接不走系统代理）。
- POST JSON（§2.2），`Content-Type: application/json`、`User-Agent: Orcsy/<ver>`；
  自定义 headers 原样附加。
- 可选 HMAC：`X-Orcsy-Alert-Timestamp` + `X-Orcsy-Alert-Signature:
  sha256=hex(HMAC_SHA256(secret, ts + "." + body))`（与审批回调
  `providers/base.py:110-142` 同构，但用独立头名避免混淆）。
- 2xx 成功；5xx/网络错误重试 3 次（1s/5s）；4xx 不重试（配置问题，重试无意义）。
- 投递语义为**至少一次**：重试可能产生重复，接收端可按事件 `id` 幂等；
  同一审批的重复提醒会生成新的 `id`，但 `approval.id` 不变，便于 receiver 聚合。
- 审计里只记 `scheme://host/path`（`egress._safe_url` 同款），query 里的 token 不落盘。

### 5.3 发送架构

新增 `orcsy/alerts/__init__.py`：

```
emit_event(event) ─┐
scan_tick(agents) ─┴→ 规则过滤/冷却/限流 → queue.Queue(maxsize=500)
                                          → alerts-send daemon 线程（串行发送+重试）
                                          → audit alert.sent / alert.failed / alert.suppressed
```

- `configure(cfg)`：模块级注入配置（仿 `notify.configure` `notify.py:34-37`）；
  在 `AppState._apply_config`（`web.py:2450-2473`）与 `Scheduler.reload_config`
  （`scheduler.py:170-193`）各加一行，启动路径 `web.py:555` 附近同样注入
  （CLI 无 web 层，由 Scheduler 负责）。
- `scan_tick`：由 Scheduler 新增 daemon 线程 `alerts-loop` 每 `scan_seconds` 调用
  （仿 `scheduler.py:366-385` 的 `issue-pull-loop`：`threading.Event` 分片等待、
  每次醒来重读配置、整体 try/except）。停止由 `Scheduler.stop()`（`scheduler.py:354`）
  联动，退出前最多等 5 秒冲刷队列。
- 发送失败/队列满/限流都只记日志与审计，绝不影响调度；任务执行链路保持旁路语义。
- 状态快照（队列长度、最近 10 次发送结果、上次错误）由 `alerts.status()` 提供，
  经 `/api/state` 曝光。

### 5.4 统一邮件模板

v1 只发 UTF-8 纯文本（不发 HTML/附件），所有事件共用一套骨架，按事件类型填充
专属字段块。渲染函数 `format_email(event) -> (subject, body)` 是纯函数
（放 `orcsy/alerts_mail.py` 或 `alerts.py` 内），便于快照测试。

**主题**（≤120 字；任务标题截断 40 字）：

```
[Orcsy][{级别}] {project} · {task_id 或 project} {task_title}
```

| 事件 | 级别标签 |
| --- | --- |
| `task_done` | `✅ 已完成` |
| `task_blocked` | `⚠ 受阻` |
| `review_rejected` | `⚠ 审查退回`（final=true 时 `⛔ 审查转人工`） |
| `review_pending` | `⚠ 审查异常` |
| `approval_pending` | `⏸ 待审批` |
| `project_paused` | `⛔ 熔断` |
| `budget_paused` | `⛔ 预算暂停` |
| 未知 kind | `ℹ 通知` |

示例：`[Orcsy][⚠ 受阻][pay-gateway] PAY-123 支付回调重试`

**正文骨架**（首行必须自包含，手机通知栏只显示前一两行）：

```
{一句话结论：发生了什么 + 是否需要人处理}

项目：{project}
任务：{task_id} {task_title}（{priority}）
状态：{status}
{事件专属字段块}

处理入口：{link}
时间：{occurred_at}
事件 ID：{event_id}

—— 本邮件由 Orcsy 自动发送，请勿直接回复。
```

**各事件专属字段块**：

| 事件 | 首行示例 | 专属字段 |
| --- | --- | --- |
| `task_done` | 任务已完成：支付回调重试 | 结果=已完成；提交=`abc1234`（已推送 main）；摘要；变更文件数/+增/-删；用时/轮次/tokens |
| `task_blocked` | 任务受阻，需要人工处理：连续 3 次审查不通过 | 原因分类码（`block_reason`）+ 中文说明；完整说明（`block_notes` ≤500）；关联任务/QA 轮次 |
| `review_rejected` | 审查不通过（第 2/3 轮），已自动返工 | 来源（review/ci/quality/security）；问题摘要（`review.summary` ≤500）；处置=自动返工 / 已达上限转人工 |
| `review_pending` | 审查执行失败（第 1/3 次），下轮自动补审 | 失败原因（`review.error`）；是否已转人工（final） |
| `approval_pending` | 有一项审批等待处理：run_command | 审批类型（工具/风险/会签/任务级）；等待内容（tool+`args_preview` ≤300 / 风险等级+文件数 / 会签进度）；超时时间；外部审批链接（会签 `external_url`） |
| `project_paused` | 项目因连续失败 5 次已自动暂停 | 触发规则（连续失败/失败率）；窗口统计；恢复方式（看板「恢复」或等待 auto_resume） |
| `budget_paused` | 项目今日 token 预算已用尽 | 已用/上限 tokens；恢复方式（次日自动恢复或调高预算） |

**完整示例（`task_blocked`）**：

```
任务受阻，需要人工处理：连续 3 次独立审查不通过，成果保留在 arranger/orcsy 分支。

项目：orcsy
任务：orcsy-124 导出性能优化（P1）
状态：blocked
原因：review_rounds_exceeded
说明：审查连续 3 次指出「导出 10 万行超时」，已停止自动返工。
分支：arranger/orcsy（WIP 提交 3d2f1a9）

处理入口：http://127.0.0.1:5116/#/projects
时间：2026-12-07 09:30:00 +08:00
事件 ID：evt_20261207_ab12cd34

—— 本邮件由 Orcsy 自动发送，请勿直接回复。
```

**渲染约束**：

- 所有动态字段先过 `MaskingSession().mask_text()` 再截断（顺序不能反，
  避免先截断把密钥切成半截漏检）；正文 ≤8000 字，摘要/说明 ≤500 字。
- 主题、发件人、收件人去掉 CR/LF（防邮件头注入）；正文保留换行。
- 未知事件走通用骨架（kind + summary），不丢告警。
- 邮件头附 `X-Orcsy-Event`（kind）与 `X-Orcsy-Event-Id`，方便用户在邮箱里
  建过滤规则；不设 Reply-To，Footer 注明勿回复。
- v1 文案固定简中；P2 可加 `alerts.language: zh | en`，模板按 key 渲染
  （与看板 i18n 解耦，避免后端依赖前端语言包）。

## 6. 看板与 API

新增设置分区 `alerts`（「通知与应用」组，`SettingsView.vue:92-100` 加 item，
图标 `campaign`）：

- 总开关 + 扫描间隔 + 每分钟上限。
- 邮件通道表单（host/port/security/username/password/from/to/prefix/TLS/超时），
  密码框三态：不回显、留空保持、输入换新；旁边「发送测试」。
- Webhook 通道表单（URL/签名密钥/自定义头/TLS/超时）+「发送测试」。
- 规则表：事件名 / 开关 / 通道多选 / 冷却秒 / 重复间隔秒 / 重复上限 /
  项目与优先级过滤；窄屏改卡片纵排。
- 最近发送（时间/事件/通道/成功失败/错误摘要），只读。

API：

- `POST /api/config` 增加 `alerts` 分块（`settings_service.save_settings` 加分支，
  只提交出现的块，缺字段沿用当前值；仿 notify `settings_service.py:497-505`）。
- `POST /api/alerts/test` `{channel: "email"|"webhook"}`：绕过规则与冷却发一条
  测试事件，返回 `{ok, sent, error}`；同样经过 egress/脱敏。
- `GET /api/state` 增 `alerts_cfg`（密钥掩码：`smtp_password_masked/configured`、
  `webhook_secret_masked/configured`、URL 掩码）与 `alerts_status`。
- 不新增「批准」入口：审批仍在看板现有面板。

## 7. 安全与合规

- **出网**：Webhook 主机自动进白名单（配置即允许）；未在名单/被拒绝写
  `audit egress.deny`。SMTP 不走 HTTP 白名单，界面明确提示「直连配置的主机」。
- **凭据**：SMTP 密码、Webhook 签名密钥走 SecretStore ref；`/api/state` 只回
  掩码与 configured；日志、审计与回调错误体不含密码。
- **内容脱敏**：邮件/JSON 正文发送前过 `MaskingSession().mask_text()`
  （`masking.py:158-207`），避免任务标题/原因里夹带的密钥外发；摘要截断 500 字。
- **注入防护**：邮件主题/头字段净化 CR/LF；Webhook 响应内容不解析、不回显；
  告警文案只由后端模板生成，不执行任务内容。
- **防风暴**：队列上限 500、`max_per_minute`、规则冷却、状态事件重复上限；
  超限记 `alert.suppressed` 审计而不是静默丢弃。
- **失败语义**：告警是旁路，失败不影响任务与审批；`alerts_status.last_error`
  让用户知道通道坏了。

## 8. 测试与验收

单元/集成（直跑式，沿用 `tests/test_notify.py` 风格）：

- 规则：冷却窗口、状态事件首次/重复/上限/解决后重置、项目与优先级过滤。
- 状态持久化：`alerts_state.json` 写读、重启不重复首报、7 天清理。
- 邮件：假 `smtplib` 替身，断言 TLS/认证/收件人/UTF-8/CR-LF 净化；认证失败不重试。
- 邮件模板：每种事件的主题与正文关键行快照、未知事件兜底、超长截断、
  「先脱敏后截断」顺序（半截密钥不外发）。
- Webhook：本地回环 HTTP 桩，断言 JSON 字段、签名校验、5xx 重试、4xx 不重试；
  非白名单主机被 egress 拒绝（回环放行）。
- 配置：`alerts` roundtrip、`config.example.yaml` 与模板一致、`alerts` 缺省关闭、
  密码三态与 `/api/state` 不泄明文（`tests/test_settings_contract.py` 式断言）。
- 端到端：fake LLM 跑完一个任务 → 回环 Webhook 收到 `task_done`；构造一个挂起
  审批 → 按注入时钟收到首次 + 第二次提醒；审批解决后停止。
- 回归：不启用 `alerts` 时零出网、零线程副作用（与今天行为完全一致）。

验收标准：

1. 任务完成/受阻、审查退回、四类待审批、项目熔断、预算暂停都能按规则推送。
2. 同一事件不重复轰炸；未处理审批按设定间隔提醒，处理完立即停止。
3. 邮件/Webhook 均可单独测试；配置错误在页面明确报错，不崩服务。
4. 关闭 `alerts` 与 0.38 行为一致；开启后发送失败不影响任务执行。

## 9. 分期与工作量（单人 + Agent 辅助估算）

| 阶段 | 内容 | 估算 |
| --- | --- | --- |
| P1（MVP） | 配置模型 + 校验/写回、`alerts.py` 分发器、邮件/Webhook 通道、done/blocked/审批扫描、设置页 + 测试按钮、核心测试 | 4~5 人日 |
| P2 | review_rejected/review_pending、熔断/预算/Issue 拉取、状态持久化与重复提醒、最近发送面板、审查冲突告警 | 2~3 人日 |
| P3（可选） | 摘要窗口（完成批量合并）、静默时段、钉钉/飞书/Slack payload 预设、多通道注册表 | 2 人日 |

依赖：无新增第三方依赖（`smtplib`/`email` 标准库 + 已有 `httpx`）。

## 10. 开放问题与建议

1. **完成通知的粒度**：v1 每任务一封，项目多时可能偏吵；建议 P3 加
   `digest_window_seconds`（窗口内合并成一封「N 个任务完成」摘要）。
2. **审查通过是否通知**：建议默认不通知（审查退回才需要人），需要时再加规则。
3. **通道实例数**：v1 各一个全局通道；如果确实要多收件组/多 Webhook，
   建议 P3 改成 `channels: {name: {...}}` 注册表（与 `storage_targets` 同构）。
4. **审批提醒的频率**：默认 30 分钟 × 6 次（约 3 小时）；用户可按规则改。
5. **审批链接**：任务详情暂无独立 URL；v1 落到 `/#/projects` 并带 task_id。
   若要做深链，需要给 ProjectsView 增加 `?project=&task=` 支持（独立小改动）。

## 11. 改动清单（已落地）

- [x] `orcsy/config/__init__.py`：`Alert*Config`、`AppConfig.alerts`、load 解析/校验、`save_config` 写回
- [x] `orcsy/config/__init__.py` / `orcsy/security/egress.py`：webhook 主机推导
- [x] `orcsy/alerts/__init__.py`：事件模型、规则引擎、队列/worker、邮件与 Webhook 通道、状态持久化
- [x] `orcsy/alerts/__init__.py`：统一邮件模板 `format_email` + 各事件字段块
- [x] `orcsy/agent/__init__.py`：done/blocked/review 事件（审批等状态事件由扫描器发现）
- [x] `orcsy/runtime/scheduler.py`：alerts 扫描线程启停；`web.py`：`_apply_config` 注入、`full_state` 曝光、`/api/alerts/test`
- [x] `orcsy/web/settings_service.py`：`alerts` 分块保存与三态密钥
- [x] `orcsy/__main__.py` + `config.example.yaml`：模板同步
- [x] `dashboard/src/api.ts`、`SettingsView.vue`、`locales/en.ts`、`locales/zhTW.ts`
- [x] `tests/test_alerts.py`、`tests/config_samples/config-alerts.yaml`、`tests/test_settings_contract.py` 增补
- [x] `docs/用户指南.md` 告警章节
