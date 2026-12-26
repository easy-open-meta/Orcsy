# 操作级风险分级执行（SEC-02）设计（v1）

> 状态：**后端已实现（策略 + 审批门 + 测试）；看板可视化待补**｜2026-12-04
> 关联：[`roadmap.md`](roadmap.md) §8（P0 安全执行）、[`approvals.py`](../orcsy/security/approvals.py)、
> [`design-risk-approval-phase2.md`](design-risk-approval-phase2.md)

## 1. 定位

现有 `permissions.mode` 解决「哪些工具要问人」，`risk_approval` 解决「合入前变更
风险要谁批」；SEC-02 补的是**操作级风险**：把每一次工具调用/命令按六档风险分类，
按策略 allow / ask / deny，并把风险与决策写进 RunLog。deny 优先于任何 allow，
`full_access` 也不能绕过 deny。

与现有能力的关系：

| 能力 | 层次 | 关系 |
| --- | --- | --- |
| `permissions.mode` | 工具级审批（写/删/命令） | 保留；SEC-02 在其之前做风险分类，ask 已处理时不重复询问 |
| `risk_approval` | 合入前变更级风险 | 保留；SEC-02 不替代它 |
| 命令白名单 | 可执行命令集合 | 保留；SEC-02 只决定风险档，不扩大白名单 |
| SEC-03 最小权限 | 执行层限制 | 后续叠加；SEC-02 提供策略语义 |

## 2. 风险档

| 风险档 | 典型操作 | 默认决策 |
| --- | --- | --- |
| `read` | 读文件、搜索、`git status/diff/log`、`ls/cat/grep` | allow |
| `test` | `pytest`、`npm test`、`go test`、`cargo test`、`dotnet test` | allow |
| `local_write` | 写/删/移文件、构建安装、`npm install`、`docker build`、未知命令 | allow |
| `commit` | `git commit` / `tag` / `revert` | ask |
| `merge` | `git merge` / `rebase` / `cherry-pick` / `pull` | ask |
| `deploy` | `git push`、`npm publish`、`docker push`、`kubectl`、`helm`、`terraform`、`scp/ssh` | deny |

内置高危命令（`rm -rf /`、`mkfs*`、`shutdown*` 等）始终 deny，不受配置影响。

## 3. 配置

全局 `operation_policy`（默认关闭，保持旧行为）：

```yaml
operation_policy:
  enabled: false
  rules:
    read: allow
    test: allow
    local_write: allow
    commit: ask
    merge: ask
    deploy: deny
  deny_patterns: ["git push --force*"]
```

- `rules` 未写的档沿用默认；非法档位/决策加载期报错。
- `deny_patterns` 对完整命令字符串做 glob 匹配（不区分大小写），优先级最高。
- 策略独立于 `permissions.mode`：启用后即使 `full_access`，commit/merge 仍 ask、
  deploy 仍 deny；`deny` 不会被「始终允许」覆盖。
- v1 仅全局配置，配置文件即版本化载体；看板可视化与项目级覆盖后续补。

## 4. 执行流程

```
dispatch_tool(name, args)
  → operation_policy.decide_operation()
      deny  → 返回错误（不执行），RunLog operation_risk(deny)
      ask   → 看板审批（复用 approvals.ApprovalManager）
                批准 → 执行；拒绝/超时 → 返回错误
      allow → 继续 permissions.mode 判定（原有写/删/命令审批）
```

- 审批卡片沿用现有顶栏「待审批」，mode 显示 `operation:<risk>`；「始终允许」
  在本任务内按风险档记忆。
- `deny` 不发起审批，直接回错误文本，避免用审批消耗换取已知拒绝。
- 决策与风险档通过 `operation_risk` 事件写入 RunLog（含 tool/risk/decision/reason）。

## 5. 验收

1. 分类用例：deploy/commit/merge/test/read/local_write 的命令与工具均正确。
2. 策略关闭时所有调用 allow，旧工作流不变。
3. 默认策略：`git push` deny、`git commit` ask、`pytest` allow。
4. 配置 `deny_patterns` 可覆盖 allow（deny 优先）；内置高危命令始终拒绝。
5. `full_access` + 策略启用：deploy 仍拒绝，commit/merge 仍走审批。
6. 审批通过后执行；拒绝/超时返回错误且不执行；RunLog 有风险事件。
7. 配置加载/保存往返不丢 `operation_policy`。

## 6. 已知边界

- 命令分类基于首个 token 与子命令，复杂 shell 包装（`powershell -Command "git push"`）
  可能被归为 `local_write`；`deny_patterns` 可对完整字符串兜底。
- agent 通过文件写入间接执行部署（如修改 CI 配置）不在本层拦截；由 SEC-03/合入审批覆盖。
- 看板尚未提供可视化编辑；当前通过 `config.yaml` 配置，保存设置不会丢字段。
- 未实现按项目覆盖；需要时在项目配置增加 `operation_policy` 覆盖并复用同一分类器。
