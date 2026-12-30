# Orcsy

[English](README.md) | 简体中文

![Orcsy 演示：Agent 执行任务，你审查 diff 并确认提交](promo/orcsy-demo.gif)

**把 backlog 交给 AI 开发小组，最终提交仍由你确认。**

Orcsy 是一个自托管的多 Agent 任务编排系统：把 Markdown 任务，或 GitHub / Gitee / GitLab / Gitea 的 open Issue，变成独立 git worktree 里的真实代码；再经过独立审查、真实测试与确定性质量门，最终提交由人工确认。

![version](https://img.shields.io/badge/version-0.46.3-blue) ![python](https://img.shields.io/badge/python-3.11%2B-green) ![platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20Docker-lightgrey) ![license](https://img.shields.io/badge/license-Apache--2.0-orange)

[在线演示](https://orcsy-demo.oscode.top)（密码：`demo`） · [下载](https://github.com/easy-open-meta/Orcsy/releases/latest) · [用户指南](docs/用户指南.md) · [Docker Compose](docker-compose.yml) · [架构说明](docs/architecture.md)

> **公开演示站：** <https://orcsy-demo.oscode.top> —— 登录密码 `demo`。受限公开展示，背后是 Mock LLM（不含真实 API Key）；游客可新增任务并体验完整 Mock 执行流程。

## 为什么是 Orcsy？

- **默认人工把关。** 独立审查模型、确定性质量门与风险审批在合并前拦截坏改动；最终提交/push 必须经你确认。成本硬闸、熔断与只追加写审计让无人值守可追责。
- **是一个小组，不是一次对话。** 内置 PM、系统架构师、后端、前端与 QA 角色：需求拆成 DAG，各成员在任务隔离 worktree 里实现，QA 拉起真实浏览器做 E2E 并自动回归缺陷。
- **在你现有的环境里运行。** Windows 安装包、Linux 包/systemd 或 Docker Compose（App + Runner 双容器）；任意 OpenAI 兼容或 Anthropic 模型；任务来自 Markdown 或远程 Issue；看板桌面与手机都能用。

## 工作方式

1. **写任务或导入任务。** 在受管项目的 `tasks/` 目录一任务一个 Markdown 文件，或绑定仓库直接拉取 open Issue。
2. **Agent 执行。** 调度器按 `P0 → P4` 认领任务，在隔离 worktree 中运行受限于项目目录的工具，并依次经过 CI / 质量门 / 独立审查。
3. **你确认提交。** 查看按仓库分组的 diff 与 AI 生成的提交说明，确认后才会提交（可选同时 push）。

## 和其他方案的区别

| | **Orcsy** | 编码 Agent（Aider / Cline / OpenHands） | Agent 框架（CrewAI / AutoGen / LangGraph） |
|---|---|---|---|
| 形态 | 自托管调度器 + Web 看板 | 编辑器 / 终端会话 | 需要自己搭的库 |
| 任务来源 | Markdown + GitHub / Gitee / GitLab / Gitea Issues | 当前对话 / 编辑器上下文 | 代码里定义 |
| 隔离 | 每任务一个 git worktree | 共享工作区 | 无内置 |
| 合并前审查 | 独立审查模型 + 确定性质量门 | 每次改动由你看 | 自己实现 |
| 最终提交 | **人工确认提交页** | 你自己提交 | 你自己提交 |
| 多角色协作 | 内置 PM / 架构师 / 后端 / 前端 / QA | 单 Agent | 自己编排 |
| 适合 | 无人值守清 backlog | 编辑器里结对编程 | 构建 Agent 产品 |

<sub>对比仅指开箱默认形态；各工具都可扩展。</sub>

## 快速开始

### 5 分钟跑通演示（源码运行）

```bash
uv run python tools/seed_demo.py
# 编辑 demo-run/config.yaml：填写 llm.api_key、base_url、model
uv run orcsy validate --config demo-run/config.yaml
uv run orcsy web --config demo-run/config.yaml
```

脚本会生成 `demo-run/project`——一个带两个待办任务的计算器小仓库——以及已注册该项目的配置。打开看板点「立即扫描」，任务完成后在提交页看 diff、确认提交即可。

### Windows 安装包（桌面推荐）

1. 运行 `orcsy-setup-<版本>-windows-amd64.exe`（ARM64 机器用 `-windows-arm64.exe`），按向导安装；
2. 配置首次启动自动生成在 `%APPDATA%\Orcsy\config.yaml`，无需手动初始化；
3. 打开看板，在「项目与设置」填写 `llm.api_key` / `base_url` / `model` 并新建项目（路径须为绝对路径）；
4. 在看板新建任务、往项目 `tasks/` 放任务文件，或从项目卡片拉取 Issues，点「立即扫描」或等待定时调度。

安装包内置卸载程序，卸载时可选保留或删除 `%APPDATA%\Orcsy`。

### 源码运行

```bash
git clone <repo-url> orcsy && cd orcsy
uv sync

uv run orcsy init --dir run
# 编辑 run/config.yaml：填写 llm.api_key/base_url/model，并把 projects 指向你的仓库
uv run orcsy validate --config run/config.yaml
uv run orcsy web --config run/config.yaml    # 看板 + 调度器
# 或纯 CLI：uv run orcsy run --config run/config.yaml [--once]
```

### Docker（服务器 / Linux / NAS）

```bash
docker compose up -d --build
# 打开 http://localhost:5116，填写 llm.api_key 并在 /projects/<项目名> 下建项目
```

- 数据落在 `./orcsy-data`（容器内 `/data`），受管仓库在 `./projects`（`/projects`）。
- Compose 启动同镜像双容器：**`orcsy`**（看板、调度、模型调用、`/data`）与 **`orcsy-runner`**（执行 `run_command`；只挂 `/projects`，看不到 `/data`）。Runner 不可用时 `run_command` 直接 fail closed。
- CI 门禁步骤、合入前重测与评测验收命令已迁入 Runner（通过 Runner socket 在 `/projects` 边界内执行），Runner 不可用时 **fail closed**，不回退 App 侧执行；尚未迁入 Runner 的路径（`dev_server_start`、外部 Harness）在配置 Runner 后同样 **fail closed**，可信部署可显式设置 `ORCSY_RUNNER_ALLOW_APP_SIDE_EXEC=1` 放行。
- 非回环监听必须设置 `web.auth_password`：首次启动生成 `/data/config.yaml` 后因空密码拒绝启动，设置强密码并重启即可（之后可在设置页修改）。
- 外部 cron 单轮执行：`docker run --rm -v "$PWD/orcsy-data:/data" -v "$PWD/projects:/projects" orcsy:latest run --once`。
- 需要额外工具链（如 Node）时写一个小的 `FROM orcsy:latest` `Dockerfile.custom`；挂载、SSH/HTTPS 推送凭据、升级与排障见[用户指南](docs/用户指南.md)。

### Linux 原生部署（systemd）

```bash
sudo bash deploy/linux/install.sh
# 打开 http://<服务器IP>:5116，填写 llm.api_key 并新建项目
```

- 目录布局：`/opt/orcsy`（程序）、`/var/lib/orcsy`（数据）、`/srv/orcsy-projects`（受管仓库）。
- 首次安装会生成随机登录密码并打印在安装输出中（`ORCSY_AUTH_PASSWORD` 可覆盖）。
- 管理：`systemctl status|restart orcsy`、`journalctl -u orcsy -f`；卸载：`sudo bash deploy/linux/uninstall.sh`。

## 核心能力

- **多模型 Agent 小组** — PM 把需求拆解为 DAG 子任务；空项目先由系统架构师产出 `ARCHITECTURE.md`、可运行骨架与测试；后端/前端在隔离 worktree 实现并注入上游契约；QA 真实浏览器 E2E、提 Bug 并回归，一个需求一个周期闭环。
- **可信合并流水线** — 独立审查模型（必须与编码模型不同）不通过即返工；确定性质量门拦截幻觉依赖、未处理异步与明文密钥；项目 CI 步骤在审查前运行；高风险合并支持单人/会签审批（GitLab / GitHub / 飞书 / 钉钉）；租约、陈旧租约校验、崩溃续跑与任务事务回滚文件并清理子进程。
- **执行隔离** — 每任务独立 git worktree、文件工具限制在项目内、90+ 命令白名单、三种权限模式与看板审批队列、命令级 allow/ask/deny 风险策略、可选环境变量清洗与 bwrap/firejail 前缀，以及读不到 `/data` 凭据的 Docker Runner。
- **任意模型、灵活任务源** — OpenAI 兼容与 Anthropic 协议（DeepSeek / GLM / Kimi / Qwen / Ollama / vLLM…），支持项目级模型覆盖；Markdown 任务文件与单向 Issue 导入（GitHub / Gitee / GitLab / Gitea，以及禅道 / Azure DevOps）。
- **上下文与记忆** — `ARCHITECTURE.md` 架构黑板报、`PROJECT_NOTES.md` 经验沉淀、需求批次剪贴板、摘要式上下文裁剪、只读 `delegate_explore` 子代理、代码图（`code_map`）、外部知识引用与感知 prompt cache 的用量核算。
- **自适应编排** — 假设失效或同类失败重复时动态重规划并暂停下游；外部编码 CLI 通过 Harness 注册表接入（内置 Claude Code / Codex 适配）；盲测评测（`eval.yaml`）与闭环指标衡量质量和成本。
- **浏览器调试与看板** — 内置 CDP 浏览器自动化，可选 `dev_server_*` / `http_request`；看板支持任务 CRUD 与拖拽排序、人工确认提交页与 diff、实时行动轨迹、可折叠思考的运行日志、用量热图、移动端/PWA、托盘/自启/自更新与告警。
- **默认安全** — 模型调用前本地脱敏并在写回时还原；统一出网白名单；外部绑定强制登录；不可信外部内容剥离与注入检测；按数据目录隔离凭据库；只追加写操作审计。

## 核心概念

### 任务文件

一个任务一个 Markdown 文件，放在项目的 `tasks/` 目录，文件名即任务 ID；frontmatter 存元数据，正文写需求与验收标准：

```markdown
---
title: 修复登录页崩溃
priority: P1        # P0 最高，P4 最低
status: open        # open / in_progress / done / blocked / cancelled / awaiting_approval
labels: [bug, login]
assignee:           # 留空 = 任意 Agent 可认领
requires_human_approval: true   # 可选：执行前人工审批
---

## 现象
……

## 验收标准
- [ ] ……
```

- 任务按优先级（`P0 → P4`）认领、隔离执行，结束后回写为 `done` / `blocked` 并附 Agent 结果；`done` 归档到 `tasks/done/`。
- 格式非法任务会在文件顶部标注 HTML 注释，等待人工修复。
- 每个任务有评论区，`@成员` 可请求只读第二意见；每个项目还有群聊（`@单个成员` 指派、`@多个成员` 征询意见、`/进度 @成员` 查询进度）。
- 项目开发指引放在 `AGENT.md`（新建项目时自动探测 Stack / Run / Test 命令并生成）；任务生成/导入与项目小组名册可在看板按项目配置。

### 配置速览

完整带注释配置见 [`config.example.yaml`](config.example.yaml)；Windows 数据目录默认 `%APPDATA%\Orcsy`，可用 `ORCSY_DATA_DIR` 改址。

| 领域 | 关键选项 |
|---|---|
| 核心 | `llm.*`、`scheduler.interval_seconds` / `max_parallel_agents`、`web.host` / `port` / `auth_password`、`logging.*` |
| 项目 | `projects[].path` / `tasks_dir` / `guide_file`，项目级 `llm`、`tools`、`allowed_commands`、`permission_mode`、`team`、`repo`、`ci`、`quality_gate`、`runner` / `harness` |
| 质量门 | `review.*`（独立审查模型、轮数、返工轮数）、项目 `ci`（argv 步骤）与 `quality_gate`（确定性规则） |
| 执行安全 | `permissions.mode`（`ask_on_change` / `autonomous` / `full_access`）、`operation_policy`、`exec_sandbox`、`transactional_sandbox`、`harnesses` |
| 安全 | `masking.*`（本地脱敏）、`egress.*`（出网白名单）、`approval_providers` / `approvers` / `risk_approval`（合并前审批） |
| 运维 | `runlog.*`、`budget.*`（token/成本硬闸）、`resilience.*`（熔断）、`notify.*`、`alerts.*`、`update.*`（自更新通道） |

## 运维与可观测性

- **RunLog** — 每次任务运行在 `runs/`（可配置目录）记录事件流、diff、测试输出、审查结论与 token 用量，可在任务抽屉回放；CI/质量门证据、风险决策、安全事件与事务回滚一并留痕。
- **指标** — `/api/metrics` 聚合 7/14/30/90 天吞吐、取消/返工率、P95 耗时、单位成本、缓存命中率与每日趋势，并提示「吞吐涨但质量降」的无效扩容。
- **告警与通知** — 托盘气泡与提示音；任务完成/受阻、审查失败、审批与预算事件支持邮件/Webhook 告警。
- **运行前校验** — `orcsy validate --config <path>` 检查配置、任务格式与 `AGENT.md` 是否存在。

## 开发与构建

```bash
uv sync --dev
uv run python tests/run_all.py --unit-only --jobs 4   # 并行隔离回归
uv run python tests/run_all.py --e2e-only             # 浏览器/工作流 e2e（按需手动运行）
npx --yes pyright@1.1.390                             # 严格语法门
uvx ruff@0.17.8 check . --output-format json --output-file ruff-report.json || true
uv run python tools/lint_budget.py ruff-report.json   # 对照 lint 基线只拦新增
```

- **看板构建**：`cd dashboard && npm ci && npm run build`，随后 `uv run python tools/gen_page.py` 同步 `orcsy/web/dashboard_html.py`，并用 `uv run python tools/check_page_sync.py` 校验。
- **打包发布**：Windows 上 `build.bat` 执行版本号 → 前端构建 → PyInstaller → Inno Setup 安装包 + 更新 zip；Gitee Release 用 `uv run python build/release.py`。
- **测试**：`tests/README.md` 说明层级、隔离规则、并行调度与报告；`tests/run_all.py` 支持 `--jobs`、`--shard`、`--fail-fast`、JUnit/JSON 报告与逐测试日志。
- **CI**：`.github/workflows/ci.yml` 在 Windows 与 Linux 上运行静态门禁和并行单元回归；双平台均为阻断门禁并上传报告。
- 开发约定与 PR 规范见 [CONTRIBUTING.md](CONTRIBUTING.md)，模块边界见 [docs/architecture.md](docs/architecture.md)。

### 项目结构

```text
orcsy/
  config/        配置 schema、校验、加载/保存与迁移
  runtime/       调度器、提示词、上下文、技能、预算、指标、Runner、LSP、审计
  agent/         ProjectAgent 生命周期、团队调度与审查回写
  executor/      任务执行 mixin（setup、生命周期循环、门禁、审查、风险、记录）
  llm/           LLM 客户端、传输、协议解析与端点
  tools/         项目内受限工具（文件、命令、网络、任务、记忆、浏览器/调试、知识）
  tasks/         任务模型、CRUD、依赖、审批、评论与事务
  security/      认证、审批、风险策略、脱敏、出网、凭据库与沙箱
  web/           HTTP 服务/处理器、AppState mixin、设置服务、内嵌看板页面
  integrations/  Issues、镜像、汇率、通知、Harness 预设
  runlog/ activity/ alerts/ updater/ code_graph/ quality_gate/ storage/ git/ cli/ app/
dashboard/        Vue 3 + Vite 看板（构建产物编译进 dashboard_html.py）
tests/            单元/子系统与 e2e 测试脚本及并行运行器
build/            打包、安装包与发布脚本
deploy/linux/     systemd 服务安装/卸载脚本
docs/             用户指南、架构与设计文档
tools/            页面/i18n/CI 辅助脚本
```

## 安全与边界

- **凭据留在本地**：API Key 存在 OS 凭据库（headless/Docker 回退到 0600 `secrets.json`）并按数据目录隔离，`config.yaml` 只存引用；请勿提交或分享配置文件与凭据文件。
- **外网访问必须鉴权**：看板默认只监听 `127.0.0.1`；非回环绑定缺少 `web.auth_password` 会拒绝启动（PBKDF2 存储），API 返回的敏感字段始终掩码；公网部署请在前方加 HTTPS 反向代理。
- **敏感信息不出本地**：工作区文件与命令输出中的密钥在发给模型前本地脱敏，写回时还原；finish 摘要保持脱敏。
- **工具受控**：文件工具限制在项目根目录；命令白名单且只接受 argv；`web_fetch` 拒绝内网/回环目标；应用自身 HTTP 遵循出网白名单。
- **合并安全**：Agent 改动留在 worktree，冲突转为 `blocked` 而非强推；最终 commit/push 始终人工确认；高风险改动支持单人或多人会签审批。

## 参与贡献与许可

欢迎中文或英文提交 Issue 与 PR，开发与测试约定见 [CONTRIBUTING.md](CONTRIBUTING.md)；安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

以 [Apache-2.0](LICENSE) 许可发布。
