# Orcsy 系统架构与工程化设计规范

> 遵循 `python-project-structure` 技能规范编撰。  
> 明确 Orcsy 的模块分层、公共 API 导出边界、单向依赖流向以及测试回归工程规范。

---

## 1. 系统分层架构（Layered Architecture）

Orcsy 采用自顶向下的单向分层架构，各层职责明确，**严格禁止下层反向导入上层**：

```
┌─────────────────────────────────────────────────────────────┐
│ 1. 交互与接入层 (Presentation & Entry Layer)                 │
│    __main__.py (CLI), web.py (REST/看板), tray.py (系统托盘)  │
└──────────────────────────────┬──────────────────────────────┘
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ 2. 编排与协同层 (Orchestration & Collaboration Layer)         │
│    scheduler.py (定时调度), agent.py (项目管理),             │
│    executor.py (任务循环), review.py (审查门),               │
│    subagent.py (只读子代理并发)                             │
└──────────────────────────────┬──────────────────────────────┘
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ 3. 执行工具与沙箱层 (Tooling & Sandbox Layer)                 │
│    tools.py (工具实现), tools_debug.py (本地调试工具),         │
│    browser/ (CDP 浏览器自动化), git_ops.py (Worktree/Git 操作) │
└──────────────────────────────┬──────────────────────────────┘
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ 4. 领域模型与核心状态层 (Domain Model & Core Logic Layer)     │
│    task_model.py (任务解析/DAG), config.py (全量配置模型),   │
│    llm.py (大模型适配/调用), masking.py (数据脱敏闭环),       │
│    prompts.py (角色/系统提示词), skills.py (专业技能注入)     │
└──────────────────────────────┬──────────────────────────────┘
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ 5. 基础设施与纯规格层 (Foundation & Specifications Layer)     │
│    tool_specs.py (命令与工具元数据/校验),                      │
│    concurrency.py (AIMD 并发流控), auth.py (PBKDF2 密码加盐), │
│    hosts.py (网络安全与 SSRF 防护),                           │
│    logging_setup.py (滚动日志), task_control.py (停止信号)   │
└─────────────────────────────────────────────────────────────┘
```

---

## 2. 核心模块职责映射（One Concept Per File）

| 模块文件 | 归属分层 | 核心单一职责 |
|---|---|---|
| `orcsy/__init__.py` | 包入口 | 定义包版本 `__version__`、`USER_AGENT` 并导出顶级公共 API 类 |
| `orcsy/tools/specs.py` | 基础设施 | 无状态命令白名单、生态分类、工具分组常量与纯校验函数 |
| `orcsy/tools/__init__.py` | 执行工具门面 | 工具外观门面（Facade）：聚合各领域工具、管理 `ToolContext` 与派发 `dispatch_tool` |
| `orcsy/tools/fs.py` | 执行工具层 | 文件沙箱读写、多点编辑、重命名移动、删除与 glob/正则代码搜索 |
| `orcsy/tools/cmd/__init__.py` | 执行工具层 | 终端命令白名单执行、Windows 隐藏控制台、进程树管理与输出编码自愈（兼容导出层 + 命令执行） |
| `orcsy/tools/task/__init__.py` | 执行工具层 | 任务工具包门面：拆单编排（create/finish/bugs/delegation/definitions 子模块）与 DAG 检测 |
| `orcsy/tools/net.py` | 执行工具层 | SSRF 严格防护网页抓取、HTML 文本抽取、技能正文读取与镜像测速 |
| `orcsy/security/egress.py` | 基础设施 | 统一出口白名单：应用自身 HTTP 的主机判定、拒绝审计与更新 CDN 运行时放行 |
| `orcsy/runtime/session_bus.py` | 基础设施 | Phase 1 需求批次共享剪贴板：批次解析、KV 存储、生命周期清理与 TTL |
| `orcsy/tools/memory.py` | 执行工具层 | `update_architecture` / `update_project_notes`：只写项目根 ARCHITECTURE.md 架构黑板报、PROJECT_NOTES.md 经验记忆及 LONG_TERM_MEMORY.md 归档的专用工具 |
| `orcsy/git/worktree.py` | 隔离沙箱层 | Git Worktree 物理目录映射、独立分支检出、陈旧锁恢复与重置清理 |
| `orcsy/tasks/service.py` | Web 服务层 | 看板侧任务文件 CRUD（创建/状态/排序/批量删除/清空/读取），纯函数不感知 HTTP |
| `orcsy/tasks/comments/__init__.py` | 编排层 | 任务评论兼容导出层（re-export store/mentions/runner） |
| `orcsy/tasks/comments/store.py` | 编排层 | 任务评论区存储：每任务 append-only JSONL sidecar、归档迁移、读取/追加/摘要 |
| `orcsy/tasks/comments/mentions.py` | 编排层 | 任务评论 @ 解析：成员候选、待处理提及与每日运行计数 |
| `orcsy/tasks/comments/runner.py` | 编排层 | @Agent 只读意见 `MentionRunner` 与单例注入（并发/每日上限、幂等续跑） |
| `orcsy/tasks/approval.py` | 编排层 | 任务级人类审批门：三态触发判定、`awaiting_approval` 挂起、同意/拒绝/超时、批准凭证（放行一次）与按任务目录共享的闸门锁 |
| `orcsy/git/service.py` | Web 服务层 | 人工把关提交（stage 分支复位）、diff 预览、改动丢弃、Git 初始化与新项目引导 |
| `orcsy/web/settings_service/__init__.py` | Web 服务层 | 全局设置分块保存包（service + runtime/review/misc/profile sections；校验/api_key 三态/模型钳制/互斥复检）与热重载编排 |
| `orcsy/config/__init__.py` | 领域模型 | 配置包兼容导出层（re-export 三个子模块），`from orcsy.config import ...` 保持不变 |
| `orcsy/config/schema/__init__.py` | 领域模型 | 配置 schema 包门面：按 common/projects/core/alerts/controls/approvals/tasks/app 子模块拆分配置数据类与校验 |
| `orcsy/config/resolve.py` | 领域模型 | 配置派生解析：模型/审查/工具/权限/命令/预设与项目小组有效值 |
| `orcsy/config/io/__init__.py` | 领域模型 | 配置读写包门面（migrate/load/yaml_format/save 子模块）；`load_config`/`save_config` 与 schema 世代迁移，输出 byte-identical |
| `orcsy/__main__.py` | 交互与接入层 | CLI 入口：`main()` 参数解析与兼容导出（re-export cli/defaults、cli/config、cli/commands） |
| `orcsy/cli/defaults.py` | 交互与接入层 | CLI 默认配置模板（`CONFIG_NAME` / `CONFIG_EXAMPLE`） |
| `orcsy/cli/config.py` | 交互与接入层 | CLI 配置发现与迁移：数据目录、候选路径、旧版配置迁移 |
| `orcsy/cli/commands.py` | 交互与接入层 | CLI 子命令实现（init/run/validate/web/backup/restore/archive/eval/reset-password/harness-adapter） |
| `orcsy/web/__init__.py` | Web 服务层 | Web 包兼容导出层（re-export web/common、web/state、web/handler），`from orcsy.web import ...` 保持不变 |
| `orcsy/web/common.py` | Web 服务层 | Web 公共常量与纯函数：会话 Cookie/审计动作白名单、掩码、客户端 IP、局域网地址排序、二维码、日志尾读 |
| `orcsy/web/state.py` | Web 服务层 | `AppState` 组合类：按领域拆为 8 个 mixin（auth / core / serializers / ops / tasks / models / projects / app，见 `web/state_*.py`） |
| `orcsy/web/handler.py` | Web 服务层 | `WebHandler` 组合（request/get/post mixin）+ `OrcsyHTTPServer` / `make_server`，静态资源在 `handler_assets.py` |
| `orcsy/executor/__init__.py` | 编排层 | `TaskExecutor` 组合门面（setup/lifecycle/loop + gates/review/risk/records 七个 mixin） |
| `orcsy/executor/types.py` | 编排层 | `TaskResult`、`_bug_gate` 等执行器公共类型与纯函数 |
| `orcsy/executor/gates.py` | 编排层 | 执行器 gates mixin：CI 门禁、质量门、安全审查、事务收口与证据汇总 |
| `orcsy/executor/review.py` | 编排层 | 执行器 review mixin：独立审查、合入/落地/推送、非 git 审查与返工 |
| `orcsy/executor/risk.py` | 编排层 | 执行器 risk mixin：合入前风险评估与人工/会签审批 |
| `orcsy/executor/records.py` | 编排层 | 执行器 records mixin：运行台账、活动轨迹、审查/提交工件与工作区差异 |
| `orcsy/agent/__init__.py` | 编排层 | `ProjectAgent` 兼容导出层（re-export agent/common + 3 个 mixin） |
| `orcsy/agent/common.py` | 编排层 | ProjectAgent 公共辅助：结果节改写、任务新鲜度校验、重启恢复 |
| `orcsy/agent/core.py` | 编排层 | ProjectAgent 核心 mixin：初始化、项目/团队配置读取、成员调度、scan 主循环 |
| `orcsy/agent/review.py` | 编排层 | ProjectAgent 审查 mixin：待审扫描、审查回写、告警与重规划 |
| `orcsy/agent/writeback.py` | 编排层 | ProjectAgent 回写 mixin：执行结果/错误写回、状态与归档 |
| `orcsy/llm/__init__.py` | 领域模型 | LLM 兼容导出层（`generate_commit_message` / `test_connection` 与全部对外名字） |
| `orcsy/llm/client.py` | 领域模型 | `LLMClient` 组合类：activity/messages/loop/context mixin + transport，消息历史、工具循环与上下文裁剪 |
| `orcsy/llm/transport.py` | 领域模型 | LLM 传输层 mixin：协议载荷、HTTP 尝试、重试/超时与延迟解析 |
| `orcsy/llm/endpoints.py` | 领域模型 | 模型规格表、鉴权头、模型列表与 diff 摘要 |
| `orcsy/llm/protocol.py` | 领域模型 | `AgentResponse` 与 finish 协议解析/校验 |
| `orcsy/llm/messages.py` | 领域模型 | 上下文裁剪、token 估算与文本工具协议辅助 |
| `orcsy/llm/runtime.py` | 领域模型 | LLM 错误类型与公共日志器 |
| `orcsy/tasks/model/__init__.py` | 领域模型 | 任务模型包门面（core/mutate/deps/original 子模块）：Markdown 解析、frontmatter 状态机、依赖 DAG 与原始需求追溯 |
| `orcsy/runtime/review.py` | 编排层 | 独立模型合并前只读审查 Agent（三分类问题、结论矛盾守卫、上轮问题核对） |
| `orcsy/security/operation_policy.py` | 编排层 | 操作级风险分级（SEC-02）：六档风险分类、allow/ask/deny 决策、deny 优先与内置高危命令拦截 |
| `orcsy/tools/cmd/__init__.py` | 执行工具层 | 命令执行与最小权限层（SEC-03）兼容导出层 + `tool_run_command` / 验证分类 / Runner 与沙箱分流 |
| `orcsy/tools/cmd/env.py` | 执行工具层 | 命令执行环境与 PATH：工具链目录、PATH 增补与持久化、敏感环境变量净化、命令沙箱与 Windows 沙箱开关 |
| `orcsy/tools/cmd/proc.py` | 执行工具层 | 命令子进程管理：进程树终止、子进程登记、停止感知等待与输出自适应解码 |
| `orcsy/code_graph/__init__.py` | 领域模型 | 代码图谱（CTX-01）兼容导出层 + 图谱构建/缓存/查询；文件/符号/导入索引，带数量/大小上限 |
| `orcsy/code_graph/model.py` | 领域模型 | 代码图谱数据模型与常量：CodeSymbol/CodeFile/CodeGraph、后缀/正则与路径辅助 |
| `orcsy/code_graph/langs.py` | 领域模型 | 多语言符号/导入抽取器（Python AST 与 JS/TS/Go/Rust/C#/Java/C/C++ 等正则解析） |
| `orcsy/tools/codegraph.py` | 执行工具层 | `code_map` 工具：惰性构建/缓存图谱，按符号或路径锁定候选文件 |
| `orcsy/runtime/runner.py` | 执行工具层 | 命令/LSP Runner：Unix socket 协议、argv 执行、cwd 限制、超时/取消、LSP 会话缓存与 `/data` 隔离 |
| `orcsy/runtime/lsp.py` | 执行工具层 | 可选 LSP 语义层：multilspy 封装；Docker 下代理到 Runner，本地模式直接启动 server |
| `orcsy/security/secret_store.py` | 配置/安全层 | LLM/审查密钥的 OS 凭据库适配（Keychain/Credential Manager/Secret Service）、0600 文件降级、`api_key_ref` 解析与启动迁移 |
| `orcsy/security/windows_sandbox/__init__.py` | 配置/安全层 | Windows 沙箱运行时入口与兼容导出：`run_as_appcontainer` / `status` / `cleanup` |
| `orcsy/security/windows_sandbox/winapi.py` | 配置/安全层 | Windows 沙箱低层 WinAPI：ctypes 结构/常量、API 绑定、账户/ACL 台账与作业对象 |
| `orcsy/updater/__init__.py` | 基础设施 | 自更新兼容导出层 + 安装流程：校验/暂存/本地与提权安装、计划重启（`can_apply` 等测试 patch 名保留） |
| `orcsy/updater/release.py` | 基础设施 | 自更新发布解析：版本比较、资产/发布选择、check/download、SHA256 校验 |
| `orcsy/updater/state.py` | 基础设施 | 自更新状态：安装日志、结果面包屑与安装尝试 intent |
| `orcsy/updater/scripts.py` | 基础设施 | 自更新批处理脚本生成：看护/提权复制/重启脚本与干净环境 |
| `orcsy/runtime/replanning.py` | 编排层 | 动态重规划（ORC-01）：计划快照、失败签名、三类触发、下游阻断与次数上限 |
| `orcsy/runtime/metrics.py` | 编排层 | OBS-01 闭环指标：RunLog/用量/任务快照聚合，单位成本、返工率、P95、扩容对比 |
| `orcsy/activity/__init__.py` | 编排层 | Agent 行动轨迹兼容导出层（re-export activity/format、activity/registry） |
| `orcsy/activity/format.py` | 编排层 | 轨迹格式化与指标：模型吞吐/缓存命中、工具动作语义化、目标清理 |
| `orcsy/activity/registry.py` | 编排层 | `ActivityRegistry` / `ActivityHandle` 与全局单例（步骤/recent 窗口/并发） |
| `orcsy/runtime/evaluation.py` | 编排层 | ECO-01/02 盲测评测：清单校验、验收执行、成功率报告、工件包导出与脱敏 |
| `orcsy/tasks/transaction.py` | 编排层 | 任务级事务沙盒（SEC-01 MVP）：worktree 基线、文件回滚、服务快照与 RunLog 收口 |
| `orcsy/security/ci_gate.py` | 编排层 | 合入前 CI 门禁：项目 argv 命令、白名单、超时/输出上限、受版本控制文件完整性检查 |
| `orcsy/quality_gate/__init__.py` | 编排层 | 确定性质量门（VAL-01）兼容导出层 + `run_quality_gate` / `run_security_audit` 检查项编排与可复现 PASS/FAIL |
| `orcsy/quality_gate/checks.py` | 编排层 | 质量门确定性检查：文件扫描、依赖、未处理异步、重复代码块、复杂度、离线密钥、CVE 发现与保留 |
| `orcsy/integrations/harness.py` | 编排层 | 通用 Harness M0/M1：外部 CLI 契约、JSONL 事件收敛、最小环境、超时/停止进程树、输出上限、脱敏与 fail-closed 预检；执行器 external 分支与 claims 指纹已接入 |
| `orcsy/security/risk.py` | 编排层 | 合入前风险分级：路径/内容规则、原因与 digest |
| `orcsy/security/risk_approval.py` | 编排层 | 高风险合入前的看板人工审批（单机单审批人）与审计 |
| `orcsy/providers/` | 编排层 | 外部审批 Provider 出口：`base` 协议与 HMAC 回调校验、`registry` 注册表、各厂商独立模块（gitlab/github/feishu/dingtalk/fake） |
| `orcsy/security/quorum_approval.py` | 编排层 | 持久化 quorum 会签：email 白名单、轮询/回调、超时与恢复 |
| `orcsy/runlog/__init__.py` | 可信层 | 运行台账兼容导出层 + 单例入口（`init_run_store` / `get_run_store` / `apply_runlog_config`） |
| `orcsy/runlog/model.py` | 可信层 | 运行台账常量与纯辅助：事件类型、工件列表、时间/脱敏/原子写与目录搬迁合并 |
| `orcsy/runlog/recorder.py` | 可信层 | `RunRecorder`：事件、进度、对话、工件与命令输出落盘 |
| `orcsy/runlog/store.py` | 可信层 | `RunStore`：run 目录、清理/迁移、读取与工件读写 |
| `orcsy/runtime/claims.py` | 可信层 | 任务指纹、TTL 租约（心跳/文件锁）、断点续跑标记与提交前二次校验 |
| `orcsy/runtime/budget.py` | 可信层 | token/成本预算硬闸、项目当日累计与预算软停判断 |
| `orcsy/runtime/resilience.py` | 可信层 | 连续失败/窗口失败率熔断、项目暂停与人工/自动恢复 |
| `orcsy/runtime/audit.py` | 可信层 | 写操作审计 JSONL、轮转、尾部查询与敏感信息脱敏 |
| `orcsy/runtime/subagent.py` | 编排层 | 并发只读子代理扇出（fan-out）探索引擎 |
| `orcsy/alerts/__init__.py` | 编排层 | 告警兼容导出层 + `AlertDispatcher` 与单例入口（configure/get_dispatcher/notify/scan/status/test_channel） |
| `orcsy/alerts/format.py` | 编排层 | 告警事件模型 `AlertEvent`、邮件/Webhook 格式化与时间/脱敏辅助 |
| `orcsy/alerts/transport.py` | 编排层 | 告警发送通道：SMTP 邮件、Webhook 请求、loopback 校验与凭据解析 |
| `orcsy/security/masking.py` | 核心逻辑 | 发往模型厂商前的内存级敏感数据正则脱敏与写盘还原闭环 |
| `orcsy/runtime/concurrency.py`| 基础设施 | 进程级大模型请求 AIMD（加性增/乘性减）自适应并发配额控制器 |
| `orcsy/security/hosts.py` | 基础设施 | 本地调试网络安全、主机白名单校验与 DNS 重绑定防范 |
| `orcsy/security/auth.py` | 基础设施 | PBKDF2-HMAC-SHA256 密码加盐哈希存储与安全比对 |
| `orcsy/tasks/control.py` | 基础设施 | 跨线程/进程级运行任务的强制停止信号注册表 |
| `orcsy/browser/` | 工具子包 | Chromium / CDP 直连协议驱动与无头浏览器会话管理 |

> **凭据与执行隔离**：API Key 的静态保护（OS SecretStore）与
> `run_command`/LSP 的执行隔离（单个共享 Runner）是两层不同边界，不能互相替代；
> 组合方案与 Windows 无 Docker 取舍见
> [`design-credential-security.md`](design-credential-security.md)。

---

## 3. 依赖流向与防循环依赖治理

### 3.1 历史循环成环问题
在早期版本中，`config.py` 在模块顶部导入 `tools.py` 中的 `validate_commands_map` 与 `DEFAULT_ALLOWED_COMMANDS`；而 `task_model.py` 依赖 `config.py` 的 `TaskStatus`；`tools.py` 的任务拆分与指派操作又必须依赖 `task_model.py`，形成三元环形依赖：
```
tools.py ──(延迟 import)──> task_model.py ──> config.py ──> tools.py (环)
```
导致 `tools.py` 内部不得不在三个工具函数中使用局部延迟 `from .task_model import ...` 规避崩溃。

### 3.2 治理方案：规格下沉（Specification Extraction）
将无状态的静态白名单、工具分组常量及纯输入校验函数抽离到 `orcsy/tools/specs.py`。
- `config.py` 仅依赖基础层的 `tool_specs.py`；
- `tools.py` re-export `tool_specs` 的符号（保持 100% 向后兼容）；
- `tools.py` 可在模块顶部安全导入 `task_model.py`；
- 依赖链彻底变为干净的单向拓扑流向：
```
tools.py ──> task_model.py ──> config.py ──> tool_specs.py
```

---

## 4. 显式公共接口规范（`__all__`）

依据 Pattern 2 与 Pattern 5，所有模块必须显式声明 `__all__` 列表，严格区分对外公开契约与内部私有细节：

### 4.1 根包导出 (`orcsy/__init__.py`)
作为类库或被外部代码调用时，可直接从 `orcsy` 引入核心对象：
```python
from orcsy import (
    __version__,
    USER_AGENT,
    AppConfig,
    ProjectConfig,
    LLMConfig,
    TaskStatus,
    ProjectAgent,
    TaskExecutor,
    TaskResult,
    Task,
    MaskingSession,
)
```

### 4.2 子包导出 (`orcsy/browser/__init__.py`)
浏览器调试引擎直接暴露 CDP 核心对象：
```python
from orcsy.browser import (
    CdpClient,
    BrowserError,
    find_browser,
    launch_browser,
    BrowserInstance,
)
```

---

## 5. 测试体系与批量回归运行器

### 5.1 架构设计
- `tests/test_*.py`：单模块或子系统级别的单元与行为测试（`--unit-only` 层级）。
- `tests/e2e_*.py`：多 Agent 协作、工作流与端到端集成测试（`--e2e-only` 层级；部分需要本机浏览器/桌面）。
- 每个测试文件均自包含 `if __name__ == "__main__": main()`，支持直接独立运行；`run_all.py`
  为每个文件启动独立子进程，隔离模块级单例/全局状态。
- 详细约定（层级、隔离规则、端口/独占资源、新增用例模板）见
  [`tests/README.md`](../tests/README.md)。

### 5.2 统一回归工具 (`tests/run_all.py`)
```bash
# 快速回归：单元/子系统测试，默认并行（min(4, CPU)）+ 资源冲突调度
uv run python tests/run_all.py --unit-only --jobs 4 --junit-xml reports/unit.xml \
  --json-report reports/unit.json --log-dir reports/logs

# 执行全部测试（含较慢的 e2e）
uv run python tests/run_all.py

# 按名称过滤 / 分片 / 失败即停 / 列出发现的测试
uv run python tests/run_all.py masking
uv run python tests/run_all.py --unit-only --shard 1/2
uv run python tests/run_all.py --unit-only --fail-fast
uv run python tests/run_all.py --list
```
运行器能力：
- 子进程隔离 + 并行调度；自动识别测试文件中绑定的本机端口，同端口用例不并发；
  系统级/防火墙用例按 `# orcsy-test: serial` 或 `_SERIAL_TESTS` 独占执行。
- `--shard INDEX/COUNT` 适合 CI 矩阵切分；`--fail-fast` 首次失败即停止派发新用例。
- `--junit-xml` / `--json-report` 产出机器可读报告，`--log-dir` 保存每个测试完整日志；
  CI 在 Windows/Linux 两个平台并行运行并上传报告。
- 自动固定 `ORCSY_SKIP_UPDATE_CHECK=1` 与 `ORCSY_SECRET_BACKEND=file`，避免测试写真实凭据库。

跨平台说明：Windows 专属用例（powershell/GBK 码页/注册表路径等）带 `sys.platform`
守卫，在 Linux/Docker 下自动跳过；单元套件在 Windows 与 Linux 双平台 CI 均作为门禁执行。
