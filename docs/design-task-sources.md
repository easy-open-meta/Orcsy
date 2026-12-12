# 批量添加与第三方 DevOps 任务面板接入设计

> 状态：**M1 已实现（2026-12-12）；M2–M6 设计待评审**｜2026-12-09
> 目标版本：0.40.0+
> 关联：[`task_batch.py`](../orcsy/task_batch.py)、[`issues.py`](../orcsy/issues.py)（现有仓库 Issues 导入）、
> [`scheduler.py`](../orcsy/scheduler.py)、[`task_service.py`](../orcsy/task_service.py)、
> [`secret_store.py`](../orcsy/secret_store.py)、[`egress.py`](../orcsy/egress.py)、
> [`design-credential-security.md`](design-credential-security.md)、[`design-egress.md`](design-egress.md)

## 1. 背景与目标

当前任务来源只有两种：看板/任务文件手写，或绑定单个远程仓库导入 open Issue
（[`issues.py`](../orcsy/issues.py)）。实际使用中还有两类需求：

1. 一次性把一批事项（Excel/文档里的清单、会议纪要列表）快速变成任务；
2. 团队已经在禅道 / Azure DevOps 的任务面板里维护工作项，希望 Orcsy
   直接读取面板列表与内容，而不是人工搬运。

本设计覆盖：

- **批量添加**：对话框逐行填写标题、选择优先级，一次创建多个任务（兼容纯文本/API 列表导入）；
- **外部任务源（Task Source）**：项目可绑定多个第三方面板，按需/定时拉取指定
  面板/列表中的未完成事项，生成标准 `tasks/*.md` 任务文件；
- 首批适配器：**禅道（REST API v1）**、**Azure DevOps（Cloud / Server）**。

> **范围调整（2026-12-09）**：Trello 移出首批。原因：Trello 是纯云产品、无自托管 /
> Data Center 版本；一键浏览器授权依赖 `return_url`（存在预登记/可达性限制，需真机
> spike）。首批优先交付可私有化部署的禅道与 Azure DevOps；Trello 适配器及一键授权
> 设计保留在 git 历史，后续如需要可重新纳入，或通过插件机制实现。

**不做（一期）**：

- 不把 Orcsy 任务状态/评论回写到外部面板（与现有 Issues 导入保持一致的单向语义）；
- 不做附件下载、评论同步、字段全量镜像；
- 不兼容禅道 18.x 以下的旧版 `?m=task&f=json` 接口（会给出明确版本提示）；
- 不做外部用户 → Orcsy 角色的自动映射（仅支持可选的手工映射表，二期）。

## 2. 现状与复用点

| 能力 | 位置 | 复用方式 |
|---|---|---|
| 平台认证/分页拉取/错误提示 | [`issues.py`](../orcsy/issues.py) | 抽成 provider 模式，保留现有实现不动 |
| 定时拉取循环 | [`scheduler.py`](../orcsy/scheduler.py) `_issues_loop` | 泛化为 `_task_source_loop`，兼容旧 `repo.auto_pull_interval` |
| 项目级绑定与三态保存 | [`config.py`](../orcsy/config.py) `repo`、[`web.py`](../orcsy/web.py) `_project_payload` | 新增 `task_sources` 列表字段，沿用「键缺失=保持原值」语义 |
| 凭据存储 | [`secret_store.py`](../orcsy/secret_store.py) | 新来源只存 `credential_ref`，不落明文 |
| 出网白名单 | [`egress.py`](../orcsy/egress.py) | 配置的 `base_url` 主机自动加白 |
| 任务创建/校验/ID | [`task_service.py`](../orcsy/task_service.py) `create_or_update_task` | 批量添加与导入统一复用 |
| 前端绑定 UI / 同步按钮 | [`Dialogs.vue`](../dashboard/src/components/Dialogs.vue)、[`ProjectsView.vue`](../dashboard/src/views/ProjectsView.vue) | 新增「任务来源」分区与「同步任务」下拉 |

## 3. 总体架构

```
orcsy/
  task_sources/
    __init__.py      # 注册表、配置清洗、统一同步入口、状态汇总
    base.py          # ExternalTask / Scope / Provider 协议 / SourceError
    importer.py      # ExternalTask → tasks/*.md（复用 issues 的规则）
    zentao.py
    azure_devops.py
    html_md.py       # HTML → Markdown（正文/验收标准）
  issues.py          # 保持不变；可作为 provider "repo_issues" 注册（二期，可选）
```

统一流程（适配器只负责「拉」）：

1. `test(cfg)`：鉴权 + 版本探测；
2. `list_scopes(cfg)`：返回可选面板/列表（禅道 project/execution、ADO project/backlog）；
3. `fetch(cfg, scope)`：返回 `ExternalTask[]`（过滤关闭项、正文截断 ≤20k）；
4. `import_external_tasks()`：写任务文件、stem 去重（扫 `tasks/*.md` + `done/*.md`）、单次上限 200 条。

### 3.1 外部任务 → 任务文件映射

| 外部字段 | Orcsy |
|---|---|
| 标题 | `title`（换行压成空格，空则 `#id`） |
| 描述 / 验收标准 | 正文；HTML 转 Markdown，验收标准单列 `## 验收标准` |
| 标签 / tags | `labels`（去重、≤10） |
| 优先级 | 标签里的 `P0~P4` 优先；否则按平台字段映射（禅道 `pri`、ADO Priority），默认 P2 |
| 外部负责人 | 默认不映射（外部用户 ≠ 角色），只写入来源横幅；可选 `assignee_map` 二期 |
| 状态 | 只决定是否导入/跳过，不写入 Orcsy 状态；导入后统一 `open` |
| 来源 | `source`（人类可读）、`source_key`（机器去重）、`source_url`、`external_status` |

任务 ID / 文件名：`zt-{source_slug}-{id}`、`ado-{source_slug}-{workItemId}`，
满足 `TASK_ID_RE`，与现有 `issue-*` 不冲突。
`source_slug` 取来源创建时生成的不可变 `id`，改显示名不影响去重。

### 3.2 去重与重复导入

一期沿用 Issues 的 stem 去重（现有任务文件 + `done/`），行为一致、无新状态文件。
已知副作用与 Issues 相同：删掉一个仍未关闭的导入任务，下次同步会重新导入。
若需要「删掉就不再导入」，二期加 `state/task_sources/{project}.json` 记录已导入
`source_key`；这引入新的状态文件（需纳入备份/迁移），按实际反馈决定。

### 3.3 核心数据结构

```python
@dataclass
class Scope:                 # 可选的「面板 / 列表 / 项目」
    id: str                  # 平台内稳定标识（execution_id / list_id / ADO project）
    name: str                # 展示名
    parent: str = ""         # 上级展示（board / project），仅 UI 用

@dataclass
class ExternalTask:
    provider: str            # zentao / azure_devops
    source_id: str           # 项目内绑定的 source.id
    external_id: str         # 平台内 ID（任务号 / 卡片 ID / Work Item ID）
    title: str
    body: str                # 已转 Markdown、已截断（≤20k）
    labels: list[str]        # ≤10
    priority: str            # 适配器/映射后统一为 P0~P4
    url: str
    status: str              # 外部状态（只写入来源行与 external_status）
    assigned_to: str         # 外部负责人（只展示，不映射 assignee）
    updated_at: str
```

导入器（`importer.py`）的硬约束：标题 ≤200 字、正文 ≤20k 字符、标签 ≤10 个；
单条写入失败只记该条错误，不中断整批；任务文件以「来源横幅 + 正文」写入，
frontmatter 增加 `source_key` / `source_url` / `external_status`，并可选写入
`requires_human_approval: true`（按来源配置，见 §5 安全建议）。

### 3.4 单次同步流程与失败处理

1. 读取 source 配置并校验（类型、URL、scope、凭据引用）；
2. 认证（禅道按需换 token，内存缓存；ADO 每请求带 PAT）；
3. 拉取列表（分页/上限，适配器内部处理平台差异）；
4. 只读取未完成项，抓取正文/验收标准（列表接口不含正文时再逐条取详情）；
5. 过滤已关闭项 → 生成 `ExternalTask` → 按 stem 去重；
6. 逐条写任务文件（失败计行级错误）→ 汇总 `imported / skipped / failed`；
7. 记录来源状态 `{last_run_at, imported, skipped, failed, last_error}` 供看板展示。

失败策略：单来源失败不影响其他来源/项目；连续失败按 1×→2×→4×… 退避（上限 1 小时，
成功即复位）；平台返回 429 且带 `Retry-After` 时优先遵循；同一来源的手动同步与
定时同步加进程内锁，避免重叠执行。

## 4. 配置与凭据

```yaml
projects:
- name: caresy
  task_sources:
  - id: zt-main                 # 生成后不可变，用于文件名与 scope
    type: zentao                # zentao | azure_devops
    label: 部门禅道
    enabled: true
    base_url: https://zentao.corp.cn:8080
    credential_ref: project/task_sources/zt-main   # 只存引用
    scope: {project_id: 12, execution_id: 45, object: task}
    filters: {statuses: [wait, doing], assigned_to: ""}
    mapping: {priority: {1: P1, 2: P2, 3: P3, 4: P4}, require_human_approval: false}
    pull: {interval_seconds: 600, limit: 100}
```

- 凭据写入 `SecretStore`，config 只留 `credential_ref`；`/api/state` 只下发
  `configured: true` / 掩码，不回显任何明文。
- 出网白名单按每个来源的 `base_url` 派生，与 `repo` 同规则自动放行。
- 保存后沿用现有热重载约定：下一个任务边界/调度周期生效。
- `task_sources` 为可选字段，缺省空列表；在 `save_config`、`config.example.yaml`、
  `tests/config_samples` 中同步，保持配置字节级往返契约。

## 5. 平台适配器

> 下列接口按各平台官方 REST 文档设计；落地时以「测试连接」的版本探测与契约测试为准，
> 版本差异收敛在适配器内部。

### 5.1 禅道（首批仅 REST API v1，18.x+）

- 认证：优先填 token；否则 `POST /api.php/v1/tokens`（account/password）换 token，
  内存缓存不落盘，请求头 `Token`。
- 面板：`/api.php/v1/projects` → `/api.php/v1/projects/{id}/executions`；
  实体支持 `task` / `story`（需求）/ `bug`，默认 `task`。
- 拉取：按 execution/project 查询 `wait/doing` 状态；`story` 的 `spec` 与 `verify`
  分别作为正文与验收标准。
- 版本兜底：`/api.php/v1/*` 404/401 时提示「版本过低或未开启 REST API（需 18.x+）」，
  不兼容旧版接口。
- 风险：自托管子路径、自签证书、开源版/企业版 API 差异，验收需用真实实例。

### 5.2 Azure DevOps（Cloud + Server）

- 认证：PAT（Basic `":" + PAT`），仅需 `Work Items: Read`。
- 面板：`GET /_apis/projects` 选项目；可按 Area Path / Iteration Path / Work Item Type 过滤。
- 拉取：WIQL `POST /{org}/{project}/_apis/wit/wiql` 取 ID（状态/类型白名单，`TOP 200`），
  再 `POST /_apis/wit/workitemsbatch` 批量取 `System.Title/Description/State/Tags/
  AssignedTo/WorkItemType`、`Microsoft.VSTS.Common.Priority/AcceptanceCriteria`。
- 映射：Description + AcceptanceCriteria 转 Markdown；Tags 按 `;` 拆；Priority 1~4 → P1~P4。
- 兼容：`dev.azure.com/{org}`、`{org}.visualstudio.com`、on-prem `https://server/tfs/Collection`；
  `api-version` 可配，默认 7.1，失败回退 6.0。
- 风险：HTML 保真度、WIQL 值拼接需白名单/转义、大字段截断、父子层级一期只写正文。

### 5.3 HTML → Markdown

推荐引入 `markdownify`（纯 Python，加入 `pyproject.toml` 与 PyInstaller 收集），
并提供内置极简转换兜底；剥离 `script/style` 等不安全标签，保留链接文本。

## 6. 批量添加（M1）

> 状态：**已实现（2026-12-12）**。后端 `orcsy/task_batch.py`，API
> `POST /api/task/batch-create`、`POST /api/task/import-markdown`，看板项目卡片
> 「批量添加」对话框（逐行输入 / 导入 MD / 行级结果）。
> 单测 `tests/test_task_batch.py`、`tests/test_task_import.py`，
> Web 测试 `tests/test_task_batch_web.py`、`tests/test_task_import_web.py`。

- API：`POST /api/task/batch-create`

  ```json
  {"project": "caresy",
   "items": [{"title": "修复登录超时", "priority": "P1"},
             {"title": "补充导出说明", "priority": "P2",
              "description": "导出 CSV 时补充列说明。"}],
   "defaults": {"priority": "P2", "assignee": "", "labels": []},
   "skip_duplicates": true, "include_archived": false, "dry_run": false}
  ```

  兼容入口：`text`（每行一个标题，支持 Markdown 列表符与行首 `[P1]`/`P1:`），
  供脚本/旧调用方使用；`items` 与 `text` 同时提供时以 `items` 为准。

- 解析规则：
  - 看板逐行输入 `{title, priority, description?}`；标题为空的行忽略（不报错），
    行号保持原位置；`description` 原样写入任务正文；
  - 优先级取每行下拉值（`P0`~`P4`），缺省回落到 `defaults.priority`，再回落 `P2`；
  - `text` 模式每行一个任务，自动去掉 Markdown 列表符（`- [ ]`、`*`、`1.`），
    行首 `[P1]` / `P1:` / `P1 ` 覆盖该行优先级；
  - 单行 ≤200 字（超长逐行报错，不静默截断）；一次 ≤200 行；空行忽略。
- 去重：标题归一化（大小写/连续空格）后与现有任务比较；默认跳过重复，
  可勾选「包含已归档」；同批次内重复标题也按重复跳过；结果逐行返回
  `created / skipped / errors`（部分成功，不整批回滚）。
- `dry_run: true`：只解析并返回 `items / duplicates / errors` 预览，不写文件；
  前端预览不重复实现解析规则，避免前后端规则漂移。
- 复用 `create_or_update_task`：ID 生成、团队角色校验、`order` 追加、审计口径不变；
  审计只记行数与开关，不记标题/正文。
- UI：项目卡片「批量添加」→ 对话框默认 3 行（标题输入框 + 优先级下拉），
  「+ 添加一行」追加、每行 `×` 删除；「跳过重复 / 包含已归档」开关；
  保存后逐行显示状态（已创建/已存在/批内重复/失败）并刷新列表；移动端全屏 Sheet + 滚动区。

### 6.1 Markdown 文档导入

同一对话框提供「导入 MD 文档」，一次可选择单个或多个 `.md` / `.markdown`；
每个文档生成一个任务（不在单个文档内按标题拆分）。

- API：`POST /api/task/import-markdown`

  ```json
  {"project": "caresy",
   "files": [{"name": "登录超时.md", "content": "# 修复登录超时\n\n正文..."}],
   "defaults": {"priority": "P2"},
   "skip_duplicates": true, "include_archived": false, "dry_run": true}
  ```

- 标题识别顺序：frontmatter `title` > 首个一级标题（`# 标题` 或 Setext `标题\n===`）
  > 文件名（去扩展名）；代码围栏内的 `#` 不算标题。
- 正文：去掉 frontmatter 与选作标题的那一行，其余 Markdown 原样保留；
  没有正文也允许创建。frontmatter `priority` 仅合法 `P0`~`P4` 时生效，否则用默认值。
- 限制：单文档 ≤200 KB、单批 ≤50 个、总大小 ≤400 KB（与 HTTP JSON 1 MB 上限相匹配）；
  仅接受 `.md` / `.markdown`；单文档失败只标记该行，不阻断整批。
- 安全：导入正文先移除保留的 `<!-- orcsy:... -->` 系统节标记，避免伪造审查/进度节；
  文件名、标题、正文均不写审计。
- UI：选中文件后先调用 `dry_run` 解析，把可导入项追加为逐行任务（显示「正文 · N 字」、
  可展开编辑正文）；重复/失败项单独列出；用户确认后与手动行一起提交
  `POST /api/task/batch-create`。空标题行自动忽略，最终仍按标题去重。

## 7. API 与前端

| 端点 | 用途 |
|---|---|
| `POST /api/task/batch-create` | 批量创建任务（M1，支持逐行正文） |
| `POST /api/task/import-markdown` | 导入 .md/.markdown 文档为任务（M1，支持 dry_run） |
| `POST /api/project/task-sources/test` | 用草稿配置测试连通性/版本（不保存、不写任务） |
| `POST /api/project/task-sources/scopes` | 返回可选 board/list/project（草稿凭据） |
| `POST /api/project/task-sources/sync` | 手动同步；支持 `source_id`、`preview`（只预览不落盘）、`item_ids`（勾选导入） |

- 来源保存并入项目保存事务（`project.task_sources`）；测试/预览端点接受内存草稿，
  保存时才写入 SecretStore。
- 项目卡片按钮从「拉取 Issues」演进为「同步任务」下拉（Issues / 各面板 / 全部）；
  旧端点与旧按钮行为保留，避免破坏现有调用。
- 新分区与对话框需三语 i18n（`en.ts` / `zhTW.ts`，key 用简体中文原文），并同步
  `docs/api.md`、双语用户指南与 `config.example.yaml`。

### 7.1 前端信息架构（草案）

1. **项目设置 → 任务来源**：来源列表（名称/类型/启用状态/上次同步结果）→ 新增/编辑
   卡片：类型选择 → 凭据 →「测试连接」→ 选择面板/列表（下拉，来自 `scopes`）→
   过滤条件 → 自动拉取间隔 → 保存。
2. **项目卡片操作**：`新建任务` · `批量添加` · `同步任务`（下拉：`拉取 Issues` /
   `禅道 · 部门禅道` / `Azure DevOps · 研发项目` / `全部来源`）。
3. **同步结果**：先 `preview` 展示复选框列表（标题 / 外部状态 / 负责人 / 更新时间），
   支持全选、按来源过滤、勾选导入；导入后弹出 `导入 N，跳过 M，失败 K` 摘要，
   失败项可展开看逐条原因。
4. **移动端**：批量添加与来源编辑使用全屏 Sheet，操作条固定在顶部；同步预览列表
   虚拟滚动或分页（首版最多渲染 200 条）。

## 8. 安全与测试

安全：

- 凭据只进 SecretStore；`/api/state`、审计日志、错误信息一律脱敏（查询串/请求头里的
  token、PAT、账号密码不得进日志）。
- 出网白名单按来源主机自动派生；`base_url` 只允许 http(s)，拒绝带用户名的 URL。
- 导入正文沿用 Issues 的「来源横幅 + 20k 截断」；外部内容视为不可信输入，
  不自动执行其中的指令。
- 可选按来源把导入任务写成 `requires_human_approval: true`（执行前人工审批），
  给外部内容加一道人工确认；默认关闭，由用户在绑定来源时勾选。
- 同步/绑定操作写审计（来源 ID、导入/跳过数量，不记正文与凭据）。

测试：

- 单测：各平台响应夹具→统一模型、优先级/标签映射、HTML→MD、分页/限流、错误脱敏、
  配置往返、SecretStore 引用；
- 离线端到端：仿 `tests/e2e_issues.py` 起本地假 API（禅道 token/任务、ADO
  wiql/workitemsbatch），覆盖认证失败、空列表、增量去重、`done/` 去重、来源禁用；
- Web：保存来源后 `/api/state` 无明文、测试/预览/同步的项目隔离、批量创建部分成功与去重；
- 调度：到期拉取、失败退避、热重载、单来源失败不影响其他来源；
- 回归：现有 Issues 同步、项目保存、配置字节级往返全部跑绿。

## 9. 里程碑与工作量

| 阶段 | 内容 | 人日 |
|---|---|---|
| M1 ✅ 已实现（2026-12-12） | 批量添加 + Markdown 文档导入（API + 服务 + UI + 测试） | 2~3 |
| M2 | Task Source 抽象、配置/SecretStore/egress/调度改造、导入内核 | 3~4 |
| M3 | 禅道适配器 + 契约测试 | 2~3 |
| M4 | Azure DevOps 适配器 + HTML→MD + 契约测试 | 2.5~3 |
| M5 | 前端来源管理（绑定/测试/选面板/预览勾选/同步）+ 三语 i18n | 2.5~3 |
| M6 | 文档、示例配置、回归与安全复核 | 2 |
| M7 | **可选**：插件化任务源（SDK/manifest/加载/子进程协议/示例/文档） | 8~12 |
| **合计** | 单人顺序开发；M3~M4 可在 M2 后并行；M7 视第三方需求再排期 | **14~18 人日（不含 M7）** |

> 实施顺序：按「禅道 / Azure DevOps 优先」推进 **M2 → M3（禅道）→ M4（ADO）→ M5 → M6**。
> M1（批量添加）无外部依赖，可与 M2~M4 并行，或在两个适配器落地后补做，不阻塞主线。

## 10. 验收标准（Definition of Done）

- **M1 批量添加**
  - 200 行上限、单行 200 字、空行忽略、Markdown 列表符与行首优先级解析正确；
  - 既有任务 / 批内重复 / 归档（可选）按标题归一化跳过，`created/skipped/errors`
   逐行带行号；部分成功不回滚；
  - `dry_run` 预览不写盘；审计只记行数；
  - MD 导入：frontmatter title / 首个 H1 / 文件名回退正确，正文去除标题与
   保留系统节标记；单文件/总数/大小限制生效，重复与失败逐行可见。
  - 项目卡片入口 + 对话框在桌面/移动端可用，三语文案齐全。
- **M2 Task Source 内核**
  - `task_sources` 配置往返、SecretStore 引用、`/api/state` 零明文；
  - egress 自动加白；调度循环兼容旧 `repo.auto_pull_interval`；
  - 现有 Issues 同步、项目保存与配置字节级往返回归全绿。
- **M3~M4 适配器**
  - 每个适配器有离线契约测试（认证失败/空列表/分页/关闭项过滤/去重）；
  - 「测试连接」对版本/权限问题给出可操作提示；
  - 至少用一台真实实例完成一次端到端导入验收（禅道版本、ADO PAT/项目）。
- **M5 前端**
  - 绑定→测试→选面板→预览→勾选导入→结果摘要全流程可用；
  - 同步进行中/失败状态可见，单来源失败不影响其他来源；
  - 三语 i18n 与移动端布局通过验收。
- **M6 收口**
  - `docs/api.md`、双语用户指南、`config.example.yaml`、`tests/config_samples` 同步；
  - 全量测试套件通过；安全复核（凭据/日志/URL 脱敏、SSRF、注入面）完成。

## 11. 待确认决策

1. 禅道实际版本/部署：是否 18.x+ 且开启 REST API？自托管地址是否带子路径？
2. 是否需要把 Orcsy 任务状态/评论回写外部面板？（回写显著增加冲突处理成本）
3. 批量添加除「每行标题 + Markdown 列表」外，是否需要 CSV/Excel（含描述列）？
4. 新来源凭据使用系统凭据库是否可接受？现有 `repo` token 明文存储问题是否顺带迁移？
5. 项目卡片「拉取 Issues」是否合并为「同步任务」下拉？
6. 插件化是否纳入下一阶段（M7）？若纳入，第三方插件默认走子进程协议还是允许纯 Python 进程内加载？

## 12. 风险登记

| 风险 | 概率/影响 | 缓解 |
|---|---|---|
| 禅道版本差异（REST v1 不存在、子路径、企业版字段不同） | 高 / 高 | 「测试连接」探测版本并给明确提示；适配器契约测试 + 用户真实实例验收；旧版接口明确不支持 |
| ADO 正文/验收标准为 HTML，转换保真度不足 | 中 / 中 | `markdownify` + 兜底转换；保留原文链接；正文截断提示 |
| 外部内容提示注入（任务正文直接进 Agent） | 中 / 高 | 来源横幅标注；可选 `requires_human_approval`；不执行正文指令（仍以项目规则为准） |
| 轮询触发平台限流 | 中 / 低 | 间隔下限 60s、单次条数上限、429/Retry-After 退避 |
| 删除导入任务后被重新导入 | 高 / 低 | 与 Issues 行为一致并在文档说明；二期可加已导入索引 |
| 项目配置增长导致保存/示例不同步 | 中 / 中 | 配置往返测试 + `config.example.yaml` / samples / 文档纳入 DoD |

## 13. 插件化任务源（可行性评估，M7+/可选）

### 13.1 结论

**技术上可行，但不建议作为首批实现路径。** 推荐顺序：先用 M2~M4 的内置实现把
`TaskSourceProvider` 接口打磨稳定，再把同一接口外化为**版本化插件 SDK**；否则
在只有 2 个样本时冻结协议，容易被更多平台的认证/字段/分页差异打破。

### 13.2 关键约束

| 约束 | 说明 |
|---|---|
| 安装版是 PyInstaller onefile | [`orcsy.spec`](../orcsy.spec) 把解释器与依赖打进 `orcsy-web.exe`/`orcsy-tray.exe`；**用户 `pip install` 的包不会进入这个冻结环境**，不能靠 pip 直接生效 |
| 进程内加载只适合纯 Python | 把插件目录加入 `sys.path` 后，纯 Python 模块可导入；C 扩展（pyd/so）与未打包的第三方依赖不可用 |
| 依赖策略 | 插件要么 vendored 自己的依赖，要么只用 Orcsy 已内置的 `httpx`/`PyYAML`/stdlib；否则必须走子进程 |
| 安全边界 | 进程内插件 = 任意代码在 Orcsy 主进程执行，可绕过 egress/审批；子进程只能做到崩溃/依赖隔离，仍是同用户权限 |
| 动态 UI | 插件若不声明配置 schema（字段/密码/下拉/scope 列表），设置页无法渲染，只能 YAML 手配 |
| API 稳定性 | 0.x 阶段接口仍会变：插件必须带 `api_version`，加载时校验；1.0.0 后才能承诺兼容 |

现有可借鉴的先例是外部 Harness 注册表（[`config.py`](../orcsy/config.py) `harnesses`、
[`harness.py`](../orcsy/harness.py) 的 CLI/JSONL 契约）：同样的「注册表 + 进程边界」
思路可直接复用到任务源插件。

### 13.3 两种可行形态

**A. 纯 Python 插件目录（进程内）**

- 位置：`<数据目录>/plugins/<name>/`（与 `skills/` 同级，随数据目录迁移/备份）；
- 内容：`plugin.toml` + Python 包（可带纯 Python vendored 依赖）；
- Orcsy 启动/保存配置时扫描目录，按 `entry` 导入并注册到 provider 表；
- 优点：实现简单（约 3~5 人日），源码/Docker/Linux/Windows 安装版都能用；
- 缺点：无崩溃隔离、无安全隔离；依赖受限于宿主环境；版本冲突风险高。

**B. 子进程协议（推荐用于第三方插件）**

- 插件包提供 CLI 入口（`python -m orcsy_zentao`、独立 exe 或任意语言实现）；
- Orcsy 通过 stdin 传入请求 JSON（操作 + 配置 + 凭据引用解析结果），stdout 返回
  结果 JSON；操作集固定为 `describe / test / scopes / fetch`；
- 复用 Harness 的超时、进程树终止、输出上限与事件约定；凭据经 stdin 传递，
  避免进入命令行参数/进程列表；
- 优点：依赖与运行时隔离、崩溃不拖垮主进程、语言不限、Windows 安装版天然可用；
- 缺点：协议、超时、日志与错误映射需要额外设计（约 5~8 人日）。

建议：**内置 provider 与插件共用同一个抽象**；第三方插件默认走 B，A 作为
「受信任开发者模式」；两种形态的 manifest 与配置 schema 保持一致。

### 13.4 Manifest 草案

```toml
[plugin]
name = "orcsy-zentao"
version = "0.1.0"
api_version = "1"                 # Orcsy 插件 API 版本，加载时校验
kind = "task_source"              # 预留其它插件类型
entry = "orcsy_zentao.provider:Provider"        # A 模式（纯 Python）
command = ["python", "-m", "orcsy_zentao"]      # B 模式（子进程）
secret_fields = ["account", "password", "token"]
scopes = ["task", "story", "bug"]
config_schema = { type = "object", properties = { ... } }  # JSON Schema 子集
```

### 13.5 分发、校验与安全

- 分发：源码/Docker 可用 PyPI；安装版用 zip（含 `plugin.toml` + 包目录 + vendored
  依赖），提供 `orcsy plugin install <zip>` / `list` / `remove` / `validate` 子命令；
- 校验：加载前检查 manifest、`api_version`、入口可导入/命令可执行；同步前调用
  `test`；失败只禁用该插件，不影响 Orcsy 启动；
- 信任：第三方插件默认禁用，启用需明确确认并展示来源路径与 SHA256；可选签名
  （不承诺做插件市场）；插件调用写审计（名称/版本/操作/结果，不记凭据）；
- SDK：提供受限 HTTP 助手（统一走 egress 白名单、超时/重试/脱敏）与 SecretStore
  读取接口，引导插件不要直连网络；
- 兼容：插件声明 `api_version`；主程序只加载主版本匹配的插件，不匹配时给出
  升级提示而不是静默忽略。

### 13.6 工作量与顺序

- M7 插件框架（manifest/安装/校验/加载或子进程协议/SDK/样例插件/开发指南/
  契约测试）：**8~12 人日**；
- 动态表单（JSON Schema 子集 → 设置页渲染）：+3~4 人日；
- 签名/插件市场/自动更新：不承诺，按需求另立。

### 13.7 风险与建议

- **支持面扩大**：第三方插件的质量问题容易被当成 Orcsy 的问题；开发指南必须
  明确「插件由作者维护」，并提供契约测试与诊断命令。
- **过早抽象**：仅用 2 个内置实现冻结协议风险高；先内置、后开放，接口以
  `ExternalTask/Scope` 最小集为准。
- **安全**：进程内插件无法真正沙箱化；默认子进程 + 显式确认 + 审计，是更符合
  Orcsy「可信无人值守」定位的选择。



