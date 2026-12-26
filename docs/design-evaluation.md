# 盲测评测资产与工件导出（ECO-01/02）设计（v1）

> 状态：**已实现（清单 + 验收执行 + 报告 + 工件包 + CLI + 看板评测页）**｜2026-12-05
> 关联：[`roadmap.md`](roadmap.md) §8（P1 评测）、[`evaluation.py`](../orcsy/runtime/evaluation.py)

## 1. 定位

把试点任务做成**可复现、可评审、可导出**的盲测评测资产：

- 冻结任务说明、基线 commit、验收命令与评分规则；
- 区分 `blind`（用于调参/迭代）与 `heldout`（完全留出，未参与调参）；
- 成功率按「任务完成 + 验收命令全部通过 + 审查非 fail」计算，并计入人工修订/等待时间；
- 报告与工件包可导出（版本、清单摘要、校验和、复现说明），供内部评审/外部贡献。

非目标：自动选择任务、自动跑完整 Agent 流水线、替代人工评审。v1 负责**评分与导出**，
任务执行仍由 Orcsy 正常调度完成。

## 2. 清单格式（eval.yaml）

```yaml
name: demo-eval
version: 1
baseline: 3f2a...            # 冻结基线 commit（必填）
project: D:/Repos/demo       # 被测项目路径（可被 --project 覆盖）
manual_success_rate: 0.6     # 人工流程对照（可选）
manual_revision_minutes: 30  # 人工修订总耗时（可选）
tasks:
  - id: fix-null
    kind: bugfix             # bugfix / tests / review / feature
    split: blind             # blind / heldout
    task_id: P2-fix-null     # Orcsy 任务 ID（读取 tasks/ 或 tasks/done/ 结果）
    acceptance:              # argv 数组，shell=False，逐条全部通过才算通过
      - [python, -m, pytest, tests/test_null.py, -q]
    manual_revision_minutes: 10
    waiting_minutes: 5
  - id: heldout-tests
    kind: tests
    split: heldout
    task_id: P2-add-tests
    tuning_used: false       # heldout 必须为 false，否则拒绝加载
    acceptance:
      - [npm, test]
```

校验：任务 ID 唯一、kind/split 枚举、acceptance argv 非空、人工耗时为数字；
`heldout + tuning_used: true` 直接报错，防止留出集被调参污染。

## 3. 报告

`build_report()` 对每个任务：

1. 从清单 `outcome` 或任务文件（`tasks/<id>.md` / `tasks/done/<id>.md`）读取结果；
2. 在项目目录执行验收命令（argv、无 shell、600s 超时、输出脱敏、尾部 4000 字符）；
3. `success = outcome=done && 验收全部通过 && review_verdict != fail`；
4. 汇总总成功率、blind/heldout 分组、人工修订/等待耗时、人工流程对照；
5. 输出 `format=orcsy-eval-report-1`、清单 SHA-256、基线、口径定义与逐任务证据。

## 4. 工件导出（ECO-02）

`orcsy eval --manifest eval.yaml --out report.json --export bundle/` 导出：

```
bundle/
  report.json          # 评测报告（脱敏）
  manifest.json        # 冻结清单（脱敏）
  tool_schema.json     # 本轮工具 schema（不含实现）
  policy.json          # 权限/风险/沙箱/重规划/审查策略快照（不含密钥）
  prompts/             # AGENT.md 与角色模板
  traces/              # 按任务的 RunLog meta / diff.patch（脱敏，最多 5 次）
  REPRODUCE.md         # 版本、基线、复现命令、脱敏提示
  checksums.json       # 每个文件的 SHA-256
```

导出前所有自由文本经 `redact_text`；策略快照只含非密钥字段。轨迹找不到时跳过，
不影响报告。

## 5. CLI

```bash
# 生成报告（打印或写文件）
orcsy eval --manifest eval.yaml --out report.json

# 同时导出工件包（可选 --project-name 匹配 config.yaml 项目以带运行轨迹）
orcsy eval --manifest eval.yaml --out report.json --export bundle/ \
  --project D:/Repos/demo --project-name demo
```

退出码：0 = 报告生成成功（任务失败不影响退出码）；1 = 清单/执行错误。

## 6. 验收

1. 两个任务（blind done + heldout blocked）：成功率 0.5，分组正确，人工耗时汇总正确。
2. 验收命令失败：该任务成功为 false，原因写明「验收命令未全部通过」。
3. `heldout + tuning_used: true`：清单加载报错。
4. 工件包含报告/清单/schema/策略/提示词/复现说明/校验和；checksums 可校验。
5. 清单 `manual_success_rate` / `manual_revision_minutes` 进入报告对照。
6. 坏任务文件/缺失任务不崩溃，按 unknown 计失败。

## 7. 后续

- ~~看板「评测」页~~（已完成：项目/清单预览、后台生成报告、结果表格、下载报告 JSON、导出工件包；验收命令受项目命令白名单约束）；
- 任务模型补 `created_at/finished_at` 后自动计算真实等待/端到端时长；
- 多批次对比（固定任务集 + 基线 ID）与置信边界标注；
- 导出的轨迹可加 trace 摘要（工具调用统计）而非仅原始 meta/diff。
