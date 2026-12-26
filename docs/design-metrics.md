# 成本、质量、返工闭环指标（OBS-01）设计（v1）

> 状态：**已实现（obs-2：指标计算 + 时间/人工修订口径 + 审查问题统计 + HTTP/看板）**｜2026-12-06
> 关联：[`roadmap.md`](roadmap.md) §8（P1 可观测性）、[`metrics.py`](../orcsy/runtime/metrics.py)、
> [`runlog.py`](../orcsy/runlog/__init__.py)、[`usage.py`](../orcsy/runtime/usage.py)

## 1. 定位

RunLog 记录「发生了什么」，OBS-01 回答「这批运行值不值得」：

- **单位合格补丁成本**：窗口总成本 / 合格补丁数；
- **返工率 / 取消率**：质量与稳定性信号；
- **P95 执行时长 / 吞吐**：容量与体验；
- **缓存命中率**：上下文成本优化效果（复用 CTX-02 字段）；
- **扩容对比**：吞吐上升但返工/取消恶化时明确提示「非有效扩容」。

非目标：人工修订时间自动采集（需人工填报/审批系统集成）、跨实例聚合、实时流式指标。

## 2. 数据来源与口径

| 指标 | 来源 | 定义 |
| --- | --- | --- |
| done / cancelled / 总运行 | RunLog `meta` | 按 `started_at` 落入窗口 |
| 返工率 | RunLog `review_verdict` | `fail` 运行数 / 有审查结论（pass/fail/error）运行数 |
| 取消率 | RunLog `outcome` | `cancelled` / 总运行数 |
| P95 时长 | RunLog `started_at`/`finished_at` | done 运行时长 95 分位（线性插值） |
| 吞吐 | RunLog | done 运行数 / 窗口天数 |
| 任务快照 | `tasks/*.md` + `tasks/done/*.md` | 当前 done 数、`review_round>0` 的返工任务数 |
| 成本 | UsageStore + `budget.prices` | prompt/1M×单价 + completion/1M×单价；未配单价记 0 |
| 单位成本 | 成本 / done 运行数 | 无 done 时返回 null |
| 缓存命中率 | UsageStore | cached_tokens / prompt_tokens |
| 等待时间 | 任务 `created_at` + 首个 RunLog `started_at` | v2 已补时间戳；旧任务缺失/坏值不计入样本 |

v1 的口径混合「窗口运行」与「当前任务快照」：运行指标按窗口，任务快照反映当前
状态；文档与响应 `definitions` 明确标注，避免把快照数当窗口数。

## 3. 接口

`GET /api/metrics?project=<name>&days=14&compare=1`（需登录）：

```json
{
  "ok": true,
  "metrics": {
    "version": "obs-1",
    "window": {"days": 14, "since": "...", "until": "..."},
    "definitions": {...},
    "totals": {"runs": 10, "done": 8, "cancelled": 1, "cancel_rate": 0.1,
               "review_fail_rate": 0.25, "p95_seconds": 1234.5,
               "unit_cost_cny": 0.42, "usage": {"cost_cny": 3.36,
               "cache_hit_rate": 0.62}, "throughput_per_day": 0.57},
    "projects": [...],
    "comparison": {"throughput_delta": 0.3, "rework_rate_delta": 0.1,
                   "warnings": ["吞吐上升但审查返工率恶化，不能视为有效扩容"]}
  }
}
```

- `project` 省略 = 全部项目；`days` 1~180；
- `compare=1` 额外计算前一窗口并给出对比与恶化警告；
- 响应即 JSON 报告，可直接保存/归档；`definitions` 随报告导出，避免口径漂移；
- 运行台账关闭时运行指标为 0，用量/任务指标仍可用。

## 4. 验收

1. done/cancelled/返工率/取消率/P95/单位成本/缓存命中与构造数据一致。
2. 未配单价时成本为 0、单位成本仍可计算（0 / done）；无 done 时单位成本 null。
3. 空项目、坏任务文件、坏时间戳不崩溃，计数跳过。
4. `compare=1` 在吞吐上升且返工率/取消率恶化时返回明确警告。
5. 响应含 `version` 与 `definitions`，可作为可导出报告。

## 5. 后续

- ~~看板用量页增加指标卡片~~（已完成：7/14/30/90 天切换、六项指标、恶化警告）；
- ~~逐日趋势图~~（已完成：`daily` 序列，完成/审查返工双柱，悬停显示取消/成本）；
- 任务模型补 `created_at`/`finished_at` 后计算等待时间与端到端时长；
- 人工修订时间：先在任务/评论里人工标注，后续接审批系统；
- 批次对比：固定任务集 + 代码基线 ID 写入报告，支持多次扩容对比。

## 6. v2 增补（2026-12-06）：时间戳、人工修订、合格补丁与审查问题

- **created_at / finished_at**：新建任务写入 `created_at`；执行器终态（done/blocked/cancelled）写 `finished_at`，重新入队 open 时清除。旧任务缺字段按不可用处理。
- **等待时间**：按任务窗口内最早 run 的 `started_at - created_at` 计算，输出 `waiting_time_seconds`（平均值）与 `waiting_samples`；坏时间戳/无 created_at 不计入。
- **人工修订时间**：任务 frontmatter 可选 `manual_revision_minutes`（人工填写，系统不猜测）；输出 `manual_revision_minutes` 平均值与样本数。
- **单位合格补丁成本**：分子仍为窗口总成本，分母改为「可验收补丁」= done 且（commit 非空或 review_verdict 为 pass/skipped）；输出 `accepted_patches`。
- **审查问题（VAL-02）**：`review_issues` 汇总 total/verified/unverified/pre_existing/by_severity，以及 `accepted/rejected/withdrawn/pending` 与 `evidence_downgraded`；`human_rejection_rate = rejected / (accepted + rejected)` 来自人工逐条裁决，是**真实人工口径**；`adoption_rate` 为失败轮问题在后续 pass 任务中的占比，`false_positive_rate` 为未核实问题占比（结构性代理，不等同人工判定）。
- **口径版本**：`METRICS_VERSION=obs-2`，`definitions` 同步更新。
