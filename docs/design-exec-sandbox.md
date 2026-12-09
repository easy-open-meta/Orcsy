# 命令不可信与最小权限执行层（SEC-03）设计（v1）

> 状态：**后端已实现（环境净化 + 可选沙箱前缀 + 安全事件 + 测试）；设置页可配置**｜2026-12-05
> 关联：[`roadmap.md`](roadmap.md) §8（P0 安全执行）、[`design-operation-risk.md`](design-operation-risk.md)、
> [`tools_cmd.py`](../orcsy/tools_cmd.py)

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

- 未配置前缀时只做环境净化，不提供网络/FS 隔离；需要强隔离时在 Linux 配置
  bwrap/firejail 前缀并做真实项目验收。
- 前缀命令本身不经过白名单（由项目所有者显式配置）；不要在不可信输入里拼接前缀。
- 子进程仍可能通过文件写入间接改变系统；由合入审批、风险策略与 SEC-01 共同覆盖。
- 看板「权限模式与环境 → 高级执行」可开关、维护保留变量与命令前缀；也可继续手改 `config.yaml`，保存设置不会丢字段。
