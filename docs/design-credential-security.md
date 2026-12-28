# 凭据安全与执行隔离组合设计

> 状态：**阶段 1/2 已落地（P0），阶段 3 AppContainer MVP 已实现（P1），阶段 4 待评估**｜2026-12-13
> 关联：[roadmap.md](roadmap.md) §8、[design-lsp.md](design-lsp.md)、[architecture.md](architecture.md)
> 结论：凭据加密与 Runner 隔离解决的是两类不同问题，不能互相替代；Orcsy 采用
> **OS 凭据库 + 单个共享 Runner + Windows 可选本地沙箱 + LSP 运行时管理** 的组合。

## 1. 背景

Codex、Claude Code、MiMo Code 等本机开发工具的常见做法是把凭据放进 OS
Keychain / Windows Credential Manager / DPAPI，或者只写一个 0600 的 `auth.json`。
它们的安全目标是“凭据不落到 Git、日志、备份和普通文件”，而不是“防止 Agent
执行任意代码后主动读取凭据”。

Orcsy 的运行方式不同：

- 后台调度、无人值守、多任务；
- Agent 会读取网页、接口、外部内容，存在提示词注入面；
- `run_command` 可执行构建、测试与脚本；
- Dashboard 可远程访问；
- LLM API Key 长期有效，泄露后可被持续调用与计费。

因此不能直接照搬“只做 Keychain”的模型。需要把**静态凭据保护**与**执行隔离**
分开设计。

## 2. 威胁模型

### 2.1 要防的

| 威胁 | 目标层 |
| --- | --- |
| `config.yaml` 被误提交、备份、同步、打包 | OS 凭据库 |
| 日志、RunLog、支持包、看板回显带出 Key | SecretStore + 脱敏 |
| 其他本地用户或离线磁盘拷贝读取 Key | OS 凭据库 + 文件权限 |
| 提示词注入诱导 Agent 读取 `/data/config.yaml` | Runner（无 `/data`） |
| 提示词注入诱导 Agent 执行 `curl`/`cat` 外传 Key | Runner + 出网控制 |
| Agent 执行项目脚本时读取 App 凭据 | Runner / OS 级低权限执行 |

### 2.2 不承诺防的

- 拥有 App 进程内存读取权限的同一 OS 用户恶意程序；
- 已取得用户登录会话的攻击者（可调用同一用户可用的 OS 凭据库）；
- 硬件/内核级攻击；
- 用户主动把 Key 写入任务正文、代码或环境变量。

> OS 凭据库是**静态保护**，不是沙箱。Runner 才是执行边界。

## 3. 总体架构

```text
┌─────────────────────────────────────────────────────────────┐
│ App 进程                                                    │
│  UI / 调度器 / LLM Client（仅内存持有 Key）                  │
│  SecretStore 适配层：DPAPI / Keychain / Secret Service       │
│  config.yaml：只保存 api_key_ref，不保存明文 Key             │
└───────────────┬─────────────────────────────────────────────┘
                │ Unix socket（命令 + LSP 查询）
                ▼
┌─────────────────────────────────────────────────────────────┐
│ orcsy-runner（单个共享容器，不是每任务一个）                  │
│  run_command：argv、shell=False、cwd 限制、超时/取消         │
│  LSP：multilspy + language server                            │
│  只挂载 /projects；/data 为 tmpfs，看不到 config.yaml        │
└─────────────────────────────────────────────────────────────┘

Windows 原生（无 Docker）：
  App + 可选本地执行沙箱（低权限用户 / AppContainer / Job Object）
  沙箱进程不能读取 App 数据目录与用户凭据库
```

## 4. SecretStore 设计

### 4.1 配置形态

新配置：

```yaml
llm:
  api_key_ref: "secret://orcsy/llm/default"
```

兼容旧配置：

```yaml
llm:
  api_key: "sk-..."   # 首次启动迁移后清除
```

迁移规则：

1. 启动时发现明文 `api_key`；
2. 写入 OS 凭据库；
3. 把 `api_key` 替换为 `api_key_ref`，删除明文字段；
4. 迁移失败不破坏原配置，明确告警；
5. 备份/导出只包含 `api_key_ref`。

### 4.2 接口与已落地行为

```python
class SecretStore:
    def get(self, ref: str) -> str | None: ...
    def set(self, ref: str, value: str) -> None: ...
    def delete(self, ref: str) -> None: ...
    def status(self) -> dict: ...
```

后端：

| 平台/模式 | 后端 |
| --- | --- |
| Windows 桌面 | DPAPI CurrentUser / Credential Manager |
| macOS | Keychain generic password |
| Linux 桌面 | Secret Service / libsecret |
| Linux headless | 0600 文件（显式降级警告）或环境变量 |
| Docker | Docker Secret / 环境变量注入（不写 config） |

已落地行为（2026-12-06）：

- `orcsy/security/secret_store.py`：`keyring` → `ORCSY_SECRET_BACKEND=env` → 0600
  `<data_dir>/secrets.json` 的降级链；keyring 失败会明确告警，不静默写回明文；
- `llm`、`review.llm`、`projects[].llm` / `review_llm`、`agent_profiles.*.llm`、
  项目小组成员 `team.members[].llm` 都会在启动时迁移为 `api_key_ref`，
  `config.yaml` 不再出现这些明文 Key；
- 看板保存新 Key 时直接写 SecretStore，只把 ref 交给配置对象；
- `/api/state` 只回掩码与 `secret_store` 后端状态（keyring / file / env）；
- `secrets.json` 在 Linux/macOS 上权限为 0600，删除最后一个密钥时移除文件；
- env 后端只读，适合 Docker Secret/外部注入；本地文件降级仍无法防御同用户进程。

要求：

- 不把解密密钥和密文放在同一目录；
- 日志中只显示 ref 与掩码；
- 备份、配置导出、支持包不包含明文；
- `api_key` 迁移后旧字段不再回写。

### 4.3 与现有 masking 的关系

`masking.py` 负责“发往模型前脱敏”，SecretStore 负责“凭据不落盘”。
两者互补，不能互相替代。

### 4.4 keyring 条目按数据目录隔离

keyring 按 OS 用户全局存放，条目只由 `(service="orcsy", username)` 寻址。`username`
原先就是 ref 去掉 `secret://` 的键——`orcsy/llm/default`、`orcsy/review/default`、
预设/项目/成员/仓库 token/任务源/告警的 ref——都不含数据目录信息。于是同一 OS 用户下
的任意两个数据目录（正式实例 + README 的 demo、测试副本）读写同一条目：demo 带着
自己的明文 Key 启动，启动迁移把 `orcsy/llm/default` 改写成 demo 的 Key，正式实例的
Key 被静默覆盖。

已落地行为（2026-12-26）：

- 条目名改为 `<ref 键>@<scope>`，`scope` 是数据目录的稳定短哈希（解析符号链接、
  统一大小写后取 sha256 前 12 位）。写入只落作用域条目：另一个数据目录带着明文 Key
  启动时，迁移写的是它自己的作用域；
- 不带 `@scope` 的条目是旧版本写入的全局条目，**只在读取时认领，不再写入**：作用域
  条目不存在时才探测它，探测到的数据目录把它搬进自己的作用域并删除旧条目。升级后
  第一个启动的实例无缝接管；同一台机器上的其他实例读到「不存在」，需重新填写一次
  Key——宁可明确报错，也不让一份可能早已轮换的旧 Key 被以后复制出来的配置反复捡到；
- 显式删除 Key 时作用域条目与旧条目一起删：告警密码、仓库 token 这类引用到使用时才
  解析，否则用户删掉的 Key 会被还没认领的旧条目“复活”；
- 认领时写不进作用域：旧条目原样保留并返回已读到的值，下次读取重试；
- `file` 后端的 `secrets.json` 本来就在各自数据目录里，`env` 后端只读，均不涉及；
- 引用在凭据库里不存在时，报错带恢复方法。全局 `llm.api_key_ref` 解析不了时，
  `load_config(require_api_key=False)` 的入口（看板、`backup-config`、`restore-config`、
  `reset-password`）按“尚未配置 Key”启动且 ref 原样保留，在看板重新填写即可；
  `orcsy run` / `orcsy validate` 仍严格报错。审查 / 项目 / 成员的引用不做这种降级：
  把它们当成空 Key 会悄悄换掉实际执行的模型或关掉审查，宁可起不来并说清楚；

取舍：作用域取自数据目录路径，而不是写进配置的实例 id——复制 `config.yaml` 是最常见
的跨实例动作，id 会跟着被复制，路径不会。代价是数据目录换了路径（移动、恢复到别的
位置）后要重新填写 Key。

已知边界：新旧版本混用时，新版本实例读到旧条目就会接管并删除它，仍在运行的旧版本
实例下次解析该引用会报「不存在」——同一台机器上的实例应一起升级。

测试与一次性实例：数据目录位于系统临时目录下时（测试、e2e、`--dir /tmp/...` 的 demo），
`auto` 不再探测 keyring，直接用随目录一起清理的 0600 文件；显式
`ORCSY_SECRET_BACKEND=keyring` 仍然优先。此前开发机上 auto 会探测到 keyring，保存过 Key
的测试会把假 Key 写进真实凭据库——旧实现下写的正是共用的 `orcsy/llm/default`，测试套件
本身就是「覆盖者」之一；按作用域隔离后它们不再覆盖正式 Key，但会在凭据库里留下无人
清理的孤儿条目，所以要从根上不写。`tests/run_all.py` 另外给测试进程固定
`ORCSY_SECRET_BACKEND=file`。

## 5. Runner 设计

### 5.1 一个共享 Runner

Docker Compose 固定两个服务：

```text
orcsy         App / 看板 / 调度 / LLM
orcsy-runner  命令 + LSP 执行
```

不是每个任务、每个 Agent 一个容器。Runner 的成本是**一个常驻服务**，不是线性增长。

### 5.2 隔离边界

- Runner 只挂 `/projects`；
- 不挂 `/data`；
- `/data` 用 tmpfs 覆盖，确保没有匿名卷或配置残留；
- App 通过 Unix socket 调用；
- Runner 不可用时 fail closed，不回退本地执行；
- 命令使用 argv、`shell=False`、cwd 限制、超时/取消、进程组终止；
- LSP server 在 Runner 内启动，App 只代理查询。

### 5.3 当前状态

- Runner 与 LSP-in-Runner 已实现并部署；
- `run_command`、`definition/references/document_symbols/workspace_symbols` 已验证；
- 看板「高级执行」展示 Runner 健康（15s 缓存，不可用不阻塞轮询）；
- Runner 内 LSP 查询串行化，30 分钟空闲自动关闭，避免 App 重启后的残留进程；
- 仍需补：LSP 运行时安装/版本矩阵、Windows 本地沙箱。

### 5.4 App 侧执行策略（fail closed）

Runner 的边界是「项目代码只在 Runner 内执行」。尚未迁移到 Runner 的路径一旦在 App
进程里启动项目命令，就等于绕过这层隔离（项目脚本可读取 `/data` 的配置与凭据）。
策略（`orcsy/runtime/runner.py`，`app_side_exec_refusal` / `_disable_git_hooks`）：

- **只在配置了 Runner 时生效**（`ORCSY_RUNNER_SOCKET`）；本地模式行为完全不变；
- 已迁入 Runner 的路径经 Runner socket 在 `/projects` 边界内执行，Runner 不可用时
  fail closed（`RunnerUnavailable`），绝不静默回退 App 侧：

  | 路径 | 入口 | Runner 内执行方式 |
  | --- | --- | --- |
  | 项目 CI 门禁 | `ci_gate.run_ci_gate` | `run_via_runner` 逐步骤执行（输出截断、stop_event 取消转发），保持「受版本控制文件被修改即失败」完整性校验 |
  | 合入前重测 | `premerge.verify_candidate` | 候选 worktree 创建在项目 `.worktree-arranger/` 内（Runner 根目录可见），经 `run_via_runner` 重测 |
  | 评测验收 | `evaluation._run_acceptance` | 经 `run_via_runner` 执行验收命令并脱敏写报告 |

- 下列尚未迁移的路径拒绝执行并回报可操作的原因，绝不静默留在 App 侧：

  | 路径 | 入口 | 拒绝后的表现 |
  | --- | --- | --- |
  | 后台开发服务 `dev_server_start` | `DevServerManager.start` | 工具返回错误 + RunLog `security_event` |
  | 外部 Harness | `TaskExecutor._agent_loop_external` 预检 | 任务 `blocked`，CLI 不启动 |

- **App 自身的 git 操作不执行仓库钩子**：App 与 Runner 挂同一份仓库，Runner 里的
  `npm install` 会写入 `.git/hooks` 或 `core.hooksPath`（husky / pre-commit 框架），
  App 随后的 commit / merge / worktree add 就会在 App 容器里跑起项目脚本。做法是给
  本进程注入 `GIT_CONFIG_*`（等同 `-c`，优先级高于仓库级配置）把 `core.hooksPath`
  指向空目录；
- **显式放行**：部署方确认项目可信时设置 `ORCSY_RUNNER_ALLOW_APP_SIDE_EXEC=1`，
  上述路径恢复旧行为（在 App 内执行、可读 `/data`）；看板「高级执行」卡片展示当前
  策略（`runner_health.app_side_exec`：`allowed` / `denied`）。

后续：剩余路径继续迁入 Runner（后台服务需要新的 Runner 动作与端口回流；
外部 Harness 需要 Runner 内的启动协议），迁移一条就从上表移除一条。CI 门禁/重测/
评测验收已迁入（候选 worktree 落在项目 `.worktree-arranger/` 内，处于 Runner 根目录
边界内）。

## 6. Windows 原生模式

### 6.1 推荐：Docker Desktop / WSL2

Windows 用户优先使用 Docker/WSL2，Runner 为 Linux 容器：

- 凭据隔离最清晰；
- LSP 也走 Runner；
- Windows 本机无需安装 Node/JDK/.NET 等 LSP 运行时。

### 6.2 无 Docker：本地沙箱

如果必须 Windows 原生无容器，不能只靠 SecretStore。需要：

- 低权限本地用户，或
- AppContainer / Job Object + 文件 ACL，或
- 独立执行用户 + 受限令牌；

目标：

- 执行进程不能读 `%LOCALAPPDATA%\Orcsy`；
- 不能调用当前用户的 DPAPI/Keychain；
- 不能访问 `/data` 等价目录；
- 网络/写入可按策略限制。

这属于 **Runner 替代品**，不是凭据加密的一部分。工作量显著高于 SecretStore。

### 6.3 本地信任模式

如果暂时不做本地沙箱，必须提供显式“本地信任模式”：

```text
关闭 Runner = Agent 与本机同一用户
= Agent 可能读取本机凭据
```

默认不关闭 Runner；UI 必须展示风险，不静默降级。

## 7. LSP 运行时管理（可选）

Windows 原生模式可提供按语言下载：

- 优先检测系统已安装的 Node/Go/Rust/JDK/.NET；
- 缺失时由用户显式选择在线下载便携运行时；
- 下载固定版本 + SHA256/签名校验 + License 展示；
- 安装到 `%LOCALAPPDATA%\Orcsy\lsp\<language>\<version>`；
- 支持离线 zip 导入、卸载、回滚；
- 不默认静默下载全部运行时。

Docker 模式不下载 Windows 运行时；LSP 在 Linux Runner 内使用镜像自带/预装的 server。

## 8. 方案对比

| 方案 | 防 Key 落盘 | 防 Agent 读 Key | 成本 | 结论 |
| --- | --- | --- | --- | --- |
| 只加密 config | 部分 | 否 | 低 | 不采用 |
| OS 凭据库 | 是 | 否（同用户） | 中 | 采用为第一层 |
| OS 凭据库 + 共享 Runner | 是 | 是（Docker） | 中 | **默认推荐** |
| OS 凭据库 + Windows 本地沙箱 | 是 | 是（需正确 ACL） | 高 | 无 Docker 时采用 |
| 每任务一个 Runner | 是 | 是 | 高 | 不采用，无必要 |

## 9. 实施阶段

### 阶段 1：SecretStore（P0，已完成 ✅）

- `SecretStore` 抽象与 ref 解析
- Windows DPAPI、macOS Keychain、Linux Secret Service
- `api_key` 迁移、看板保存、备份/日志审计
- 旧配置兼容与失败回滚

验收：

1. `config.yaml` 不再出现明文 Key；
2. 迁移后 LLM/审查/评测仍可调用；
3. 备份/导出/RunLog 中无明文；
4. 凭据库不可用时明确报错，不静默回退明文。

### 阶段 2：Runner/LSP 硬化（P0，主体完成 ✅）

- Runner 健康状态与 UI 提示
- Runner 不可用时命令/LSP fail closed 回归
- LSP server 版本/安装检查（运行时矩阵仍在 P2）
- 单共享 Runner 的并发/内存/空闲回收验证（已加 30 分钟空闲回收）

### 阶段 3：Windows 无 Docker 沙箱（P1，MVP 已实现 2026-12-13）

- **MVP**：AppContainer profile + SID + `CreateProcessAsUser`，Job Object 终止进程树；
  项目目录 Modify、工具链目录/`grant_paths` Read+Execute；默认无网络；用户凭据库与
  `%LOCALAPPDATA%` 未授权不可读；临时输出在 `%PUBLIC%\OrcsySandbox` 并清理；需要
  管理员权限，失败时 fail closed。见 [`design-exec-sandbox.md`](design-exec-sandbox.md) §6。
- **剩余**：低权限本地用户模式、网络按域名/端口策略、AppContainer profile/ACL 卸载清理。

### 阶段 4：LSP 运行时管理器（P2，4~8 周，可选）

- 系统运行时检测
- 在线下载/校验/安装/卸载
- 离线导入
- 版本矩阵

## 10. 不做什么

- 不做“自研 AES 加密 config，密钥也放同目录”；
- 不把 OS keychain 当成执行沙箱；
- 不默认关闭 Runner；
- 不默认静默下载所有语言运行时；
- 不为每个任务启动独立 Runner；
- 不把 API Key 传给 Runner 或 LSP server。

## 11. 已决策 / 仍待决策

已决策：

1. headless 降级采用 0600 `secrets.json`，并支持 `ORCSY_SECRET_BACKEND=env`
   只读注入；启动时明确提示 file 后端的安全边界。
2. 迁移失败不破坏原配置：保留明文并告警，避免用户被锁在启动失败；
   `api_key_ref` 解析失败则拒绝启动/调用（fail closed）。

仍待决策：

1. Windows 无 Docker 是否是正式支持场景；若是，是否接受本地沙箱 4~8 周投入？
2. LSP 运行时下载源与签名策略（官方 Release / 镜像 / 企业内源）。
3. 是否引入短期 token/远程凭据代理，进一步降低长期 Key 风险。
