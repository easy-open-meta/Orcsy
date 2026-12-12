# 任务级事务沙盒（SEC-01）设计

> 状态：**已实现（默认关闭）**｜首版 2026-12-05（worktree 文件回滚 + 服务记录）；
> 2026-12-12 收尾（进程/端口台账、自动清理、人工回滚入口）
> 关联：[`roadmap.md`](roadmap.md) §8、[`design-exec-sandbox.md`](design-exec-sandbox.md)

## 1. 定位与边界

SEC-01 解决“Agent 失败/成功后留下半成品文件、后台进程或临时服务”的问题：

- 适用：启用 `worktree_isolation` 且 `use_worktree` 的代码任务；
- 文件：回滚 worktree 到事务开始时的 HEAD，删除未跟踪代码文件（保留 `tasks/`、`AGENT.md`）；
- 进程/端口：记录本任务启动的 `run_command` 进程组、`dev_server_*` 服务、浏览器与外部 Harness
  进程；任务收口或人工回滚时终止并校验端口释放（best effort）；
- 不覆盖：数据库写入、外部 API、宿主机其他目录副作用；不提供每任务容器/命名空间；
- 强隔离仍由 **Runner 容器**（`run_command`/LSP）或 **`exec_sandbox.command_prefix`** 提供；
  事务只记录隔离级别并展示，**不是 OS 沙箱**。

## 2. 生命周期

```text
worktree 就绪
  → TaskTransaction.start(work_root, run_id, project/task/branch, isolation)
     记录 base_commit / transaction_id；写初始 transaction.json（status=running）
  → Agent 执行
     run_command → note_process(pid, pgid)
     dev_server_start → note_process + note_ports
     browser / Harness → note_process（Harness 另有既有超时/停止整树终止）
  → 任务结束（run_task 的 _finalize_transaction）
     ├─ 成功/审查/CI/质量门失败：commit
     │   不还原文件；终止任务遗留进程、校验端口释放
     ├─ cancelled（可配置）：rollback
     ├─ execution_error（可配置）：rollback
     └─ security_violation（预留）：rollback
  → rollback：先终止进程/释放端口 → git reset --hard base → clean 未跟踪
     → 校验 HEAD；失败标记 transaction_rollback_failed 并保留 worktree/分支
```

审查/CI/质量门失败默认 **不回滚**，保留成果供返工；只有 `rollback_on` 明确列出的结局才回滚。
事务启用但无法建立基线（非 Git/无提交/非 worktree/只读角色）时，写 `transaction_skipped`
事件与任务进度，记录跳过原因。

## 3. 配置

```yaml
transactional_sandbox:
  enabled: false
  mode: worktree
  rollback_on: [cancelled, execution_error]
```

- `mode` 仍只支持 `worktree`；进程/端口清理随事务启用自动生效，无独立开关；
- `rollback_on`：`cancelled` / `execution_error` / `security_violation`；
- 默认关闭，旧配置行为完全不变。

## 4. 记录结构

`TransactionResult`（`transaction.json` 与 `transaction_*` 事件）：

- 基础：`transaction_id/status/reason/base_commit/head_after/error/duration_ms`
- 文件：`restored_files/removed_files`
- 进程/端口：`processes`（pid/pgid/kind/start_id/cmd0/shared_group）、`ports`、
  `processes_killed`、`ports_released`、`services_stopped`（保留旧字段）
- 定位：`project/task_id/run_id/work_root/branch/isolation/started_at/finished_at/rollbackable`

进程记录上限 100 条、端口 50 个；不保存命令参数或文件内容。旧版 `transaction.json`
缺字段时按默认值读取，人工回滚仍可用 `base_commit` + 计算出的 worktree 路径。

## 5. 进程/端口清理

- POSIX：`run_command`/`dev_server` 启动时 `start_new_session=True`，按进程组 `killpg`；
  记录 `starttime` 防 PID 复用；端口通过 `/proc/net/tcp{,6}` + `/proc/<pid>/fd` 探测；
- Windows：`taskkill /T /F` 终止根进程树；端口解析 `netstat -ano`；无 starttime 校验，
  为 best effort（脱离父子链的后台进程可能无法回收，文档与看板不宣称完全覆盖）；
- 命令未建独立进程组时退化为裸 pid 记录，**绝不**把 App 自身进程组当作目标；
- Runner 模式：`run` 请求携带 `tx`，Runner 内按任务记录进程组，新增
  `tx_cleanup`/`tx_snapshot`；App 收口时合并 Runner 清理结果；
- 回滚后等待端口关闭并计数；端口探测失败时如实记 0，不伪造成果。

## 6. 人工回滚

**API**

- `GET /api/task/transaction?project=&id=&run_id=`：最近一次/指定 run 的事务摘要，
  返回 `status/base_commit/isolation/worktree_exists/rollbackable/reason`。
- `POST /api/task/rollback {project, id, run_id?}`：仅看板登录会话，API Key 拒绝；
  任务执行中拒绝；worktree 不存在/已回滚拒绝。

**行为**

1. 按 `RunStore.list_runs(project, task_id)` 找到带 `transaction.json` 的 run；
2. 优先使用记录里的 `work_root`，校验其位于项目目录内且是 git worktree；
3. `TaskTransaction.from_record(...)` → `rollback("manual")`：清理进程/端口 + 文件回滚；
4. 覆写 `transaction.json` 为最新结果，追加 `transaction_manual_rollback` 事件、
   `task.rollback` 审计与任务进度；
5. 失败时保留 worktree 并返回明确错误，可修正后重试。

**看板**：任务弹窗「运行记录」展开 run 后显示事务状态、基线、隔离级别、进程/端口计数；
满足条件时提供「回滚到此事务基线」按钮，二次确认说明恢复范围与不可撤销性。

## 7. 安全约束

- 只回滚到事务创建时的 `base_commit`，不做任意路径删除；
- 保留 `tasks/` 与 `AGENT.md`，避免误删任务队列/项目指引；
- worktree 路径必须位于项目目录内；拒绝任意路径；
- 回滚后校验 HEAD；不一致或 git 失败 → `rollback_failed`，**保留 worktree/分支**；
- 进程终止前校验 POSIX starttime/pgrp；Windows 为 best effort；
- 不记录文件内容/命令参数，只记录数量、pid/pgid、端口与可执行文件名。

## 8. 已知边界

- 强隔离：Runner 是**共享**容器，不是每任务容器/命名空间；本地 `command_prefix`
  仅覆盖 `run_command`；`dev_server`/Harness 仍在 App 侧执行；
- CI 门禁/合入前重测的短命子进程不进入事务台账（仍受既有超时/整树终止保护）；
- Windows 脱离父子链的后台进程可能无法回收；端口探测 best effort；
- 数据库、外部 API、宿主机其他目录副作用不可回滚；
- 人工回滚只对仍保留 worktree 的任务有效（审查失败、回滚失败、受阻等）；成功/取消后
  worktree 已清理时明确报错。

## 9. 验收

1. 修改 tracked 文件 + 新增未跟踪文件 → 回滚恢复/删除，HEAD 回到基线；
2. `commit` 不回滚，文件保留；遗留进程被终止、端口释放；
3. 无提交/非 git/非 worktree → `transaction_skipped` 事件 + 进度原因；
4. 任务取消 → worktree 回滚、主工作区不变、进程/端口清理计数正确；
5. 审查/CI/质量门失败 → 默认保留 worktree；
6. 回滚失败 → `transaction_rollback_failed`、worktree/分支保留；
7. 人工回滚：文件恢复、未跟踪删除、进程/端口清理、RunLog 事件 + 审计；
8. 执行中/API Key/已回滚/worktree 缺失 → 明确拒绝；
9. 默认关闭时既有任务行为不变；`tests/run_all.py` 全绿。
