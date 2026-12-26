# 批量添加与第三方 DevOps 任务面板接入设计

> 状态：**M1/M2/M3/M4/M5/M6 均已实现（2026-12-12 ~ 2026-12-16）：M2 内核、M3 禅道适配器（REST API v1；离线契约测试 + 临时 Docker 禅道 23.0 开源版真实实例验收通过：task/story/bug）、M4 Azure DevOps 适配器 + HTML→MD（离线契约测试 + 真实实例验收通过：eom-official/orcsy-test）、M5 前端来源管理（三语 + 移动端验收通过；2026-12-16 补禅道对象/scope 字段）、M6 文档/配置样本/全量回归/安全复核**｜2026-12-09
> 目标版本：0.45.0+
> 关联：[`task_batch.py`](../orcsy/tasks/batch.py)、[`issues.py`](../orcsy/integrations/issues.py)（现有仓库 Issues 导入）、
> [`scheduler.py`](../orcsy/runtime/scheduler.py)、[`task_service.py`](../orcsy/tasks/service.py)、
> [`secret_store.py`](../orcsy/security/secret_store.py)、[`egress.py`](../orcsy/security/egress.py)、
> [`design-credential-security.md`](design-credential-security.md)、[`design-egress.md`](design-egress.md)

## 1. 背景与目标

当前任务来源只有两种：看板/任务文件手写，或绑定单个远程仓库导入 open Issue
（[`issues.py`](../orcsy/integrations/issues.py)）。实际使用中还有两类需求：

1. 一次性把一批事项（Excel/文档里的清单、会议纪要列表）快速变成任务；
2. 团队已经在禅道 / Azure DevOps 的任务面板里维护工作项，希望 Orcsy
   直接读取面板列表与内容，而不是人工搬运。

本设计覆盖：

- **批量添加**：对话框逐行填写标题、选择优先级，一次创建多个任务（兼容纯文本/API 列表导入）；
- **外部任务源（Task Source）**：项目可绑定多个第三方面板，按需/定时拉取指定
  面板/列表中的未完成事项，生成标准 `tasks/*.md` 任务文件；
- 首批适配器：**Azure DevOps（Cloud / Server）** 与 **禅道（REST API v1，18.x+）** 均已实现
  （Azure DevOps 2026-12-16 用真实组织验收；禅道 2026-12-16 用临时 Docker 禅道 23.0 开源版验收，见 §5.1）。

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
| 平台认证/分页拉取/错误提示 | [`issues.py`](../orcsy/integrations/issues.py) | 抽成 provider 模式，保留现有实现不动 |
| 定时拉取循环 | [`scheduler.py`](../orcsy/runtime/scheduler.py) `_issues_loop` | 泛化为 `_task_source_loop`，兼容旧 `repo.auto_pull_interval` |
| 项目级绑定与三态保存 | [`config.py`](../orcsy/config/__init__.py) `repo`、[`web.py`](../orcsy/web/__init__.py) `_project_payload` | 新增 `task_sources` 列表字段，沿用「键缺失=保持原值」语义 |
| 凭据存储 | [`secret_store.py`](../orcsy/security/secret_store.py) | 新来源只存 `credential_ref`，不落明文 |
| 出网白名单 | [`egress.py`](../orcsy/security/egress.py) | 配置的 `base_url` 主机自动加白 |
| 任务创建/校验/ID | [`task_service.py`](../orcsy/tasks/service.py) `create_or_update_task` | 批量添加与导入统一复用 |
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
- **（2026-12-15 拍板）repo token 明文顺带迁移**：现有 `repo` 配置里的明文 token
  一并迁为 SecretStore 引用（并入 M2）；旧配置明文兼容读取、启动告警提示迁移。
- 出网白名单按每个来源的 `base_url` 派生，与 `repo` 同规则自动放行。
- 保存后沿用现有热重载约定：下一个任务边界/调度周期生效。
- `task_sources` 为可选字段，缺省空列表；在 `save_config`、`config.example.yaml`、
  `tests/config_samples` 中同步，保持配置字节级往返契约。

## 5. 平台适配器

> 下列接口按各平台官方 REST 文档设计；落地时以「测试连接」的版本探测与契约测试为准，
> 版本差异收敛在适配器内部。

### 5.1 禅道（REST API v1，18.x+）

> 状态：**已实现（2026-12-16）**，`orcsy/task_sources/zentao.py`（注册名 `zentao`，短键 `zt`）。
> 离线契约测试 `tests/test_zentao.py`（7 组：凭据与登录缓存 / 错误与版本提示 / 列执行与产品 /
> 任务拉取映射与单执行回落 / 需求 Bug 与产品推导 / 同步去重 / 凭据解析边界）。
> 真实实例端到端验收已通过（2026-12-16，在远程服务器起的临时 Docker `easysoft/zentao:23.0`
> 开源版：建项目/执行/任务/需求/Bug → `tools/zentao_acceptance.py` 分别跑 task 单执行项目、
> task 多执行 Sprint、story、bug 全链路：测试连接 → 列可选 → 预览 → 导入 → 重复跳过；
> 需求 verify 映射为「验收标准」章节；新装实例 `default->lang=''` 经请求头 `Accept-Language` 兼容）。

- 认证：优先填 Token（`at_` 开头直接放 `Token` 请求头；可用 `token:` 前缀强制当 Token）；
  否则凭据填 `账号:密码`，适配器调 `POST /api.php/v1/tokens`（account/password）换 Token，
  内存缓存 30 分钟、不落盘，401 时自动重登一次并重试；登录失败 400 给可操作提示。
  所有请求带 `Accept-Language` 头，规避新装实例默认语言为空时 API 加载语言包失败。
- 面板与 scope：
  - `task`（默认）：`scope: {execution_id: "4", object: task}`（`project_id` 可选）；
    `list_scopes` 返回所有可见项目的执行（`parent` 为项目名，id 为 execution id）。
    只填 `project_id` 时，若项目唯一执行则自动解析，多个执行则报错要求选择执行。
    单执行项目（`multiple=0`）的 `GET /executions/{id}/tasks` 在禅道 23.0 会返回其它执行
    的任务，适配器校验返回项的 `execution` 字段，不匹配时回落 `GET /tasks?search=1`
    并按 `execution` 过滤（真实实例已验证）。
  - `story` / `bug`：按产品拉取，`scope: {product_id: "1", object: story|bug}`；
    `list_scopes` 返回产品列表。未填 `product_id` 时可由 `execution_id` 的执行详情
    `products` 或 `project_id` 关联产品（`GET /products?project=`）推导唯一产品，
    多产品时报错要求指定 `product_id`。
- 拉取：`GET /api.php/v1/executions/{id}/tasks`、`GET /api.php/v1/products/{id}/stories`
  / `/bugs`，统一 `status=all` 分页（每页 100，最多 20 页、单次 200 条），客户端按状态
  白名单过滤：默认 task 只拉 `wait/doing`，story/bug 默认排除 `closed`；
  `filters.statuses` 可显式覆盖（大小写不敏感）；`filters.assigned_to` 支持账号/姓名
  与 `@Me`（按 `GET /api.php/v1/user` 解析当前账号）。
- 字段映射：标题取 `name`（任务）/`title`（需求、Bug，HTML 实体解码）；正文走内置
  HTML→MD（任务 `desc`、需求 `spec` + `verify` → 正文 + `## 验收标准` 节、Bug `steps`）；
  优先级 `pri` 1~4 → P1~P4（`mapping.priority` 可覆盖，缺省/非法回落 P2）；需求列表
  不含 spec/verify，逐条取 `GET /stories/{id}` 详情；`source_url` 分别为
  `{base}/index.php?m=task&f=view&taskID={id}`、`...m=story...storyID=`、`...m=bug...bugID=`；
  外部状态进 `external_status` 与来源行，负责人只进横幅（不映射角色）。
- 兼容与错误提示：仅 REST API v1（18.x+），不兼容旧版 `?m=task&f=json`；`base_url` 可带
  子路径，末尾 `/index.php` / `/api.php` 自动剥离；404 / 非 JSON 提示检查 `base_url` 与
  版本（≥18.x）；400 透传服务端 JSON `error` 短文本（`http_json` 统一增加 `error/message`
  提取，不泄露其它响应体）。
- API 细节备注：`projects` / `products` / `tasks` / `stories` / `bugs` 列表支持
  `limit/page/total` 分页；`/projects/{id}/executions` 的 `total` 可能为 null，按返回
  长度停止分页；单执行项目会列出与项目同名的伪执行，`list_scopes` 原样展示、拉取时按
  上述回落逻辑修正。
- 风险：自托管子路径、自签证书、开源版/企业版 API 差异；旧版接口明确不支持；已用
  23.0 开源版验证，其它版本仍需用户实例回归。

### 5.2 Azure DevOps（Cloud + Server）

> 状态：**已实现（2026-12-15）**，`orcsy/task_sources/azure_devops.py`（注册名 `azure_devops`，短键 `ado`）。
> 离线契约测试 `tests/test_azure_devops.py`（8 组：base_url 形态/测试连接/分页/映射/过滤转义/版本回退/同步去重/HTML→MD）。
> 真实实例端到端验收已通过（2026-12-16，Azure DevOps Services 组织 eom-official / 项目 orcsy-test，
> Scrum 流程含 Bug 类型：测试连接 → 列项目 → 预览 → 导入 3 条 → 重复跳过；标签 P0/P1 优先级、
> 验收标准与粗体 HTML 映射均正确）。

- 认证：PAT（Basic `":" + PAT`），需勾选 `Work Items: Read`；列项目另需 `Project and Team: Read`。
  （设计初期只写了 Work Items: Read；实现时确认列项目 `/_apis/projects` 还需 Project and Team: Read。）
- 面板：`GET /_apis/projects` 选项目；可按 Area Path / Iteration Path / Work Item Type 过滤。
- 拉取：WIQL `POST /{org}/{project}/_apis/wit/wiql` 取 ID（状态/类型白名单，`TOP 200`），
  再 `POST /_apis/wit/workitemsbatch` 批量取 `System.Title/Description/State/Tags/
  AssignedTo/WorkItemType`、`Microsoft.VSTS.Common.Priority/AcceptanceCriteria`。
- 映射：Description + AcceptanceCriteria 转 Markdown；Tags 按 `;` 拆；Priority 1~4 → P1~P4。
- 兼容：`dev.azure.com/{org}`、`{org}.visualstudio.com`、on-prem `https://server/tfs/Collection`；
  `api-version` 可配，默认 7.1，失败回退 6.0。
- 风险：HTML 保真度、WIQL 值拼接需白名单/转义、大字段截断、父子层级一期只写正文。

### 5.3 HTML → Markdown

> 实现（2026-12-15）：**改用标准库 `html.parser` 的内置转换器**（`orcsy/task_sources/html_md.py`），
> 未引入 markdownify——避免新增三个依赖（含 beautifulsoup4）与服务器 Docker 构建联网拉包的风险。
> 覆盖 ADO 富文本常见标签：段落/换行/标题/粗斜体/删除线/行内代码/代码块/链接/嵌套列表/
> 引用/分隔线/简单表格/图片；`script`/`style` 等不安全标签连同内容整体剥离；只放行
> http(s)/mailto 链接；解析异常退化为「剥标签 + 解实体」。后续若 HTML 保真度反馈不足再按需引入 markdownify。

## 6. 批量添加（M1）

> 状态：**已实现（2026-12-12）**。后端 `orcsy/tasks/batch.py`，API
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

**安全复核（2026-12-16，M6）**：

- 凭据面：`/api/state` 的 `task_sources[]` 经 `_task_sources_public` 剥离 `credential_ref`
  （只出 `credential_configured`）；`POST /api/project` 只接受明文 `credential`（保存时写入
  SecretStore）或留空沿用已存引用，**手填/指向别处秘密的 `credential_ref` 被拒绝**（防借引用
  外带）；错误/日志/审计均只见脱敏 URL 与数量，PAT 仅出现在 HTTP Basic 头。
- 注入面：WIQL 值统一单引号加倍转义并剥控制字符、结构固定；项目名进路径前 `quote(safe="")`；
  任务源 ID 正则白名单进文件名，`_slug` 清洗防路径穿越；`base_url` 拒绝 userinfo。
- 禅道补充（2026-12-16）：Token 只进 `Token` 请求头且仅内存缓存（不落盘），账号:密码只用于换 Token；请求头固定带 `Accept-Language`（不含凭据）；scope id 进 URL 路径前 `quote(safe="")`；错误只出现脱敏 URL 与服务端短文本；`desc` / `spec` / `verify` / `steps` 走 `html_md`（剥离 script/style 等）；单执行回落只在同权限任务列表中按 `execution` 字段过滤。
- 外部内容：`html_md` 剥离 `script`/`style`/`iframe` 等（连同内容），链接仅放行
  http(s)/mailto；**导入正文剥离保留的 `<!-- orcsy:... -->` 系统节标记**（与 M1 同款，
  防伪造审查/进度节）；正文截断 20k、标题 200；可选 `requires_human_approval`。
- 前端：外部标题/状态以文本插值渲染（无 v-html），XSS 面为零。
- SSRF：出网统一走 egress 白名单，来源 `base_url` 主机按「配置即允许」派生（与 repo 同规则，
  配置由管理员维护）。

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
| M2 ✅ 已实现（2026-12-15） | Task Source 抽象（`orcsy/task_sources/{base,importer}.py` + 注册表/清洗/同步入口）、配置节与字节级往返、SecretStore 凭据引用 + repo token 明文迁移、egress 派生、调度循环泛化、`/api/project/task-sources/{test,scopes,sync}`；内置适配器与内核解耦（后由 M3/M4 注册） | 3.5~4.5 |
| M3 ✅ 已实现（2026-12-16） | 禅道适配器 + 契约测试 + 真实实例验收（临时 Docker 禅道 23.0 开源版）；`zentao.py`、`tests/test_zentao.py`、`tools/zentao_acceptance.py` | 2~3 |
| M4 ✅ 已实现（2026-12-15） | Azure DevOps 适配器 + HTML→MD + 契约测试（先行）；`azure_devops.py`、`html_md.py` | 2.5~3 |
| M5 ✅ 已实现（2026-12-16） | 前端来源管理（绑定/测试/选面板/预览勾选/同步）+ 三语 i18n；项目设置「任务来源」区块（类型/凭据/测试连接/列出项目/过滤/拉取/启停/人工审批）、项目卡片「同步任务」下拉（拉取 Issues / 各来源 / 全部来源）、同步预览弹窗（复选框/全选/导入选中/结果摘要）、`/api/state` 暴露 `task_source_types`；已存来源测试/选面板按 source.id 回查已存凭据（无需重输 PAT） | 2.5~3 |
| M6 ✅ 已实现（2026-12-16） | 文档（`docs/api.md` 三端点、双语用户指南 §10.36 与官网同步、`config_samples/config-task-sources.yaml`）、全量回归、安全复核（见 §8） | 2 |
| M7 | **不纳入（2026-12-15 拍板）**：插件化任务源——先用真实适配器验证抽象；将来若做，默认子进程协议 | — |
| **合计** | 单人顺序开发：M2 → M4 → M5 → M6 | **10.5~12.5 人日（禅道另计）** |

> 实施顺序（2026-12-15 拍板）：**M2 → M4（Azure DevOps 先行）→ M5 → M6**；
> M3（禅道）最初因无真实实例暂缓，2026-12-16 用临时 Docker 禅道 23.0 开源版实例补做完成并验收。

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
- **M3~M4 适配器** ✅ 已实现（2026-12-16）
  - 每个适配器有离线契约测试（认证失败/空列表/分页/关闭项过滤/去重）；
  - 「测试连接」对版本/权限问题给出可操作提示；
  - 至少用一台真实实例完成一次端到端导入验收：Azure DevOps PAT/项目已用
    eom-official/orcsy-test 验收通过；禅道已用临时 Docker `easysoft/zentao:23.0` 开源版实例
    完成 task（单执行/多执行）/story/bug 全链路验收（`tools/zentao_acceptance.py`）。
- **M5 前端** ✅ 已实现（2026-12-16，本地临时服务 + 真实 ADO 测试组织浏览器实测通过）
  - 绑定→测试→选面板→预览→勾选导入→结果摘要全流程可用；
  - 同步进行中/失败状态可见，单来源失败不影响其他来源；
  - 三语 i18n 与移动端布局（390px 单列堆叠、无横向溢出）通过验收。
- **M6 收口** ✅ 已实现（2026-12-16）
  - `docs/api.md`、双语用户指南（§10.36 + 官网指南页同步）、`config.example.yaml`、`tests/config_samples`（新增 `config-task-sources.yaml`）同步；
  - 全量测试套件通过；安全复核（凭据/日志/URL 脱敏、SSRF、注入面）完成并记录在 §8（含两处加固）。

## 11. 待确认决策（已全部拍板，2026-12-15）

1. **禅道：无实例** → 适配顺序翻转，Azure DevOps 先行（原 M4 提前为首个适配器）；
   禅道适配器（原 M3）暂缓，待有真实实例再落地，§5.1 设计保留
   （2026-12-16 已用临时 Docker 禅道 23.0 开源版实例完成 M3 落地与验收）；
2. **回写：不做**——保持单向导入（与 Issues 语义一致）；回写需求真实出现时二期再评估；
3. **CSV/Excel：不做**——M1 的逐行标题 + MD 文档导入已覆盖含描述场景；
4. **凭据：双做**——新来源凭据全走 SecretStore；现有 `repo` token 明文顺带迁移
   （并入 M2，旧明文兼容读取并告警）；
5. **入口：合并**——项目卡片「拉取 Issues」并入「同步任务」下拉（旧端点与行为保留）；
6. **插件化（M7）：不纳入**——先用真实适配器验证 Task Source 抽象；将来若做，
   第三方插件默认走子进程协议（进程内加载纯 Python 插件 = 任意代码执行面，不做）。

## 12. 风险登记

| 风险 | 概率/影响 | 缓解 |
|---|---|---|
| 禅道版本差异（REST v1 不存在、子路径、企业版字段不同） | 高 / 高 | 「测试连接」探测版本并给明确提示；适配器契约测试 + 临时 Docker 禅道 23.0 真实实例验收；旧版接口明确不支持；其它版本待用户实例回归 |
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

现有可借鉴的先例是外部 Harness 注册表（[`config.py`](../orcsy/config/__init__.py) `harnesses`、
[`harness.py`](../orcsy/integrations/harness.py) 的 CLI/JSONL 契约）：同样的「注册表 + 进程边界」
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



