# 预算硬闸设计（V1-R3）

> 版本 V1.1 ｜ 2026-11-16（2026-12-15 增补币种与汇率）｜ 关联：`docs/plan-v1-trusted-pipeline.md` §4.5
> 状态：已实施（分支 `feat/trusted-pipeline-r3`；币种与汇率已随任务源分支实施）

---

## 1 目标

让无人值守运行有**成本上限**：

- 单任务 token / 成本超限 → 立即停止执行，不继续烧 token；
- 单项目当日 token 超限 → 暂停领取新任务（软停），避免一觉醒来账单翻倍；
- 超限是「可恢复的受阻」，不是失败：成果保留，调高预算或次日重新入队即可续跑。

非目标：按模型/按时间窗的复杂计费策略、跨项目总预算、账单对账。

---

## 2 配置

```yaml
budget:
  enabled: false                     # 默认关闭，升级行为不变
  max_tokens_per_task: 0             # prompt + completion；0 = 不限制
  max_tokens_per_project_per_day: 0  # 本地自然日；0 = 不限制
  max_cost_per_task_cny: 0           # 元；需 prices 配单价
  usd_to_cny_source: auto            # 汇率来源：auto 自动获取（缺省）/ manual 手动
  usd_to_cny: 7.2                    # 汇率/回退值（manual 模式使用；auto 成功后同步为最近一次成功汇率）
  prices:                            # 每百万 tokens 的单价，币种缺省人民币
    deepseek-chat: {prompt: 1.0, completion: 2.0}
    gpt-5: {prompt: 1.25, completion: 10.0, currency: usd}   # 按美元计价的外国模型
```

- 看板「设置 → 预算与成本」可改 enabled / 三个限额 / 汇率来源与手动值 / 单价表并即时生效
  （单价表每行可选币种：人民币或美元）；
- **币种与折算（2026-12-15）**：`currency` 缺省即人民币、不落盘（旧配置往返字节不变）；
  标 `usd` 的单价先按原币算出美元金额，再乘汇率折成人民币——**成本上限、
  项目当日台账、用量页指标统一以人民币计**，国内外模型可以混用、共用同一个上限；
  同时另记一笔原生美元小计 `cost_usd`（仅供对账展示，不参与闸门判断）。
- **汇率自动获取（`orcsy/integrations/exchange_rate.py`）**：`usd_to_cny_source` 缺省 `auto`——
  依次尝试中国货币网中间价（主源，国内访问最快、数据权威、免密钥）与 jsDelivr 上的
  currency-api（备用源）。缓存 24 小时内直接使用，过期后首次使用时重新获取；失败时
  先用过期缓存，从未成功过才回退手动值；失败后 1 小时内不重试。结果落在
  `state/exchange_rate.json`（跨重启保留）。出网白名单按两个来源主机自动放行（仅 auto
  模式）。主源是网站内部的数据接口而不是正式开放的 API，地址可能变更，所以必须保留
  回退与备用源。**只有标了美元的单价才会触发汇率获取**：人民币单价不碰汇率，没配美元
  模型的环境不会因此联网。应用启动后在后台预取一次（`start_background_refresh`），
  看板可「立即更新」（`POST /api/budget/exchange-rate/refresh`）。
  自动获取成功（或从缓存恢复）后会把内存中的 `usd_to_cny` 同步为最近一次成功汇率（四舍五入 4 位小数），
  设置页数值框与当前生效汇率保持一致；用户保存预算设置时随配置写回，手动模式不自动改写。
  汇率是估算口径，不是账单结算：厂商实际结算价以账单为准；
- 模型名精确匹配，找不到单价则成本按 0 计；
- `save_config` 整体写回，看板任意保存不会丢单价表（含缓存价与币种）。

---

## 3 计量与存储

- `BudgetStore`：`<配置目录>/state/budget.json`，按项目保存**当日** prompt/completion/cost
  （`cost_cny` 人民币计价 + `cost_usd` 原生美元小计；旧状态文件没有 `cost_usd` 时按 0 起算）；
  - 跨进程文件锁 + 原子替换（与租约同一套机制）；
  - 日期变化自动归零；快照供看板展示。
- `BudgetTracker`：一次任务一个，子代理共享同一实例；
  - 每次模型调用后由 `LLMClient._acc_usage` 上报；
  - 记录先写 store 再判超限，保证超限那一次的消耗也计入；
  - `precheck()` 在每次 HTTP 请求前执行：已超限（含子代理触发）不再发请求；
  - 任务级计数在内存，进程重启后从 0 开始（当日项目累计仍在文件里）。

> 只统计 **开启预算之后** 产生的模型调用；开启当天的历史调用不会回填（usage.jsonl 有完整台账，但不做回填以避免重复计算）。

---

## 4 执行语义

| 触发 | 动作 |
| --- | --- |
| 单任务 token 超限 | `BudgetExceeded(scope=task)` → 停止工具循环，`outcome=blocked`，`block_reason=budget_exceeded` |
| 单任务成本超限 | 同上（仅当该模型配置了单价） |
| 项目当日超限（执行中） | `BudgetExceeded(scope=project)` → 当前任务 blocked；下一轮扫描软停 |
| 项目当日已超限（扫描前） | `scan_and_work` 直接返回 0，不领取新任务 |
| 看板展示 | 项目卡片「预算暂停」标签；设置页显示各项目今日 tokens/成本 |

超限后的任务：

- 不提交、不合并；worktree 保留（与审查失败同策略）；
- 任务文件 frontmatter 写 `block_reason: budget_exceeded`，正文进度写明确原因；
- run 台账 `exit_reason=budget_exceeded`；
- 重新入队时 `_mark_in_progress` 清除旧 `block_reason`。

---

## 5 代码接入点

| 位置 | 改动 |
| --- | --- |
| `orcsy/runtime/budget.py` | `BudgetStore` / `BudgetTracker` / `BudgetExceeded` / 模块级配置与单例 |
| `orcsy/llm/__init__.py` | `LLMClient.budget`；`_post` 前 precheck；`_acc_usage` 后 record |
| `orcsy/executor/__init__.py` | 每任务建 tracker；异常收敛为 blocked；review 共享 tracker |
| `orcsy/runtime/subagent.py` | 子代理继承父 tracker，超限由父循环停止 |
| `orcsy/agent/__init__.py` | 扫描前项目软停；回写 block_reason；清旧原因 |
| `orcsy/tasks/model.py` | `block_reason` 解析与 frontmatter 读写 |
| `orcsy/web/settings_service.py` / `web.py` | 分块保存、热生效、状态曝光、项目预算标签 |
| 前端 | 设置页「预算与成本」；项目卡片「预算暂停」 |

---

## 6 兼容与边界

- 默认 `enabled: false`：旧配置无需修改，升级后行为不变；
- 不新增任务状态值：仍用 `blocked` + `block_reason`，看板/旧任务/归档逻辑不受影响；
- 任务级计数重启即清零（同一次运行内的硬闸；跨重启的累计由项目日窗负责）；
- 审查 Agent 的 tokens 计入同一个任务 tracker（任务总成本包含审查）；
- 子代理异常被吞也无妨：tracker 的 `exceeded` 标记会让父循环在下一次请求前停止；
- 项目只有 **token** 日上限，没有成本日上限（单价因模型而异，避免误判）；
- 单价缺失时成本为 0：配置了 `max_cost_per_task_cny` 但没配单价不会生效；
- 币种只认 `cny` / `usd`（大小写不敏感），其他值加载与保存都报错；`usd_to_cny` 必须
  在 0.01~100000 之间，显式填 0 会被拒绝而不是悄悄换成缺省值；
- `usd_to_cny_source` 只认 `auto` / `manual`（大小写不敏感），缺省 `auto`。

---

## 7 测试

`tests/test_budget.py`：

1. 当日用量累计、跨日归零、快照；
2. 单任务 token 超限、成本超限；
3. 项目当日超限 + 软停判断；
4. `LLMClient` 用量上报与请求前拦截；
5. 项目预算用尽 → `scan_and_work` 零模型调用；
6. 执行器硬停 → `blocked + block_reason=budget_exceeded`；
7. `block_reason` frontmatter 写入/清除/解析；
8. 看板设置分块保存、热生效、非法值拒绝。

手工验收：设置极小上限跑一个任务，确认任务受阻、worktree 保留、项目卡片显示「预算暂停」、设置页能看到今日用量。
