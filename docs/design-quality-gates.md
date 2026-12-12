# 合入前质量门：CI 命令门禁 + 确定性质量门（VAL-01）设计

> 状态：**已实现（后端 + 看板 + 测试；v2 增补依赖 CVE 与独立安全审查）**｜2026-12-06
> 关联：[`roadmap.md`](roadmap.md) §8（P0 质量门）、[`design-release-quality-gaps.md`](design-release-quality-gaps.md)、
> [`design-review-agent.md`](design-review-agent.md)、[`api.md`](api.md)

## 1. 定位

阶段②「机器先行」落地为两层门禁，均在 LLM 审查之前执行：

1. **CI 命令门禁**（项目配置）：lint / 类型检查 / 构建 / 测试在任务 worktree 的
   **已提交成果**上按序执行，覆盖项目自身工具链能发现的硬性问题。
2. **确定性质量门 VAL-01**（内建规则）：拦截传统 linter 抓不到的 AI 漂移——
   幻觉依赖、未处理异步、上下文退化产物。不依赖模型判断，输出可复现 PASS/FAIL。

两层都产出机器证据；任一阻断级问题 → **跳过 AI 审查**、复用既有返工闭环。
LLM 审查只处理语义与需求满足度，避免“模型自审自批”和重复劳动。

非目标：远程 CI、容器化隔离、并行步骤、自动安装工具链、全语言覆盖。
首版 VAL-01 支持 Python 与 JS/TS；Go/C#/Java 规则后续接入。

## 2. 执行顺序与位置

```
Agent finish(completed)
  → 提交前租约二次校验
  → WIP 提交（任务沙盒分支）
  → CI 命令门禁（项目配置，可关闭）
  → 确定性质量门 VAL-01（项目配置，可关闭）
  → AI 审查（已有）
  → 合入前重测 / 风险审批（已有）
```

- 只验证**已提交成果**：CI / 质量门失败不影响 WIP 提交与 worktree，返工从分支尖续作。
- CI 步骤执行后若修改了受版本控制的文件 → 按失败处理（验证对象 ≠ 合入对象）。
- 非 git 项目：CI 可在项目根执行；VAL-01 跳过并记录原因（无提交基线可比）。
- 补审路径（`review_pending` 重启恢复）先重跑两层门禁，再跑 AI 审查。

## 3. 配置模型（项目级，默认关闭）

```yaml
projects:
  - name: myapp
    ci:
      enabled: true
      steps:
        - name: lint
          command: ["ruff", "check", "."]
          timeout_seconds: 300
        - name: unit
          command: ["uv", "run", "python", "tests/run_all.py", "--unit-only"]
          timeout_seconds: 600
          required: false
    quality_gate:
      enabled: true
      fail_on: major          # major（默认，blocker/major 阻断）| blocker
      exclude: ["**/migrations/**"]
```

CI 字段校验沿用 `premerge_test_command` 的既有约定：argv 数组、不经 shell、
加载期与运行期双重命令白名单；`name` 唯一、超时 1~3600、最多 20 步。
`quality_gate.exclude` 为相对项目根的 glob，最多 50 条。

## 4. VAL-01 规则（首版）

| 规则 | 语言 | 严重度 | 判定 |
| --- | --- | --- | --- |
| `hallucinated_import` | Python / JS/TS | blocker | 变更文件**新增**的导入不在 manifest（pyproject / requirements / package.json）中，且不是标准库、本地模块或常见导入名映射 |
| `floating_async` | Python / JS/TS | major | Python：`asyncio.create_task` / `ensure_future` 作为独立语句（未 await/未保存句柄）；JS/TS：单行 `fetch(...)` / `new Promise(...)` 表达式语句（未 await/return/赋值/链式处理） |
| `duplicate_block` | 通用文本 | minor | 文件内出现重复的 8 行规范化代码块（复制粘贴信号） |
| `complexity_jump` | Python | minor | 函数复杂度 ≥40，或较基线上升 ≥15 |
| `syntax_error` | Python | blocker | 变更文件存在语法错误（无法导入） |
| `secret_leak` | 通用文本 | blocker | 高置信格式的明文密钥/令牌（OpenAI/Anthropic/AWS/GitHub/GitLab/Google/Slack/JWT/PEM/Bearer/URL token/连接串密码） |

约束与降噪：

- **只检查新增**：导入/异步调用与基准分支内容对比，存量问题不计入本次；重复块/复杂度
  只做非阻断提示。
- 没有 manifest 时不判定幻觉依赖（无法证明，宁缺勿滥）。
- 导入名≠发行包名的常见映射（PyYAML/yaml、pillow/PIL 等）与本地模块、标准库白名单。
- JS/TS 跳过相对路径、`node:` 内建、`@/`/`~/`/`#` 别名；单行 Promise 规则不覆盖跨行链式调用。
- `secret_leak` 复用脱敏模块的高置信规则与自定义规则，对**所有**文本类变更文件生效
  （不限扩展名），不随 `masking.enabled` 关闭；证据只记录类别、行号与最多 4 字符预览，
  绝不写入完整凭据。误报可用 `quality_gate.exclude` 排除。
- 单文件 512 KiB、单次 300 个变更文件上限；头部 8 KiB 含 NUL 的二进制文件跳过；按文件/行号排序，输出稳定。

## 5. 检查项状态与完成证据（P1 安全审查）

质量门除问题清单外，还输出 `checks` 显式状态，避免「没报错 = 没问题」的误读：

| 检查项 | 状态 | 说明 |
| --- | --- | --- |
| `secret_scan` | pass / fail / skipped | 离线高置信密钥扫描；失败时问题清单含 `secret_leak`（只记类别/行号/4 字符预览） |
| `dependency_cve` | not_run（当前） | 质量门不发起网络请求；需要 CVE 审计时在项目 `ci` 配置 `pip-audit` / `npm audit` 等步骤，状态会如实显示未执行 |

完成证据由执行器在任务结束时汇总，写入任务备注「[完成证据]」、RunLog
`completion_evidence` 事件与 `meta.json.evidence`：

- `verification`：`run_command` 中归类为 test / typecheck / lint / build 的命令
  （只存类别、退出码、工具名，不存命令参数），单任务封顶 20 条；
- `screenshots`：`browser_screenshot` 成功次数；
- `changed_files` / `ci` / `quality` / `review`：变更文件与各门禁结论。

没有采集到任何证据时明确写「未采集到运行/截图/门禁证据」，不把模型自述当已验证。
该证据当前只用于展示与审计，不单独阻断完成（是否升级为强制门禁待实测）。

## 6. 失败处理与返工闭环

CI / VAL-01 失败被收敛为一次「审查未通过」结论（`source=ci|quality`），复用既有
`review_max_rounds` 状态机，不新增任务状态：

- 问题清单写入任务正文：CI →「## CI 门禁结果」，VAL-01 →「## 质量门结果」；
  下一轮执行 Agent 直接看到可复现证据。
- 达返工上限 → `blocked`，成果保留在任务分支。
- 门禁通过时也写「通过」节，替换上一轮失败证据，避免返工后旧结论残留。
- 门禁结果不产生 `kind=review` 用量（只统计真实 LLM 消耗）。
- 任务被强制停止 → `error`，走既有「保持待审」补审路径，不误判返工。

## 7. 运行台账

- 事件：`ci_start` / `ci_step` / `ci_verdict`、`quality_start` / `quality_verdict`、
  `completion_evidence`（任务结束汇总）。
- 工件：`ci.json`（步骤/退出码/耗时/输出尾部）、`quality.json`（规则/严重度/文件/行号/证据/检查项状态）。
- `meta.json` 增 `ci_verdict` / `quality_verdict` 与 `evidence`（完成证据）；
  所有自由文本经 `redact_text` 脱敏。

## 8. 结构化 AI 审核收口（与 VAL-01 同批）

- 审查问题三分类：重要（blocker/major）/ 小（minor）/ 改动前已存在（`pre_existing`）。
- 确定性守卫：`action=completed` 但仍有未处置重要问题 → 强制 `fail`。
- 返工轮要求逐条核对上轮问题，已解决不重复提出、同类问题一次说全。
- 审查提示词附带 CI / VAL-01 结果作为机器证据，避免重复全量执行。

### 8.1 审查发现核实（VAL-02 首版）

AI 审查的结构化问题在写入任务正文前做确定性核实：

- 文件必须存在于审查工作区且不越界；`line` 必须在文件行数范围内。
- 核实失败的问题保留展示并标注「未核实：原因」，但不参与「结论为通过但仍有
  重要问题 → 强制不通过」的守卫，避免模型幻觉行号把任务卡死。
- 核实结果写入 `ReviewIssue.verified` / `verification`，随 `review.json` 留档。
- 尚待补：人工采纳率/误报率统计；核实通过后仍由人工/AI 判断问题语义是否成立。

## 9. 验收用例

1. 未配置 `ci` / `quality_gate` 时行为与 0.37.0 一致。
2. CI 必需步骤失败 → AI 审查零调用、任务返工、正文含失败输出。
3. CI 可选步骤失败 → 整体 warn 放行，AI 审查照常。
4. VAL-01 检出幻觉依赖 / 未处理异步 → 阻断、跳过审查、正文含规则与文件。
5. `fail_on=blocker` 时 major 的异步提示不阻断。
6. 存量问题（基线已有）不计入本次；无 manifest 不误报。
7. 门禁通过后 AI 审查收到机器证据并正常合入；归档正文含通过节。
8. 步骤修改受版本控制文件 → 失败；超时/停止 → 进程树被清理。
9. 结构化审查：`completed` + 重要问题 → 强制不通过；`pre_existing` 不阻断。
10. 变更文件含高置信明文密钥 → `secret_leak` 阻断，任务正文/`quality.json`/日志
    均不含完整凭据；无密钥文件不误报。
11. 任务完成 → 备注含「[完成证据]」，RunLog 有 `completion_evidence` 事件与
    `meta.json.evidence`；验证命令/截图/门禁缺失时明确标注，不伪造通过。
12. 审查问题指向不存在的文件或越界行号 → 标记「未核实」，保留展示但不单独
    触发强制不通过；有效文件/行号仍按原规则阻断。

## 10. 已知边界

- VAL-01 是启发式规则，不追求零误报；首版以“低误报、可解释”为优先，规则扩展需配
  基准用例。
- Python 动态导入、`TYPE_CHECKING` 块、复杂 monorepo 路径别名可能漏检；按需加映射/排除。
- 重复块与复杂度为提示级，不影响合入；是否提升为阻断需实测后决定。

## 9. v2 增补（2026-12-06）：依赖 CVE 与独立安全审查

- **依赖 CVE**：项目 `quality_gate.cve_mode` 支持 `off`（默认）/`auto`/`online`/`offline`；`offline` 读取项目内相对路径 `cve_snapshot`，`online/auto` 调 OSV `querybatch`。只审计锁定版本（`==`），不联网时明确 `not_run`，不假装通过；命中以 `dependency_cve`（major）阻断。
- **独立安全审查轮**：`review.security_enabled` 默认开启；在 AI 审查前对变更文件做确定性密钥扫描 + 可选 CVE（不额外调用模型）。失败写 `security.json` / `security_verdict` 事件并阻断；关闭后行为回到旧版。
- **审查裁剪**：质量门通过摘要会列出已覆盖规则，审查提示词明确「不要重复报告质量门已覆盖的同类硬性问题」，只聚焦语义与需求满足度。
- **回放**：`GET /api/runs/detail` 新增 `agent` 参数，按 actor/agent_name/role 过滤事件，支持查看单个 Agent 的消息级轨迹；RunLog 保留天数/总容量仍由 `runlog.retention_days` / `max_total_mb` 控制。

## 11. v3 调优（2026-12-12）：安全审查保留量与默认门禁策略

### 11.1 保留量（evidence retention）

- **门禁证据上限**：质量门与独立安全审查单次最多保留 `MAX_FINDINGS_RETAINED = 200`
  条问题（`quality_gate.py`），按严重度优先（blocker → major → minor），同级保持
  原文件/行号顺序。verdict 与规则计数仍按**完整**问题集计算；超出部分只在
  `summary` 注明「另有 N 条未列出」，避免大仓库密钥扫描或 CVE 命中把
  `security.json` / `quality.json` 撑到不可读。
- **任务正文/返工输入上限**：新增 `review.max_issues`（1~500，默认 100）。AI 审查
  与各门禁写入任务正文的问题按严重度优先保留；单条 message 截断到 1200 字符，
  纯文本兜底 `issues_raw` 截断到 4000 字符，均明确标注「已截断」。未列出的问题
  仍计入 verdict 与规则计数；落盘工件同样受该上限约束，避免证据文件无限膨胀。
- **独立安全审查节**：`source=security` 的结论写入独立「## 安全审查结果」节，
  不再复用「## 审查结果」覆盖 AI 审查结论；该节同时加入任务指纹的系统节白名单，
  重跑/补审不会因系统追加内容触发 `stale_lease`。

### 11.2 默认门禁策略

- `review.security_enabled` 默认开启：AI 审查前先做确定性密钥扫描（blocker）与
  可选依赖 CVE（major），不额外调用模型。
- 新增 `review.security_fail_on`（`major` 默认 / `blocker` 可选），**独立于项目
  `quality_gate.fail_on`**：默认 `major` = 密钥泄露与依赖 CVE 都阻断；设为
  `blocker` = 仅高置信密钥阻断，CVE 保留为「非阻断提示」。这样关闭或放宽质量门
  不会静默放宽安全门，反之亦然。
- 安全审查通过时，其摘要（含 `secret_scan` / `dependency_cve` 状态与非阻断提示
  数量）作为**机器证据**传给 AI 审查提示词；提示词要求密钥/CVE 类硬性问题不重复
  报告，AI 审查聚焦认证、授权、注入与数据流等语义风险。
- 策略评估结论：默认保持「安全门开启 + 密钥阻断 + CVE 阻断」；对误报敏感或处于
  存量 CVE 清理期的项目，可只在项目级把 `quality_gate.cve_mode` 设为 `off`（或
  全局 `security_fail_on: blocker`）降级为提示，不关闭整个安全门。

### 11.3 验收

1. 安全审查失败的任务正文出现「## 安全审查结果」，不覆盖同轮/上轮「## 审查结果」。
2. 250 条密钥命中 → `security.json` 保留 200 条、summary 标注另有 50 条，verdict 仍 fail。
3. 120 条审查问题 + `max_issues=100` → 任务正文保留 100 条（严重度优先）并标注未列出条数。
4. 离线 CVE 命中 + `security_fail_on=major` → 阻断；`blocker` → pass 且 summary 含非阻断提示。
5. 安全审查通过摘要出现在 AI 审查提示词的机器证据节。
6. 修改「## 安全审查结果」内容不改变任务指纹，修改普通正文仍改变指纹。
