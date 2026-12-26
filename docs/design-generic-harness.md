# 通用 Harness 编码执行器接入方案（评估稿）

> 状态：**M0–M3 已实现；Windows + Linux 双端真实 CLI 验收通过**（2026-12-12）：
> `orcsy/integrations/harness.py` 契约与假 CLI 测试；`TaskExecutor` 已可按项目/成员配置走 external；
> `claims` 指纹含 Harness 摘要；顶层 `harnesses` 注册表、项目设置「编码执行器」与
> 成员级看板选择已接线；M3 用 `orcsy/harness_adapters/` 的协议桥在 Windows 与
> Ubuntu 24.04 完成 Claude Code 与 Codex CLI 的真实工作树任务，并系统验收停止、
> 异常退出、未登录与断网场景（见 §8）｜2026-11-22
> 目标：Orcsy 负责任务调度、隔离、验收和落地；外部 Harness 负责探索、编码和测试。
> 关联：[`plan-v1-trusted-pipeline.md` §4.10](plan-v1-trusted-pipeline.md)、[`design-project-team.md`](design-project-team.md)、[`design-review-agent.md`](design-review-agent.md)。

## 1. 结论与范围

**建议实施，但以可选编码执行器接入，不替换内置 Agent，也不将 Harness 当作 LLM provider。** 第一阶段只支持本机非交互 CLI + Git worktree 内的代码任务；保留默认 `builtin`，按项目单兵或小组成员显式选择 `external`。Orcsy 仍负责扫描和 DAG/角色路由、租约与恢复、任务状态、worktree、系统计算的 diff、提交/审查/落地、RunLog 和停止。Harness 只交付工作目录中的改动与执行结果，不直接改变 Orcsy 任务状态或决定是否合并。

| 模式 | 适用 | 首期策略 |
| --- | --- | --- |
| 单兵 `builtin` | 现有默认全部任务 | 不变 |
| 单兵 `external` | 启用隔离的 Git 代码任务 | 可选；无隔离时前置拒绝 |
| 小组成员 `external` | `produces_code=true` 的开发成员 | 可选；PM、默认只读 QA、审查员等仍走内置执行路径 |
| 无 Git、嵌套 Git/gitlink、串行主工作区 | 无可靠的单 worktree 隔离与 diff 边界 | 首期拒绝外部运行，提示改用 builtin；后期单独设计 |

不做：远程 Harness 服务、多机器调度、替换审查模型、双向共享内置工具协议、在 CLI 内复刻 Orcsy 的 PM/QA/DAG、任意命令上传即运行、自动信任 Harness 自报的提交/测试/费用。该能力与技能库中“扫描外部 AI 工具的技能”不同。

## 2. 现状与接入点

- `scheduler.py` 按周期触发项目扫描；`agent.py` 负责依赖/角色筛选、租约认领、回写与归档。单兵和小组分别构建 `TaskExecutor`（`orcsy/agent/__init__.py:195`、`orcsy/agent/__init__.py:257`）。
- `TaskExecutor.run_task` 已包住停止信号、RunLog、预算、结果映射和审查/落地（`orcsy/executor/__init__.py:283`）；具体编码发生在 `_agent_loop`（`orcsy/executor/__init__.py:495`），内置调用 `LLMClient.run_task_loop`（`orcsy/executor/__init__.py:576`）。**替换编码阶段的策略选择，而非复制整条任务生命周期。**
- 代码任务完成后，Orcsy 自己执行 WIP 提交和审查门（`orcsy/executor/__init__.py:1015`、`orcsy/executor/__init__.py:1084`）。任务指纹目前包含任务、指南、模型、角色，不含 runner 配置（`orcsy/runtime/claims.py:196`）；切换 Harness 必须使租约/续跑身份变化。
- `LLMConfig.provider` 只描述模型 API 协议，不能用 `provider: harness` 表示外部执行。现有预留方案 `runner: external`（`docs/plan-v1-trusted-pipeline.md:380`）方向正确，但其中的 `agent_profiles` 示例不覆盖单兵配置、权限隔离、预算不可观测等问题，本方案补齐这些边界。

## 3. 权责与完整流程

```text
scheduler → ProjectAgent（DAG、角色、指纹/租约、状态 in_progress）
  → TaskExecutor（准备每任务 worktree、停止信号、RunLog）
    → runner=builtin: 现有 LLM 工具循环
    → runner=external: 校验适用范围/命令 → 生成上下文 → 启动 Harness → 收集事件/退出结果
  → Orcsy 核对工作树改动、认领状态和完成证据
  → Orcsy WIP commit → 可选独立 review → 合入或主工作区增量落地
  → ProjectAgent 回写任务状态/归档/释放租约
```

**结果真值**：退出码 0 仅表示 CLI 正常退出，不等于完成任务。`completed` 需结构化成功结论 **且** Orcsy 对有效工作区计算出可提交的代码改动；无改动按现有“代码任务无变化”逻辑 `blocked`，不得信任输出中的 `files_changed`、diff、commit hash 或“已通过测试”。完成后是否真正 `done` 取决于提交、审查和落地结果。退出非 0、输出不完整/无效、启动失败或超时均不能标 `done`；保留运行证据，按故障类型阻断/取消，是否清理 worktree 遵循明确的保留策略（见 §5）。

**审查边界**：现有审查模型未配置时审查会跳过，不得声称 Harness 成果默认“已独立审查”。若开启审查，保留原合并前审查与返工；外部 Harness 的实际模型身份可能不可知，不能单凭 CLI 名称证明审查模型不同。需要独立性硬约束的配置应要求可信模型标识并在运行时比对，未知或相同即阻断审查/合并（不要自动跳过审查继续合入；M1 的 `preflight_harness` 已对未知身份与同名模型 fail closed）；这项守卫需要与现有“审查跳过”行为一同改造和测试。

## 4. 配置与适配协议

建议新增独立 `harnesses` 注册表、项目单兵 `runner`/`harness`，以及 profile/member 层 `runner`/`harness` 覆盖；默认值全为 `builtin`/空。配置形态示意（**目标 schema，不是当前版本可运行配置**）：

```yaml
harnesses:
  local-coder:
    executable: /opt/coder/bin/coder
    args: ["run", "--non-interactive", "--output", "jsonl"]
    input: stdin                 # stdin | prompt_file；由 adapter 而非 shell 拼装参数
    output: jsonl               # jsonl | text（text 首期仅可诊断，不自动判成功）
    timeout_seconds: 1800
    model_identity: ""          # 可验证时填写；不是 CLI 昵称
    reports_usage: false        # 硬预算开启时必须为 true，终结事件需带 usage
projects:
  - name: app
    path: /projects/app
    runner: external            # builtin | external；项目单兵生效
    harness: local-coder
    team:
      members:
        - id: backend
          runner: external
          harness: local-coder
```

`profile` 与 `member` 的 runner/harness 解析顺序建议为项目单兵基底 → profile → member；实际小组成员必须解析出一对合法值。`llm` 仍用于内置 PM/QA/审查等，不强制外部 runner 的编码模型等于项目 `llm`；项目基础模型配置及审查模型校验不得因外部模式静默失效。保存和编辑路径必须同时覆盖 `orcsy/config/__init__.py` 的加载/验证/序列化、`orcsy/web/settings_service.py`、`orcsy/web/__init__.py`、看板 `api.ts` 与两处编辑器；旧 YAML 与旧任务无需变更。示例配置及 CLI 内嵌样例须继续保持字节一致。

`HarnessContext`（进程内）：`run_id、task_id、role、project_root、work_root、任务正文/验收标准、上游摘要、AGENT.md 指引、续跑说明、超时、stop_event`。提示词显式说明只改 `work_root` 下代码、不修改任务文件与 Orcsy 元数据、不自行 commit/push；提示词不是权限边界。输入用 stdin 或 Orcsy 管理的临时文件（仅 prompt_file 模式，限制权限、退出时清理、避免文件名和日志泄漏正文）；可选将 `ORCSY_WORK_ROOT` 等非敏感标识作为环境变量。不要将 API Key、任务正文或环境密钥拼进命令行参数、异常字符串、事件日志或仓库内文件。

`HarnessResult`：`status=completed|blocked|error|cancelled`、简短摘要、诊断信息、可选可信用量（无数据记 `unknown`），内部再转换到现有 `AgentResponse`；`files_changed` 由 Orcsy 重算。JSONL 至少识别版本化的 `progress` 和唯一终结 `result` 事件；未知事件只截断留痕，不影响结论；末尾缺失/重复/非法终结事件视为协议错误。单行大小、总输出字节、队列容量和日志保留均应有上限；stdout/stderr 持续消费，不能因管道填满死锁。通用 CLI 无结构化协议时先以人工配置的 adapter 做映射，**不从普通文本中的“成功”推断 completed**；首期用假 CLI 固定 Orcsy 内部契约，再分别把两个真实 CLI 的原生事件映射到该契约，不能假定厂商 JSONL 格式相同。

启动时使用已校验的绝对可执行文件路径、参数数组 `shell=False`、`cwd=work_root`、最小环境变量和显式超时；Web/API 不能直接接受任意可执行命令作为任务参数。若支持不同 CLI 的输入/输出格式，用适配层或预置模板翻译到同一契约，不把某 CLI 私有事件格式写进 `TaskExecutor`。运行启动与关闭同样记录可执行文件版本/配置摘要（不记录密钥）。

## 5. 安全、预算与恢复：必须先解决的门槛

| 场景 | 方案与首期限制 |
| --- | --- |
| 文件/网络/命令权限 | 外部进程不受 Orcsy 内置文件工具沙箱、命令白名单、审批模式及应用 HTTP 出网白名单约束；worktree **不是** OS 沙箱。首期标为“可信本地 CLI / 高权限”，仅经管理员显式启用；如需对不可信 Harness 提供强隔离，另交付容器/OS 级目录与网络约束，不宣称现有审批/出网策略已覆盖子进程。 |
| 凭据 | 仅继承必需环境，允许显式列出的变量引用；不把 `config.yaml` 全量环境注入。注意 CLI 可能读取用户主目录凭据和自行联网，产品文案必须说明。对输出和异常沿用审计/RunLog 脱敏，测试包含 token 回显。 |
| 提交权限 | Orcsy 管理的 worktree 中 Harness 不应自行 commit/push/切分支；启动前/结束后核对 HEAD、分支与工作树，HEAD 漂移或 worktree 越界则阻断落地，不直接使用其自报 diff。OS 权限无法单靠提示词禁止其操作其他目录，强约束依赖沙箱。 |
| 预算 | `BudgetTracker` 目前依据内置 LLM 用量计量，外部 CLI 未必提供可信实时 token/成本。**硬预算启用且无法获得可靠流式用量/终止能力时拒绝启动**，不能填零成本继续执行；能够计量时接入相同硬闸并杀进程树。超时/资源上限与成本预算是不同保证。 |
| 停止与超时 | 复用任务 stop_event；定期轮询并终止整个进程树（参考 `orcsy/tools/cmd/__init__.py:282`），等待受限时间回收管道，落 `cancelled`/`timeout` 事件。服务关闭也必须回收子进程。 |
| 崩溃与续跑 | 运行启动/结束记 RunLog；进程重启后不能假设原 CLI 已退出，先用记录的进程身份检查/回收遗留子进程，再依既有任务恢复；严禁自动二次提交。因 CLI 失败/超时留下的未提交改动默认保留以供人工审查，不直接带入下一次自动执行，需显式重新入队或经可验证恢复步骤。 |
| 租约/指纹 | 把 `runner`、Harness ID、可执行文件与参数的稳定摘要纳入指纹（不含密钥），切换执行器不能复用旧 claim/review 续跑标记；WIP commit 前维持二次校验。 |

## 6. 分期实施与验收

| 阶段 | 改动 | 验收标准 |
| --- | --- | --- |
| M0 契约与安全基线 ✅ 已实现 | 定稿 schema、能力矩阵、JSONL 结果协议、运行前检查；假 CLI fixture | 明确预算/隔离/审查无法保障时拒绝运行；不破坏旧配置。**已实现**：`HarnessSpec` / `HarnessResult` / `validate_harness_spec` / `preflight_harness` / `run_harness`；绝对路径、`shell=False`、最小环境、JSONL 单终结事件、超时/停止杀进程树、单行/总量/事件上限、诊断脱敏；`tests/test_harness.py` 全部通过 |
| M1 后端旁路 ✅ 已实现 | `orcsy/integrations/harness.py` 负责进程与事件；`executor.py` 只选择编码策略；`agent.py` 传生效 runner；`claims.py` 指纹增量 | **已实现**：项目/成员 `runner`+`harness` 解析，只读角色强制 builtin；`TaskExecutor` external 分支做预检→启动→事件收敛→映射 AgentResponse；改动的真值仍由 Orcsy 重新计算；指纹含 `external:<name>:<spec sha256>`，builtin 指纹保持不变。假 CLI 端到端（写文件→提交/落地→完成证据）见 `tests/test_harness_executor.py`；无改动/协议错误/超时/停止/非零退出在 M0 测试覆盖。重启恢复与真实 CLI 未验收 |
| M2 配置与产品入口 ✅ 已实现 | 配置加载/保存、Web 状态/保存、看板选择与预检、双语使用说明 | **已实现**：`harnesses` 顶层注册表 + 项目/成员 runner/harness 的加载、校验、保存与 `/api/state` 回显；项目设置可选择 builtin/external 与已注册 Harness；旧配置默认 builtin 不变；中英文使用说明已补；Harness 注册表可在设置页直接编辑 JSON。**2026-12-10 收口**：项目小组成员可单独覆盖 runner/harness（留空继承项目，显式空串清除），生效摘要回显最终执行器；项目非 Git 仓库、含嵌套仓库（gitlink）、未启用每任务 worktree、未注册 Harness 或成员角色不产出代码时，看板禁用 external 并显示原因；保存时未携带成员执行器键的旧调用方保持原值；注册表支持可视化添加/编辑（名称/绝对路径/argv/输入输出/超时/模型身份/用量上报），JSON 编辑保留为高级模式；支持「检测本机 CLI」一键探测 Claude Code / Codex（npm shim → 原生 exe、版本、默认模型）并填入模块化 adapter 预设（Claude 含 `Bash(python:*)` 放行），确认后保存；检测到多个 CLI 时弹窗多选（默认全选） |
| M3 真实 CLI 验证 ✅ Windows + Linux 通过 | 按 §7 顺序接入 Claude Code、Codex 两个具名 adapter，分别做版本能力探测 | **2026-12-11 Windows 首验**：Claude Code 2.1.341 与 Codex CLI 0.166.0 经 `orcsy/harness_adapters/` 协议桥，在任务 worktree 内完成真实编码（除零修复 + 单测），Orcsy 重算 diff 后安全合入；Claude 24.9s、Codex 115.2s（源码）/176.5s（安装版），均自行执行单测并通过（见 §8）。**2026-12-12 Linux 收尾**：Ubuntu 24.04.5 上 Claude Code 2.1.220 与 Codex 0.166.0 通过完整 `TaskExecutor` 任务（25.4s / 146.7s），并系统验收停止（8s 内 cancelled、无残留进程）、异常退出（0.8~7.3s error）、未登录（2.7s / 14.2s error）与断网（150s 超时兜底、无假完成）；`tests/test_harness_adapters.py` 覆盖事件映射与失败原因回填，`tools/harness/m3_acceptance.py` 可复跑五场景 |

测试建议新增 `tests/test_harness.py`（fixture CLI、进程树、协议、输出上限、预算闸、密钥脱敏）；扩展 `tests/test_team_config.py`、`tests/test_team_web_api.py`、`tests/test_task_dependencies.py`、`tests/test_task_stop.py`、`tests/test_review_config.py`、`tests/test_config_roundtrip.py`。验证 `python tests/run_all.py`、看板构建，并人工走单兵与小组并行 worktree、审查通过/拒绝、手动 requeue、服务重启四条链路。

## 7. 首期 Harness 选型与接入顺序

推荐 **假 CLI 契约测试 → Claude Code → Codex CLI**。前者是内部测试替身，不是面向用户的 Harness；两个真实 adapter 顺序交付，可先上线第一个、待第二个验收后再宣称多 CLI 接入。不要用 `harnesses` 的通用配置替代厂商事件解析、权限映射和版本探测。

| 顺序 | 候选 | 选型依据与实施要求 |
| --- | --- | --- |
| 0 | 假 CLI | 固定 Orcsy 自有的 `progress/result` 契约，回放成功、失败、取消、超时、格式错误、超大输出、假成功/无 diff，避免真实账户与费用依赖。 |
| 1 | **Claude Code** | 官方[程序化调用文档](https://code.claude.com/docs/en/headless)提供非交互 `claude -p`、`--output-format json/stream-json`、权限与费用参数；优先验证 stdin、事件映射、无人值守权限和结束结果。`--max-budget-usd` 属 CLI 自身能力，仍须验证是否达到 Orcsy 所需的硬预算/实时停止语义。 |
| 2 | **Codex CLI** | 已安装版本的 `codex exec --help` 提供 stdin 提示词、`--json` JSONL、`-C` 工作目录、`--sandbox` 与最终输出选项；用第二种原生事件格式验证 adapter 抽象。实现时以[官方 CLI 参考](https://developers.openai.com/codex/cli/reference/)与目标版本 `--help` 双重核对，不能照搬 Claude Code 的事件/审批/费用处理。 |
| 后续 | **Gemini CLI** | 官方[Headless 文档](https://geminicli.com/docs/cli/headless/)描述 JSON 与流式 JSON 输出；列第二批，首期不承诺完成适配。 |
| 后续 | **OpenCode** | [CLI 文档](https://opencode.ai/docs/cli/)描述非交互 `opencode run`；本次未从该页核实足够稳定的结构化结果协议，也未在当前开发环境安装，先做能力验证，再决定是否接入。 |

以上是**候选优先级，不是兼容性声明**。本次仅检查了当前开发机的 CLI 存在与 `--help`（Claude Code 2.1.314、Codex CLI 0.166.0、Gemini CLI 0.66.0；OpenCode 未安装），没有执行真实编码会话、登录验证或 Windows/Linux 双端验收。文档能力可能随版本变化，实际交付要固定被测版本范围并验证 JSON 事件、退出码、停止、沙箱和费用字段；尤其不得把各 CLI 的自带沙箱或预算选项表述为 Orcsy 的统一安全保证。

## 8. 产品决策（2026-11-22 已全部确认）

1. **“通用”范围**：**已确认（2026-11-22）= 白名单具名 adapter，不承诺任意第三方 CLI 零配置可用**。先定义本机 CLI 的统一输入/输出契约，后续逐名做 adapter；`harnesses` 通用配置不替代厂商事件解析、权限映射与版本探测。
2. **部署信任等级**：**已确认（2026-11-22）= 首期只允许用户本机可信 CLI（A 档）**。对第三方/远程不可信 Harness 的文件与网络强隔离（OS/container 沙箱、远程 Harness）独立为后续轨道（P3），另行估算，不进入 M0、不影响首期工期与产品表述。
3. **预算与审查强制性**：**已确认（2026-11-22）= 保持 fail closed**。硬预算不可计量时拒绝启动（不填零成本继续跑）；审查要求独立模型但无法确认 Harness 模型身份时阻断合并（不静默跳过）。关闭相关硬保证须显式配置表达，不做隐式降级。
4. **首个验收 CLI**：**已确认（2026-11-22）= 首期先验证 Claude Code**。按 §7 顺序假 CLI → Claude Code → Codex CLI，再以 Codex 验证通用 adapter 抽象；以实际版本能力探测结果确定参数和事件映射，不预先把某厂商参数当作通用标准。

**粗估**：按一名熟悉项目的开发者，M0–M2 约 2–3 周，首个真实 CLI 的跨平台联调及安全测试另需约 1–2 周；第二个 CLI 的适配与验收还需额外排期。若加入强 OS 沙箱、精准外部成本计量或远程 Harness，则需单独估算。此估计属于方案假设，不代表已完成开发或已有供应商兼容性验证。

## 8. M3 首验记录：Claude Code（Windows，2026-12-11）

- 环境：Windows 10.0.26300 x64；Node v24.16.0；Claude Code CLI 2.1.341（npm 全局安装）。
  认证沿用本机 `~/.claude/settings.json` 的本地中转（`ANTHROPIC_BASE_URL=http://127.0.0.1:8088`），
  Harness 进程只继承最小环境，凭据不进入 Orcsy 配置。
- 协议差异：Claude Code `-p --output-format json` 返回
  `{"type":"result","subtype":"success","is_error":false,"result":"...","usage":{...}}`，
  与 Orcsy 要求的 `status` 字段不一致；验证用
  [`tools/harness/claude_code_adapter.py`](../tools/harness/claude_code_adapter.py) 读 stdin
  提示词、调用 CLI、映射 `completed|blocked|error` 与 `prompt_tokens/completion_tokens`
  后输出恰好一条终结事件。
- Harness spec（可视化注册表可直接填）：executable 为 venv python 绝对路径；
  args 为 `[claude_code_adapter.py, --claude, <claude.exe 绝对路径>, --model, <id>,
  --allowed-tools, "Bash(python:*)"]`；input `stdin`、output `jsonl`、timeout 1200s、
  `model_identity` 填实际模型、`reports_usage: true`。
- 实测任务：demo 项目「divide 除零抛 ValueError + 单测」。Claude Code 在任务 worktree 内
  修改 `calc.py` 与 `test_calc.py`；**首跑**（仅 acceptEdits）30.4s 完成，CLI 无法执行
  Bash，由 Orcsy 侧复跑单测；**二跑**（`--allowed-tools "Bash(python:*)"`）24.9s 完成，
  Claude 自行执行 `python -m unittest -q` 并在摘要中回报 3 项全过。两次均由 Orcsy
  重算 diff、安全扫描通过后合入主工作区（未自动 commit）；台账记录
  `harness_start/result` 与 usage（首跑输入 298,925 / 输出 1,307 tokens；二跑
  163,721 / 783 tokens）。
- 安装版（frozen）：`orcsy-web.exe` 内置 `harness-adapter claude-code|codex` 子命令，
  预设不依赖外部 Python；协议桥的 stdin/stdout 显式按 UTF-8 字节读写，避免 frozen
  控制台代码页把中文摘要解码成乱码。
- **Codex CLI（0.166.0）**：经 `orcsy/harness_adapters/codex.py` 协议桥；`codex exec --json`
  输出 v2 thread/turn/item 事件，adapter 以 `turn.completed` + 最后一条 `agent_message`
  收敛，usage 取 `input_tokens/output_tokens`。Windows 下 `--sandbox workspace-write`
  实测降级为只读，改用 `--approve-for-me`（workspace-write + 自动审批）后可正常写文件
  与执行命令。Codex 还会照抄提示词里的 JSON 终结协议，adapter 的 `clean_agent_text`
  会提取其中的 summary，避免任务摘要变成一行 JSON。
- **Codex 模型通道**：本机 Codex 通过 `~/.codex/config.toml` 指向本机 Responses 网关
  （`http://127.0.0.1:62003/v1`，模型 `local-marvis/deepseek-v4-1-flash-261017`）；
  Codex 0.175 起 `wire_api="chat"` 已移除，必须 Responses。实测源码编排 115.2s、
  安装版 176.5s 完成，Codex 自行执行 `python -m unittest -q` 并回报 3 项通过；
  输入 161,532/275,302，输出 2,632/7,085 tokens。
- **一键预设与多选**：检测接口同时返回 Claude Code 与 Codex；前端单结果直填，多结果
  弹出多选（默认全选），确认后填入可视化表单，保存前可编辑。
- 已知限制：默认 `acceptEdits` 不放行 Bash；需要 CLI 自行跑测试/命令时，用 adapter 的
  `--allowed-tools`（可重复，本次用 `Bash(python:*)`）或显式
  `--permission-mode bypassPermissions`（高风险，仅限可信本机 CLI）。协议桥是 M3
  验证件，不是最终产品 adapter。

### M3 收尾验收：Linux + 停止/异常/凭据/网络（2026-12-12）

- **环境**：Ubuntu 24.04.5 LTS x86_64（远程服务器，内核级 Linux 真机，非 WSL/容器）；
  Python 3.12.3；Claude Code 2.1.220（`/usr/lib/node_modules/.../bin/claude.exe`，
  Linux ELF 单文件）；Codex CLI 0.166.0（npm 局部安装的
  `x86_64-unknown-linux-musl` 原生二进制）。两个 CLI 的模型流量经临时 SSH 反向隧道
  指向开发机本机网关（Claude 用 Anthropic 协议，Codex 用 Responses 协议），凭据只存在
  该次验收的临时配置目录，未写入 Orcsy `config.yaml`，验收后删除。
- **成功任务（完整 TaskExecutor 链路）**：临时 Git 项目（`divide` 除零修复 + 单测），
  项目 `runner=external`；真实 CLI 在任务 worktree 内改代码并自行跑
  `python -m unittest`，Orcsy 重算 diff、安全扫描通过后合入工作区：
  - Claude Code：`done`，86.0s / 146.7s（两次），`test_exit=0`；
  - Codex：`done`，25.4s / 27.2s（两次），`test_exit=0`。
- **停止**：长任务运行 8s 后触发 `stop_event`；两者均 `cancelled`，扫描 `/proc`
  argv[0] 无 CLI 残留进程；`run_harness` 的进程组/进程树终止在 Linux 生效。
- **异常退出**：
  - Claude Code 指定不存在模型 → 7.3s `error`，摘要为 CLI 原始提示（建议换模型）；
  - Codex 对未知模型会静默回退到配置模型并正常完成（**不是**异常用例），改用非法
    参数 `--definitely-not-a-flag` → 0.8s `error`，摘要取 stderr 首个错误行
    `error: unexpected argument ...`，而不是 usage/help 尾行。
- **凭据缺失**：空配置目录。
  - Claude Code → 2.7s `error`：`Not logged in · Please run /login`；
  - Codex → 14.2s `error`：走默认 OpenAI 端点返回
    `403 Country, region, or territory not supported`（服务器所在网络出口所致）。
- **断网**：配置改成不可达端点 `127.0.0.1:1`。两者都不会假完成；CLI 自身重试时间
  较长，最终由 Harness `timeout_seconds` 在 150s 终止进程树并返回 `timeout`
  （Claude 的 `API_TIMEOUT_MS` 为 3,000,000ms，属于厂商行为）。产品侧应把
  `timeout_seconds` 配成可接受上限，不能依赖 CLI 快速失败。
- **回归覆盖**：`tests/test_harness_adapters.py` 新增事件映射、stderr 错误行提取与
  fake CLI 端到端（`--claude-home` / `--codex-home`）；`tests/test_harness.py` 新增
  敏感环境变量不继承与停止后孙进程回收；`tools/harness/m3_acceptance.py` 支持
  `--cli claude|codex`、`--only` 单场景复跑，输出 JSON 报告。
- **产品化改动**：Claude adapter 新增 `--claude-home`（与 Codex `--codex-home` 对称，
  隔离凭据目录）；两个 adapter 在 CLI 无结构化结果时把 stderr 关键错误行回填到
  `summary`，让看板/任务备注能直接看到「未登录/网络不可达/参数错误」原因。
- **未纳入**：Gemini/OpenCode adapter、远程 Harness、OS 级强隔离仍为后续轨道；
  本记录不表示这些能力已交付。
