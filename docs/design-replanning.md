# 动态重规划触发器（ORC-01）设计（v1）

> 状态：**已实现（计划快照 + 三类触发 + 下游阻断 + 次数上限 + 历史 API/看板 + 项目级覆盖 + 测试）**｜2026-12-06
> 关联：[`roadmap.md`](roadmap.md) §8（P1 编排）、[`replanning.py`](../orcsy/runtime/replanning.py)、
> [`tools_task.py`](../orcsy/tools/task.py)

## 1. 定位

静态 DAG 在计划假设失效后会沿依赖级联失败。ORC-01 在任务**最终受阻**时检查计划
是否需要重新分解，而不是让错误继续传播：

- PM 拆单时记录计划快照（子任务、依赖、预估耗时）；
- 失败时记录签名，按三类条件触发；
- 触发后创建一条 PM 重规划任务，并暂停受影响的下游任务；
- 每个计划限制重规划次数，避免循环烧预算。

非目标：自动改写任务正文/依赖、自动取消旧任务、跨计划全局重排。v1 只做
「发现 + 暂停 + 交给 PM 重新拆」，保留人工裁决空间。

## 2. 计划快照

`tasks/.plans/<parent_id>.json`：

```json
{
  "parent_id": "P1-xxx",
  "created_at": "...",
  "tasks": [{"id", "title", "assignee", "depends_on", "estimate_minutes"}],
  "failures": [{"task_id", "signature", "at", "duration_seconds", "block_reason", "notes"}],
  "replan_count": 0,
  "history": [{"at", "trigger", "failed", "signature", "downstream", "replan_task"}]
}
```

PM 的 `create_tasks` 落盘后自动写入；同 parent 二次拆分合并任务列表。快照是审计
工件，不参与调度。

## 3. 触发条件

| 条件 | 判定 | 要求 |
| --- | --- | --- |
| 假设失效 | 任务 notes/summary 含 `[PLAN_INVALID]` / `【计划失效】` / `计划假设失效` / `外部依赖失效` | Agent 显式标注 |
| 连续同类型失败 | 计划失败列表最后两条 `signature` 相同且任务不同 | 失败签名取 block_reason / review_fail / review_error / llm_error / blocked |
| 耗时超预估 | `duration_seconds > estimate_minutes × 60 × time_multiplier` | 仅任务带 `estimate_minutes` 时生效 |

**不触发**：任务无 `parent_id`、计划快照不存在、没有 open/in_progress 下游任务。
因此「单个任务失败但下游仍有效/无下游」不会误触发全局重规划。

## 4. 触发动作

1. 创建重规划任务：`P1-重规划-<parent>-<n>`，`parent_id` 指向原计划，
   `created_by=system`；计划里有 PM 成员时 `assignee=pm`，单兵模式留空由当前 Agent 接取。
2. 正文写入触发原因、失败任务与签名、计划快照表、受影响下游任务与操作要求。
3. 下游任务置 `blocked + block_reason=replan_pending`，追加进度「计划重规划中，暂停」，
   阻止错误沿 DAG 传播；不由系统自动重新入队。
4. 计划 `replan_count += 1`，历史追加；达到 `max_replans` 时只记录 `skipped_max_replans`，
   不再创建任务，交人工。
5. RunLog 事件 `replan_trigger`（trigger/failed/signature/downstream/replan_task）。

## 5. 配置

```yaml
replan:
  enabled: false        # 默认关闭，保持旧行为
  max_replans: 2        # 每个计划最多 2 次（1~10）
  time_multiplier: 2.0  # 超过预估耗时 2 倍触发（1.0~10.0）
```

全局配置；设置页「高级执行」可开关并调整次数/倍数，项目级覆盖与历史展示后续补。

## 6. 验收

1. 计划快照在 `create_tasks` 后生成，含依赖与预估耗时。
2. 单次失败且有下游：不触发；连续两个不同子任务同签名失败：触发。
3. `[PLAN_INVALID]` 标记：触发；耗时 200s / 预估 1 分钟：触发。
4. 无下游任务：不触发。
5. 触发后生成重规划任务、下游任务 blocked + `replan_pending`、历史可追溯。
6. `max_replans` 达到后不再创建任务，记录 skipped。
7. 配置校验：次数 1~10、倍数 1.0~10.0。

## 7. 已知边界与后续

- 失败签名是粗粒度分类；同签名的独立失败可能被判定为「假设失效」，由 PM 在
  重规划任务中判断。可在后续引入失败聚类/错误码细化。
- 依赖关系只来自 `depends_on`；未声明依赖的任务不会被自动暂停。
- 重规划任务本身再次失败时，其 `parent_id` 是原计划，会继续计入同一计划上限。
- 看板设置页可开关与调参；计划快照/重规划历史尚未展示，当前通过 `.plans/*.json` 与 RunLog 查看。

## 8. v2 增补（2026-12-06）：历史看板与项目级覆盖

- **API**：`GET /api/replan?project=<name>&limit=100` 读取 `tasks/.plans/*.json`，返回 parent_id、创建时间、任务数、失败数、重规划次数、最近 50 条 history 与计划任务清单；省略 project 时聚合全部项目。
- **看板**：项目卡片新增「重规划历史」入口，弹窗展示每个计划的触发记录（时间/原因/重规划任务）与计划任务列表；无记录显示空态。
- **项目级覆盖**：`ProjectConfig.replan: {enabled, max_replans, time_multiplier}` 部分覆盖全局，调度器/看板 Agent 通过 `resolve_replan()` 解析；未配置字段继承全局。
- **验收**：`tests/test_replanning.py` 覆盖历史列表与项目级 resolve。
