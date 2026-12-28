# Orcsy AI Agent 开发执行规范与原子任务清单（v0.45.0 → v1.0.0）

- **目标读者**：执行编码、重构与测试任务的 AI Coding Agent（包括 Orcsy 自身多 Agent 流水线、Claude Code、Codex CLI 等）。
- **代码基线**：`easy-open-meta/Orcsy` `v0.45.0`（2026-12-27）。
- **文档用途**：提供可直接执行的仓库硬约束、验证命令、任务依赖拓扑与 8 个高内聚原子任务包（可直接拆分为 `tasks/P0-*.md` / `tasks/P1-*.md` 投入无人值守开发）。

## 一、Agent 全局执行协议与硬红线

在修改任何代码前，Agent **必须**遵守以下 6 条不可违反的仓库约束：

1. **严格单向分层与兼容导出**：遵循 `docs/architecture.md` 的五层单向依赖，禁止下层反向导入上层（`orcsy/config/` 仅允许依赖基础层 `tool_specs`）。所有包入口的兼容重导出（如 `from orcsy.config import ...`、`from orcsy.web import ...`、`from orcsy.executor import ...`）必须保持 100% 向后兼容。
2. **配置字节往返与零破坏迁移**：新增配置项必须提供安全默认值，不破坏旧版 `config.yaml` 加载，且必须通过 `tests/test_config_roundtrip.py` 与 `tests/test_config_example.py`。
3. **绝对凭据安全（测试隔离）**：任何测试**严禁**读写宿主真实 OS 凭据库或 `%APPDATA%\Orcsy`，必须在临时目录下运行并固定 `ORCSY_SECRET_BACKEND=file`。所有外部命令必须使用 `argv` 列表且 `shell=False`；涉及 Runner 隔离的路径在配置 `ORCSY_RUNNER_SOCKET` 后必须 **fail closed**，绝不允许静默回退到 App 侧本地子进程执行。
4. **前端改动强制同步三件套**：只要修改了 `dashboard/src/` 下任何文件，必须依次完成：三语键补齐（`zh-CN` 原文作 key，同步写入 `dashboard/src/locales/en.ts` 与 `dashboard/src/locales/zhTW.ts`）→ `npm run build` → `node ../tools/i18n_missing.mjs` → `uv run python tools/gen_page.py` → `uv run python tools/check_page_sync.py`，并一并提交重新生成的内嵌页面文件。
5. **测试脚本风格约定**：新增测试沿用仓库“直跑式”规范（`tests/test_<topic>.py`，内含 `if __name__ == "__main__": main()` 与 `assert`），支持独立运行且不依赖外部公网。
6. **禁止范围蔓延**：每个任务只解决自身范围，不得顺手重构无关模块、不得擅自开启本任务之外的 `config.example.yaml` 开关、不得修改版本号或 `CHANGELOG.md` 发布节（除非任务明确要求）。

## 二、标准验证门禁命令集

每个任务在声称完成（`finish` / 提交 PR）前，必须按改动面执行对应门禁并全部返回退出码 `0`：

```bash
# 1. 静态语法门禁（每次必跑）
npx --yes pyright@1.1.390

# 2. Ruff Lint 预算门禁（每次必跑，确保零新增告警）
uvx ruff@0.17.8 check . --output-format json --output-file ruff-report.json || true
uv run python tools/lint_budget.py ruff-report.json

# 3. 后端单测快速回归（改动 orcsy/ 或 tests/ 必跑）
uv run python tests/run_all.py --unit-only --jobs 4

# 4. 前端构建、三语校验与内嵌页面同步（改动 dashboard/ 必跑，需 Node 22.18+）
cd dashboard && npm run build && node ../tools/i18n_missing.mjs && cd ..
uv run python tools/gen_page.py
uv run python tools/check_page_sync.py
```

## 三、原子任务依赖拓扑（DAG）

以下 8 个任务按优先级与依赖关系编排，无依赖冲突的任务可在独立 git worktree 中并发执行：

| Task ID | 优先级 | 建议角色 | `depends_on` | 一句话目标 | 可否并行 |
| --- | --- | --- | --- | --- | --- |
| `T-01` | P0 | `backend` | `[]` | 清零 `lint_baseline.json` 中 192 条 `E402` 并更新基线 | 可独立并行 |
| `T-02` | P0 | `backend` | `[]` | 消除测试固定端口抖动，CI 移除 `--retries 1` 并接入无浏览器 E2E | 可独立并行 |
| `T-03` | P0 | `backend` | `[]` | 将 CI 门禁 / 合入前重测 / 评测验收迁入 Docker Runner | 可独立并行 |
| `T-04` | P0 | `backend` | `[]` | 实现 3 档配置场景预设（`personal_fast` / `intranet_trusted` / `strict_team`） | 可独立并行 |
| `T-05` | P0 | `backend` | `["T-01"]` | 在 `pyrightconfig.json` 中对核心 4 个领域包开启严格类型检查并修错 | 依赖 `T-01` |
| `T-06` | P1 | `frontend` | `["T-04"]` | 按领域拆解 `SettingsView.vue`（5,335 行）并接入场景预设与专家折叠 | 依赖 `T-04` |
| `T-07` | P1 | `frontend` | `["T-06"]` | 按业务拆解 `Dialogs.vue`（4,423 行）并引入 `vitest` 接入 CI | 依赖 `T-06` |
| `T-08` | P1 | `backend` | `["T-03", "T-04"]` | 补齐 S1/S2 自动化迁移恢复演练与 Windows 沙箱非管理员降级诊断 | 依赖 `T-03`, `T-04` |

## 四、原子任务详细规格说明

### T-01：清零存量 `E402` Lint 债并刷新基线

- **优先级 / 角色**：`P0` / `backend`
- **前置依赖**：无
- **必读上下文**：`tools/lint_baseline.json`、`tools/lint_budget.py`、`pyproject.toml`（`[tool.ruff]`）
- **目标文件**：`lint_baseline.json` 中记录含 `E402` 的源文件、`tools/lint_baseline.json`
- **实现规格**：
  1. 定位所有触发 `E402`（module level import not at top of file）的 Python 文件（当前共 192 条）。
  2. 对确需在顶部修改 `sys.path` 或设置环境变量的入口脚本（如 `entry_tray.py`、`entry_web.py` 或特定测试文件），优先重构为函数内导入或标准包导入；确不可移动的极少数场景在 `pyproject.toml` 的 `[tool.ruff.lint.per-file-ignores]` 中显式注明原因，而非留作未解释的基线债。
  3. 运行 `uvx ruff@0.17.8 check . --output-format json --output-file ruff-report.json || true` 后，执行 `uv run python tools/lint_budget.py ruff-report.json --update` 刷新基线。
- **验收标准**：
  - [ ] `tools/lint_baseline.json` 中 `E402` 总数降至 0，总告警数由 246 降至 55 以下。
  - [ ] 不改变任何模块的运行时初始化顺序与公开导出符号。
  - [ ] `npx --yes pyright@1.1.390` 与 `uv run python tests/run_all.py --unit-only --jobs 4` 全绿。

### T-02：消除测试固定端口抖动并加固 CI 门禁

- **优先级 / 角色**：`P0` / `backend`
- **前置依赖**：无
- **必读上下文**：`tests/run_all.py`、`.github/workflows/ci.yml`、`tests/README.md`
- **目标文件**：绑定硬编码端口的 `tests/test_*.py` / `tests/e2e_*.py`、`tests/conftest.py`（或新增 `tests/_net_helpers.py`）、`.github/workflows/ci.yml`
- **实现规格**：
  1. 扫描 `tests/` 中所有绑定固定本地端口号启动 HTTP/Mock 服务器的测试，抽离公共辅助函数 `pick_free_port() -> int`（或让服务端直接绑定 `port=0` 并读取 `server.server_address[1]`）。
  2. 核查并消除 `tests/run_all.py` 对硬编码端口互斥的依赖（保留系统级资源如防火墙/全局状态的 `# orcsy-test: serial` 标记）。
  3. 在 `.github/workflows/ci.yml` 的 `unit-windows` 与 `unit-linux` 作业中移除 `--retries 1`。
  4. 在 `.github/workflows/ci.yml` 新增无浏览器 E2E 回归步骤，运行 `e2e_fake_llm.py`、`e2e_approval.py`、`e2e_review.py`、`e2e_web.py`、`e2e_project_team.py`、`e2e_auth.py`、`e2e_task_stop.py`。
- **验收标准**：
  - [ ] 本地连续运行 3 轮 `uv run python tests/run_all.py --unit-only --jobs 4`（不加 `--retries`）全部 0 失败。
  - [ ] 上述 7 个无浏览器 `e2e_*.py` 独立运行全部通过且不依赖真实浏览器或外部网络。
  - [ ] `.github/workflows/ci.yml` 语法合法，不再包含 `--retries 1`。

### T-03：将 CI 门禁、合入前重测与评测验收迁入 Docker Runner

- **优先级 / 角色**：`P0` / `backend`
- **前置依赖**：无
- **必读上下文**：`orcsy/runtime/runner.py`、`orcsy/security/ci_gate.py`、`orcsy/security/premerge.py`、`orcsy/runtime/evaluation.py`、`tests/test_runner.py`、`tests/test_runner_app_side_exec.py`、`docker-compose.yml`
- **目标文件**：`orcsy/runtime/runner.py`、`orcsy/security/ci_gate.py`、`orcsy/security/premerge.py`、`orcsy/runtime/evaluation.py`、`tests/test_runner_app_side_exec.py`、`README.md`、`README.zh-CN.md`
- **实现规格**：
  1. 审查 `orcsy/runtime/runner.py` 现有 `run` / `cancel` 协议（单行 JSON，带 `argv`、`cwd`、`env`、`timeout`、`job_id`），复用或最小扩展其客户端封装函数（例如 `run_via_runner(...)`），支持输出大小上限截断与 `stop_event` 取消转发。
  2. 修改 `orcsy/security/ci_gate.py`（`_run_step`）、`orcsy/security/premerge.py` 与 `orcsy/runtime/evaluation.py`：
     - 当未配置 `ORCSY_RUNNER_SOCKET` 时，保持现有本地 `subprocess` 执行逻辑零改动。
     - 当配置了 `ORCSY_RUNNER_SOCKET` 时，**不再**触发 `AppSideExecRefused`，而是直接通过 Runner socket 在 `/projects` 边界内执行对应 `argv` 命令；若 Runner 不可用则保持 **fail closed**（抛 `RunnerUnavailable` 并记录清晰错误）。
  3. 保留 `dev_server_start` 与外部 Harness 的 `AppSideExecRefused` fail-closed 行为（并更新相关提示文案与文档，明确已迁入 Runner 的路径列表）。
  4. 在 `tests/test_runner_app_side_exec.py` 中补充端到端 mock Runner 回归用例，证明在未设置 `ORCSY_RUNNER_ALLOW_APP_SIDE_EXEC=1` 时，CI 门禁、合入前重测与评测验收均经 Runner 正常完成且 App 侧不启动项目子进程。
- **验收标准**：
  - [ ] `tests/test_runner.py`、`tests/test_runner_app_side_exec.py`、`tests/test_quality_gates.py`、`tests/test_premerge.py`、`tests/test_evaluation.py` 全绿。
  - [ ] 保持 `ci_gate` 的“受版本控制文件被修改即失败”完整性校验不变。
  - [ ] 同步更新 `docker-compose.yml` 注释与双语 README 中关于 Runner 覆盖范围的说明。

### T-04：实现 3 档配置场景预设（Profiles）

- **优先级 / 角色**：`P0` / `backend`
- **前置依赖**：无
- **必读上下文**：`orcsy/config/schema/`、`orcsy/config/io/save.py`、`orcsy/cli/commands.py`、`orcsy/cli/defaults.py`、`orcsy/web/settings_service/`、`config.example.yaml`
- **目标文件**：新增 `orcsy/config/profiles.py`、修改 `orcsy/config/__init__.py`、`orcsy/cli/commands.py`、`orcsy/web/handler_get.py`、`orcsy/web/handler_post.py`、`orcsy/web/settings_service/service.py`、新增 `tests/test_config_profiles.py`
- **实现规格**：
  1. 在 `orcsy/config/profiles.py` 定义 3 档只读预设常量与展开函数 `apply_profile(cfg: AppConfig, profile_name: str) -> AppConfig`：
     - `personal_fast`：开启 `runlog`、`masking`、`resilience`、`code_graph`；关闭 `task_approval`、`transactional_sandbox`、`alerts`。
     - `intranet_trusted`（推荐默认）：在上述基础上开启 `budget`（设合理默认日/单任务上限）、`operation_policy`、`exec_sandbox`、`quality_gate`（项目模板默认开启）、独立安全审查。
     - `strict_team`：在上述基础上开启 `task_approval`、`transactional_sandbox`、`replan`、`risk_approval`、`alerts`（占位开启待填通道）。
  2. 预设仅为“配置生成/批量覆写模板”，落盘仍输出标准 `config.yaml` 字段，**不新增破坏性的配置版本变更**，也不覆盖用户已填写的 `llm` 凭据引用与 `projects` 列表。
  3. CLI 扩展：`orcsy init --dir <dir> --profile <personal_fast|intranet_trusted|strict_team>`（省略 `--profile` 时保持向后兼容或给出交互/清晰提示）。
  4. Web API 扩展：新增 `GET /api/settings/profiles`（返回 3 档预设元信息与开关差异）及 `POST /api/settings/apply-profile`（应用指定预设并写入审计日志 `audit.jsonl`，保留已有 API Key 与项目列表）。
- **验收标准**：
  - [ ] `tests/test_config_profiles.py` 覆盖 3 档展开、不覆盖已有凭据/项目、非法预设名拒绝、CLI `--profile` 生成的配置通过 `orcsy validate` 与字节往返测试。
  - [ ] 现有 `tests/test_config_roundtrip.py`、`tests/test_settings_contract.py`、`tests/test_audit.py` 全绿。

### T-05：为核心 4 个领域包开启严格 Pyright 类型检查

- **优先级 / 角色**：`P0` / `backend`
- **前置依赖**：`T-01`
- **必读上下文**：`pyrightconfig.json`、`orcsy/config/`、`orcsy/tasks/`、`orcsy/executor/`、`orcsy/security/`
- **目标文件**：`pyrightconfig.json` 及暴露类型缺陷的对应源码文件
- **实现规格**：
  1. 评估在 `pyrightconfig.json`（或新增 `pyrightconfig.strict-core.json` 并在 `ci.yml` 中并行执行）对以下 4 个核心目录开启至少 4 项关键规则：`reportAttributeAccessIssue: "error"`、`reportReturnType: "error"`、`reportOptionalMemberAccess: "error"`、`reportArgumentType: "error"`：
     - `orcsy/config`
     - `orcsy/tasks`
     - `orcsy/executor`
     - `orcsy/security`
  2. 逐项修复暴露的真实类型隐患（如可能为 `None` 的属性访问、返回值签名不一致、错误的字典/dataclass 字段引用），**禁止**通过大面积 `# type: ignore` 敷衍绕过（仅允许在 ctypes/WinAPI 边界加带具体错误码的局部忽略并附简短注释）。
  3. 将该检查步骤加入 `.github/workflows/ci.yml` 的 `static` 作业。
- **验收标准**：
  - [ ] 核心 4 个领域包在开启上述 4 项严格规则后 0 error。
  - [ ] 全量单元测试 `uv run python tests/run_all.py --unit-only --jobs 4` 与原有 `pyright` 全部通过。

### T-06：按领域拆解 `SettingsView.vue` 并接入预设选择与专家折叠

- **优先级 / 角色**：`P1` / `frontend`
- **前置依赖**：`T-04`
- **必读上下文**：`dashboard/src/views/SettingsView.vue`、`dashboard/src/api.ts`、`dashboard/src/lang.ts`、`dashboard/src/locales/en.ts`、`dashboard/src/locales/zhTW.ts`
- **目标文件**：`dashboard/src/views/SettingsView.vue`、新增 `dashboard/src/components/settings/*.vue`、`dashboard/src/api.ts`、`dashboard/src/locales/*.ts`、`orcsy/web/dashboard_html.py`
- **实现规格**：
  1. 将 5,335 行的 `SettingsView.vue` 按配置领域拆分为高内聚子组件（单文件建议 ≤ 600 行），例如：`SettingsProfileBanner.vue`（场景预设一键切换）、`SettingsLlmSection.vue`、`SettingsSecuritySection.vue`、`SettingsExecutionSection.vue`、`SettingsReviewSection.vue`、`SettingsOpsSection.vue`、`SettingsUpdateSection.vue`。
  2. 在顶部接入 `GET /api/settings/profiles` 与 `POST /api/settings/apply-profile`，支持一键切换 3 档预设并在应用前展示“将开启/关闭的配置项摘要”确认弹窗。
  3. 将低频专家参数收纳进可折叠的「高级 / 专家设置」区块，默认折叠，保持所有原有字段的双向绑定、三态 `api_key` 保存与热重载语义完全不变。
  4. 所有新增文案必须走 `t()` / `it()` / `tFmt()` 并同步补齐 `en.ts` 与 `zhTW.ts`。
- **验收标准**：
  - [ ] `SettingsView.vue` 及每个拆出的子组件均 ≤ 800 行。
  - [ ] `cd dashboard && npm run build && node ../tools/i18n_missing.mjs` 退出码为 0。
  - [ ] `uv run python tools/gen_page.py && uv run python tools/check_page_sync.py` 通过。
  - [ ] `tests/e2e_web.py` 与 `tests/test_settings_contract.py` 全绿。

### T-07：按业务拆解 `Dialogs.vue` 并引入 `vitest` 接入 CI

- **优先级 / 角色**：`P1` / `frontend`
- **前置依赖**：`T-06`
- **必读上下文**：`dashboard/src/components/Dialogs.vue`、`dashboard/package.json`、`.github/workflows/ci.yml`
- **目标文件**：`dashboard/src/components/Dialogs.vue`、新增 `dashboard/src/components/dialogs/*.vue`、`dashboard/package.json`、新增 `dashboard/src/__tests__/*.test.ts`、`.github/workflows/ci.yml`、`orcsy/web/dashboard_html.py`
- **实现规格**：
  1. 将 4,423 行的 `Dialogs.vue` 拆分为独立业务弹窗组件（如项目/任务源编辑、批量添加/Markdown 导入、Agent 预设管理、重规划历史/风险审批等），`Dialogs.vue` 仅保留轻量编排壳层，保持父组件 props/events 契约兼容。
  2. 在 `dashboard/package.json` 中引入 `vitest`（`devDependencies`），编写首批核心纯逻辑单测：
     - `modelTiers.ts` 档位推导与厂商映射测试；
     - `utils.ts` 格式化/边界输入测试；
     - 语言包键对称性与占位符 `{p0}` 匹配测试。
  3. 在 `.github/workflows/ci.yml` 的 `static` 作业中加入 `npm test`（运行 `vitest run`）。
- **验收标准**：
  - [ ] `Dialogs.vue` 及拆出的弹窗组件均 ≤ 800 行。
  - [ ] `cd dashboard && npm test && npm run build && node ../tools/i18n_missing.mjs` 全部通过。
  - [ ] `uv run python tools/gen_page.py && uv run python tools/check_page_sync.py` 通过。

### T-08：补齐 S1/S2 自动化演练脚本与 Windows 沙箱降级诊断

- **优先级 / 角色**：`P1` / `backend`
- **前置依赖**：`T-03`、`T-04`
- **必读上下文**：`docs/roadmap.md`（§7 S1/S2）、`tests/config_samples/`、`orcsy/storage/backup.py`、`orcsy/security/windows_sandbox/`、`orcsy/web/state_ops.py`
- **目标文件**：新增 `tests/test_s1_s2_migration_e2e.py`、`orcsy/security/windows_sandbox/__init__.py`、`orcsy/web/state_ops.py`
- **实现规格**：
  1. **S1/S2 自动化演练测试**：在 `tests/test_s1_s2_migration_e2e.py` 中构造隔离临时目录，加载 `tests/config_samples/` 中的多代历史配置样本（0.24 / 0.26 / 0.36 / 0.37），通过真实启动的本地 `OrcsyHTTPServer` 完成“启动迁移 → `GET /api/state` 校验 → `POST /api/settings` 往返保存 → 备份配置 → 模拟损坏 → `restore-config` 恢复 → 重启校验”全链路断言。
  2. **Windows 沙箱非管理员诊断增强**：检查 `orcsy/security/windows_sandbox/__init__.py` 的 `status()` 返回结构，当检测到缺少 `SeAssignPrimaryTokenPrivilege`（非管理员权限）时，返回结构化 `remediation` 字段（明确提示可选择：以管理员权限运行 / 改用 Docker Runner / 启用 `exec_sandbox` 环境变量清洗与命令白名单），并补充对应单测（使用 mock 覆盖非 Windows 环境）。
- **验收标准**：
  - [ ] `tests/test_s1_s2_migration_e2e.py` 与 `tests/test_windows_sandbox.py` 在 Windows 和 Linux 上均全绿。
  - [ ] 不触碰宿主真实凭据库或真实数据目录。

## 五、AI Agent 单任务执行 SOP 与人工升级边界

AI Agent 在认领上述任意任务时，必须遵循以下 5 步闭环：

1. **先读后写（Read-First）**：完整阅读任务指定的“必读上下文”文件及关联测试，禁止靠猜测模块路径或方法签名直接写代码。
2. **先立测试基线**：先运行与该任务直接相关的现有测试文件，确认基线通过，再着手修改。
3. **最小侵入实现**：严格按规格改动目标文件，复用已有工具函数与安全原语（如 `masking`、`egress`、`audit`、`SecretStore`），不造第二套轮子。
4. **全量门禁自检**：依次跑完第二节对应的所有静态与动态门禁命令；如有前端改动必须重新生成并校验内嵌页面。
5. **结构化交付摘要**：完成时必须附带：(a) 修改文件清单与核心变更点；(b) 每条验收标准的实测命令与实际结果；(c) 未覆盖的边界或需人类关注的残留风险。

### 何时必须停止并转交人类（Escalation Rules）

遇到以下任一情况时，Agent **严禁**自行拍板或绕过门禁，应立即将任务置为 `blocked` 并附上完整现场证据：

- 需要修改公开 API 的既有破坏性契约（如删除端点、改动既有任务状态枚举值）。
- 需要放宽安全策略默认值（如扩大命令白名单、关闭 fail-closed 行为、跳过脱敏或出网白名单）。
- 发现现有测试存在与新需求冲突的隐含产品政策，且 `docs/` 中无明确裁决依据。
- 涉及真实外部凭据、付费模型 API Key 消耗、Windows 代码签名证书或真实服务器部署权限（如 S4 金丝雀上线与 P1-3 种子用户招募）。
