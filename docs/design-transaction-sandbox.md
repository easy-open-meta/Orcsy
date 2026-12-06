# 任务级事务沙盒（SEC-01 MVP）设计

> 状态：**首版已实现（默认关闭；仅 worktree 文件回滚 + 服务记录）**｜2026-12-05
> 关联：[`roadmap.md`](roadmap.md) §8、[`design-exec-sandbox.md`](design-exec-sandbox.md)

## 1. 定位与边界

SEC-01 解决的是“Agent 失败后留下半成品文件/临时服务”的问题。首版只做
**每任务 Git worktree 内的任务级事务**，不做完整 OS/容器沙盒：

- 适用：启用 `worktree_isolation` 且 `use_worktree` 的代码任务；
- 回滚：worktree 文件恢复到事务开始时的 HEAD，删除未跟踪的代码文件；
- 服务：记录本次任务启动的 `dev_server_*` 服务；任务结束由既有
  `DebugSession.close()` 停止；
- 不覆盖：数据库写入、外部 API、宿主机全局临时文件、任意命令在系统其他
  目录的副作用；Windows 无前缀沙箱时也不宣称系统级隔离。

## 2. 生命周期

```text
worktree 就绪
  → TaskTransaction.start(work_root, run_id)
     记录 base_commit / transaction_id / run_id
  → Agent 执行（记录 debug 服务快照）
  → 任务结束
      ├─ 成功/审查/CI/质量门失败：commit（不回滚，成果保留）
      ├─ cancelled（可配置）：rollback
      ├─ execution_error（llm_error）：rollback
      └─ security_violation（预留）：rollback
  → 回滚：git reset --hard base && git clean -fd -e tasks/ -e AGENT.md
      → 校验 HEAD；失败标记 transaction_rollback_failed 并保留现场
```

审查/CI/质量门失败 **默认不回滚**，否则会破坏现有返工链路；只有配置中
`rollback_on` 明确列出的结局才回滚。

## 3. 配置

```yaml
transactional_sandbox:
  enabled: false
  mode: worktree
  rollback_on: [cancelled, execution_error]
```

- `mode` 首版只支持 `worktree`；
- `rollback_on` 取值：`cancelled` / `execution_error` / `security_violation`；
- 默认关闭，旧配置行为完全不变。

## 4. RunLog 与结果

事件：

- `transaction_start`：transaction_id / base_commit / mode
- `transaction_commit`：transaction_id / duration_ms
- `transaction_rollback`：reason / restored_files / removed_files /
  services_stopped / error / head_after

工件：`transaction.json`（同一份 TransactionResult）；任务结果备注追加
「[事务回滚]」或「[事务回滚失败]」，完成证据含「事务已回滚/已提交」。

## 5. 安全约束

- 只回滚到事务创建时的 `base_commit`，不做任意路径删除；
- 保留 `tasks/` 与 `AGENT.md`，避免误删任务队列/项目指引；
- 回滚后校验 HEAD；不一致或 git 失败 → `rollback_failed`，保留 worktree；
- 不记录文件内容，只记录数量与路径（路径不落 RunLog 事件，仅计数）。

## 6. 已知边界与后续

- 子进程：短命 `run_command` 由既有停止逻辑回收；本模块只记录并依赖
  `DebugSession` 关闭后台服务，未做任意命令的进程树事务；
- 端口：只覆盖 `dev_server_*` 管理的服务端口；
- 宿主/外部副作用不可回滚；
- 后续：容器/命名空间强隔离、任意命令的进程/端口事务、人工一键回滚入口。

## 7. 验收

1. 修改 tracked 文件 + 新增未跟踪文件 → 回滚恢复/删除，HEAD 回到基线；
2. `commit` 不回滚，文件保留；
3. 无提交仓库/non-worktree → 不创建事务并记录跳过原因；
4. 任务取消 → worktree 回滚、主工作区不变；
5. 审查/CI/质量门失败 → 默认保留 worktree；
6. 回滚失败 → `transaction_rollback_failed`、现场保留；
7. RunLog 事件/工件字段完整；
8. 默认关闭时既有任务行为不变。
