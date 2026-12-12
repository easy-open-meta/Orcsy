# 命令不可信与最小权限执行层（SEC-03 / SEC-06）设计（v2）

> 状态：**SEC-03 已实现；SEC-06 Windows AppContainer MVP 已实现（2026-12-13）**
> 关联：[`roadmap.md`](roadmap.md) §8（P0/P1 安全执行）、[`design-operation-risk.md`](design-operation-risk.md)、
> [`windows_sandbox.py`](../orcsy/windows_sandbox.py)、[`tools_cmd.py`](../orcsy/tools_cmd.py)

## 1. 定位与边界

现有命令白名单与操作风险策略（SEC-02）解决「能不能执行 / 要不要问人」；
SEC-03 把模型生成的命令当作**不可信输入**，在允许之后再加一层最小权限：

1. **环境净化**：Agent `run_command` 子进程不再继承宿主敏感环境变量
   （KEY / TOKEN / SECRET / PASSWORD / CREDENTIAL / AUTH），除非显式放行；
2. **可选沙箱前缀**：配置 `command_prefix`（如 `bwrap --unshare-net ...`）后，
   每条 Agent 命令都套上前缀执行，由外部工具提供网络/文件系统隔离；
3. **安全事件**：被移除的变量与使用的前缀写入 RunLog（`security_event`）。

明确边界：

- 只作用于 **Agent 生成的 `run_command`**（含审查 Agent 的 run_command）；
  CI / premerge 命令由项目所有者配置，不属于「模型不可信输入」，不套前缀；
- Windows 无内置隔离原语；未配置前缀时仅做环境净化，**不宣称完全沙箱**；
- 静态 argv 无法证明文件系统写范围；真正的 FS/网络隔离依赖 `command_prefix`
  指定的 bwrap/firejail 等（Linux）；
- 不做端口/数据库命名空间隔离（SEC-01 事务性沙盒的范畴）。

## 2. 配置

```yaml
exec_sandbox:
  enabled: false            # 默认关闭，保持旧行为
  scrub_env: true           # 移除敏感环境变量
  env_deny_patterns: ["*KEY*", "*TOKEN*", "*SECRET*", "*PASSWORD*", "*CREDENTIAL*", "*AUTH*"]
  env_allow: []             # 例外保留（如 ORCSY_DEBUG）
  command_prefix: []        # 可选 argv 前缀，如 ["bwrap", "--unshare-net", "--dev-bind", "/", "/"]
```

校验：布尔字段、glob 数组上限 100、前缀必须是非空字符串 argv；非法值加载期报错。
系统必需变量（PATH/SYSTEMROOT/TEMP/USERPROFILE 等）即使命中敏感词也不删除；
配置 `env.vars` 在净化之后注入，显式配置优先。

## 3. 执行流程

```
tool_run_command
  → 命令白名单（已有）
  → _resolve_new_install（已有）
  → apply_command_sandbox：enabled 且配置前缀 → prefix + argv
  → _augmented_env：复制系统环境 → 追加 PATH → 按 glob 净化 → 注入 env.vars
  → Popen(shell=False, stdin=DEVNULL)
```

安全事件：`security_event`（`action=env_scrub` 变量名列表 / `action=sandbox_prefix`
前缀），只记元数据，不记变量值。

## 4. 验收

1. 配置关闭时 `run_command` 环境与命令完全不变。
2. 启用净化后子进程读不到 `MY_SECRET` 等敏感变量；PATH 与显式 `env_allow` 保留。
3. 配置前缀后命令实际前缀生效，且发 `sandbox_prefix` 事件。
4. 配置加载/保存往返不丢字段；非法 glob/argv 加载期报错。
5. 审查 Agent 的 run_command 使用同一份沙箱配置。

## 5. 已知边界与后续

- 未配置前缀且未开启 Windows AppContainer（§6）时只做环境净化，不提供网络/FS
  隔离；需要强隔离时在 Linux 配置 bwrap/firejail 前缀，或在 Windows 开启 §6。
- 前缀命令本身不经过白名单（由项目所有者显式配置）；不要在不可信输入里拼接前缀。
- 子进程仍可能通过文件写入间接改变系统；由合入审批、风险策略与 SEC-01 共同覆盖。
- 看板「权限模式与环境 → 高级执行」可开关、维护保留变量与命令前缀；也可继续手改 `config.yaml`，保存设置不会丢字段。

## 6. Windows AppContainer 本地沙箱（SEC-06 MVP）

> 适用：Windows 原生、**未配置 Runner** 的场景。Runner 已配置时 Runner 永远优先，
> 不会因为打开 AppContainer 而改走本地。

### 6.1 执行模型

1. 用 `CreateAppContainerProfile` 创建/复用 profile（默认 `OrcsySandbox`），拿到
   AppContainer SID；
2. 项目目录授予该 SID `Modify`；Orcsy/Python/Node/Git 等工具链目录（以及配置的
   `grant_paths`）只授予 `Read+Execute`；
3. 临时输出目录放在 `%PUBLIC%\OrcsySandbox\<project-hash>`，用 `icacls` 去掉
   `Users/INTERACTIVE` 继承，只保留当前用户、SYSTEM 与 AppContainer SID；
4. `CreateProcessAsUser` + `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` 启动
   AppContainer 进程，绑定 Job Object（KILL_ON_JOB_CLOSE，可配内存/活动进程上限）；
5. 环境变量重建为最小集合：不继承当前用户 `USERPROFILE`/`APPDATA`/凭据变量，
   `TEMP`/`HOME` 指向注入的临时目录；命令结束/超时/停止后删除临时目录。

AppContainer 默认没有 `internetClient` 能力，因此网络不可达；这是安全默认，
需要联网的依赖安装应在 Runner 或人工准备环境中完成。

### 6.2 配置

```yaml
exec_sandbox:
  enabled: true
  windows:
    enabled: true
    profile: OrcsySandbox
    grant_project_acl: true
    grant_paths: []          # 额外授予 RX 的工具链目录（如 C:/Python312）
    job_memory_mb: 0         # 0 = 不限制
    job_process_limit: 0     # 0 = 不限制
```

`exec_sandbox.enabled` 与 `windows.enabled` 同时为 true 才生效。启动进程需要
`SeAssignPrimaryTokenPrivilege` / `SeIncreaseQuotaPrivilege`，通常要求 Orcsy
以管理员运行；无法启用时 `run_command` 返回错误并 **fail closed**，绝不静默
回退为同用户执行。

### 6.3 边界

- 项目目录被授予 Modify，AppContainer 能读写项目与执行项目脚本；`.git` 也在项目内，
  因而可被任务命令读取/修改，符合现有 worktree/人工提交边界，但不是额外保护。
- 工具链若安装在当前用户 AppData（如 uv 的 Python、nvm 的 Node），默认不可读；
  需把对应目录加入 `grant_paths`，或安装到系统级目录。
- ACL 会保留在项目与工具链目录上，便于后续命令复用；禁用沙箱后可用 `icacls`
  手动移除 AppContainer SID。
- 网络默认关闭；未实现按域名/端口策略，也不替代 Runner 的完整容器隔离。
- 与事务沙盒（SEC-01）独立：AppContainer 管执行权限，事务管文件/进程清理。

### 6.4 验收

`tests/test_windows_sandbox.py`：

- 配置校验与加载/保存往返；
- 不可用时 fail closed，不执行本地命令；
- 真实 AppContainer：用户 AppData 文件拒绝访问、项目文件可读、临时目录清理；
- 停止信号/超时终止进程树；
- `run_command` 经 AppContainer 分支执行成功；
- `process_guard.isolation_level` 返回 `appcontainer`。

当前未覆盖：AppContainer 网络白名单、低权限本地用户模式、安装包级 ACL 迁移、
AppContainer profile 卸载清理；这些保留为 SEC-06 后续。
