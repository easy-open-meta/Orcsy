# 更新日志（Changelog）

所有显著变更记录于此。版本号遵循语义化版本（0.x 阶段 minor=新功能批次，patch=修复）；
**1.0.0 起承诺向后兼容契约**：破坏配置/数据的变更必须升 major。条目按用户可感知
的维度归类（新增/修复/变更），工程细节见 `docs/` 设计文档与各版本路线图。

## [Unreleased]

## [0.44.1] — 2026-12-23

### 变更
- **模型推理档位改为严格按厂商模型列表回报显示**：设置页全局/角色预设/项目/成员/审查模型的档位选择不再按 GPT/Claude 模型名硬编码猜测，仅当厂商 `/models` 元数据明确回报 `reasoning_levels` / `supported_reasoning_levels`（含 `reasoning_efforts` 及常见嵌套形态）时显示；选项按厂商回报动态生成（如 minimal/low/medium/high/xhigh/max/ultra 等，不再写死三档）。拉取模型列表时把能力落盘到 `state/model_capabilities.json`，`/api/state` 仅下发当前配置引用到的模型能力，刷新/重启后仍可显示；厂商后续不再回报时自动收敛隐藏。OpenAI 兼容面配置后统一透传 `reasoning_effort`，Anthropic 映射 `thinking.budget_tokens` 预算比例（需开启思考）；无档位配置不注入字段。档位下拉为 none/off/disabled/auto/minimal/xhigh/max/ultra/persistent 补齐中/繁/英标签（未知厂商值仍原样显示）。`tests/test_model_tiers.py` 覆盖元数据解析、动态值校验、缓存落盘/范围过滤与载荷映射。

## [0.44.0] — 2026-12-23

### 新增
- **内置「系统架构师（`architect`）」角色与空项目冷启动编排**：`VALID_AGENT_ROLES` / `BUILT_IN_ROLES` 新增 `architect`（`produces_code=True`、默认 40 轮、职责模板 `orcsy/templates/roles/architect.md` 与独立提示词分支），负责从零项目的技术选型、`ARCHITECTURE.md`、`AGENT.md` 真实 Stack/Run/Test 命令、可运行后端/前端骨架、一个端到端示例功能与自动化测试；`orcsy/probe.py` 新增 `project_source_state` 确定性检测（忽略 tasks/、AGENT.md、README、ARCHITECTURE.md、node_modules 等，仅源码/构建清单算有源码），PM 任务提示词注入 `## Project Source State`（EMPTY/EXISTING）；PM 提示词新增空项目规则：EMPTY 且名册有 `role=architect` 成员时先用 `create_tasks` 拆出架构/脚手架子任务并让其余后端/前端/QA 子任务 `depends_on_refs` 依赖它（无架构师成员时退回普通拆单），空项目不再由 PM 抢先写 `ARCHITECTURE.md`；`create_tasks` 强制架构师子任务提供 ≥20 字完整需求/约束/验收描述，`report_bug` 不把普通缺陷派给架构师；新建项目默认小组名册包含 `architect`，设置页「补齐全部内置角色预设」扩为 8 个（新增 `architect_default`），看板角色下拉/图标/用量与看板显示映射及三语 i18n 同步，`api.ts` 角色类型补齐；配置示例与 `CONFIG_EXAMPLE` 同步注释，双语用户指南 §10.13、README、官网指南与路线图同步，`tests/test_architect_role.py` 覆盖角色注册/提示词/空项目检测/PM 任务提示/create_tasks/config 往返与 Web API。
- **Agent 实时行动轨迹（OBS-04）**：新增 `orcsy/activity.py` 进程内活动注册表（`ActivityRegistry`/`ActivityHandle`，按任务/审查/子代理区分，支持父子关联；每 Agent 保留最近 20 步、全局上限 200 Agent、完成后 5 秒 recent；目标与摘要经脱敏截断，不展示思考正文/完整工具输出），并在 LLM 循环（模型等待、工具开始/完成、护栏拦截、finish 重试/停止）、执行器（任务开始/结束、CI/质量门/安全审查/审查/提交/合入/落地/风险审批、工具审批等待）、独立审查 Agent、子代理扇出接入实时埋点（子代理生命周期同时写入 RunLog `subagent_started`/`subagent_finished`）；新增 `GET /api/activity`（鉴权同 `/api/state`，纯内存无磁盘 I/O，支持 `project`/`include_recent`/`max_steps`），看板 Dashboard 顶部新增「Agent 行动轨迹」面板（独立 2 秒轮询、页面隐藏暂停、失败退避、本地计时、展开最近步骤、子代理嵌套、审查 Agent 独立行、三语 i18n 与 390px 移动端适配）；每轮模型调用记录输入/输出 token 每秒吞吐（`input_tps`/`output_tps`，按整次请求耗时平均）与缓存命中率（`cached_tokens/prompt_tokens`），在 Agent 行展示最近一轮、展开最近步骤可逐轮查看；RunLog 保留历史回放，`runlog.enabled=false` 时实时面板仍可用。`tests/test_activity.py` 与 `tests/e2e_web.py` 覆盖。
- **外部知识引用（轻量引用注入，P1 首批）**：项目级 `knowledge_refs` 支持登记本地文件/目录（项目根内相对路径）与公网 http(s) URL；系统提示词只注入启用条目的轻量索引（ID/标题/描述/位置，任务与审查共用；动态尾部不破坏缓存前缀），Agent 需要时调用新增只读工具 `read_knowledge(id)` 按需读取全文（本地文件 20k 字符截断、目录有界列表、URL 经现有 egress 白名单与公网 SSRF 校验逐跳抓取并剥 HTML；结果按不可信外部内容处理并参与注入扫描）；看板项目设置新增「外部知识引用」可视化编辑区块与三语 i18n；`GET /api/state` 暴露 `knowledge_refs`，`POST /api/project` 支持缺键保持与显式清空，URL 主机自动派生进出网白名单；配置示例/样本、`docs/design-knowledge-references.md`、`docs/api.md`、双语用户指南 §10.37 与官网指南页同步，`tests/test_knowledge_refs.py` 覆盖校验、往返、提示词索引、工具沙箱/URL 安全、注册与 Web API。
- **Agent 任务评论工具 `post_task_comment`**：新增 Agent 可调用的任务评论区发言工具（`body` 非空、≤4000 字符；写入当前任务 `.comments/<任务ID>.jsonl` 的作者类型 `agent`/当前成员 ID 与显示名并带 `run_id`，不改变任务状态/代码/文件；已归档或 done/cancelled 任务拒绝；空正文/超长返回错误）。默认启用且可在工具开关中关闭，归入「任务管理与协议」工具分类；架构师固定要求评估提示同步改为先 `post_task_comment` 留言记录需求/风险/选项，再 `finish(action="blocked")` 等待人工评审；任务状态映射与行动轨迹新增 `post_task_comment` 语义/图标/三语标签，`tests/test_requirement_handoff.py` 覆盖写入/作者/不改变状态/参数守卫。

### 修复
- **真实 LLM 冷启动暴露的交接/环境问题**：① 派生任务（PM 拆分产生的子任务）执行与审查提示均新增 `## Original User Requirement (authoritative)`：沿 `parent_id` 追溯根任务（支持已归档 `done/` 与多层拆分），剥离执行进度/审查结果/安全审查/风险审批/Agent 结果等运行期段落并限长注入，冲突时以原始需求为准，避免 PM 改写子任务描述时丢失标准库/离线/QA 等用户约束。② PM 提示词与角色模板强化「约束原文继承」和「QA/测试/验证类原始需求必须拆分 QA 子任务」；`create_tasks` 增加确定性 QA 意图守卫（名册有 QA 角色且原始需求命中 QA/测试/验证/验收意图时，要求至少一个 qa 子任务或显式 `skip_qa_reason`，已有 open/in_progress QA 任务不重复要求），防止弱 PM 漏建 QA 任务。③ 架构师提示词与角色模板新增依赖/环境纪律：优先标准库与运行环境已有包、最小骨架不默认引入需额外安装的框架、环境探查仅限 1~2 轮且安装失败不得无限重试（回退标准库或 `finish(action="blocked")`）、第三方依赖写入 `requirements.txt` 并用同一解释器验证、禁止把机器绝对解释器路径写进 `AGENT.md`（环境差异记 `PROJECT_NOTES.md`）；同时要求架构师先评估原始需求中的固定要求（技术栈/版本/依赖与离线限制/安全合规/接口与数据），若发现矛盾、环境不可行或需要偏离/额外安装，不得静默绕过，须先调用 `post_task_comment` 把需求、风险与选项写入任务评论区，再停在 `finish(action="blocked", summary="Human approval needed: ...", notes="...")` 供人工评审并调整需求后再重新入队。④ Docker Runner 镜像安装 `pip`/`pip3`，`docker-compose.yml` 新增 `runner-pydeps` 持久卷挂载 `/opt/orcsy/pydeps`；App 通过 `ORCSY_RUNNER_PYDEPS` 向 Runner 子命令注入 `PIP_TARGET`/`PYTHONPATH`/`PIP_BREAK_SYSTEM_PACKAGES`，避免依赖落入临时 `/home/orcsy/.local` 或随容器重建丢失。新增 `tests/test_requirement_handoff.py` 覆盖原始需求提取/父链透传、执行与审查提示注入、提示词纪律、QA 守卫豁免、Agent 评论工具与 Runner 环境注入；提示词缓存版本更新为 `2026-12-23.v10`。

## [0.43.0] — 2026-12-18

### 新增
- **模型推理档位选择（reasoning_effort）**：设置页「大模型接入」及全局角色预设、项目专属模型、小组成员、审查模型配置均可选择推理档位（自动 / 低 / 中 / 高，仅对支持的厂商模型显示）。OpenAI 推理模型（gpt-5 / o1 / o3 / o4 等）映射为标准请求字段 `reasoning_effort`；Anthropic 映射为 `thinking.budget_tokens` 预算比例（低 25% / 中 50% / 高 75%，需开启「请求侧开启模型思考」，审查模型新增思考开关）；未知模型不注入字段，仍可用 `extra_body` 透传。留空继承上级/使用厂商默认；配置项进入 `config.yaml`、`/api/state`，AI 生成提交说明同样透传档位；`tests/test_model_tiers.py` 覆盖能力识别、载荷与保存往返。
- **CTX-03 任务进度状态外化**：新增 `orcsy/task_state.py`，将进度写入独立结构化 sidecar（`<tasks_dir>/.state/<任务ID>.json`，含 version/revision/created_at/updated_at/phase/summary/last_progress/completed/remaining/checkpoints，原子写 + 进程锁，checkpoint 上限 20）；每轮工具进度映射 phase 并与任务 Markdown 解耦，执行启动/恢复/收尾与进程中断恢复自动更新；新增只读工具 `read_task_state`，断点续跑或上下文压缩后按需读取紧凑 Externalized Progress State 摘要，不重复注入全部历史。
- **ORC-02 并行候选补丁与单写协调器**：新增 `orcsy/candidates.py`，并行工作树产出的 WIP 提交登记为候选（来源分支/基准与 HEAD SHA/改动文件/角色/并行波次），`MergeCoordinator` 复用 ProjectAgent 共享合并锁串行执行所有共享分支写入，并在合入前核对候选 task_id/branch/head 来源；合并/冲突/阻断/异常决策写入候选与 `.candidates/decisions.jsonl`（递增协调步骤、目标 HEAD 与原因），RunLog 记录 `candidate_created` / `merge_decision`，并行波次写 `parallel_group`。
- **OBS-02 模型路由能力检查**：新增 `orcsy/model_capabilities.py`，维护上下文窗口、最大输出、工具调用协议与输出稳定性标签；任务执行前按正文+项目指引估算上下文需求并检查工具/最小输出，能力不足直接拒绝并标记 `blocked + block_reason=capability_mismatch`（`block_notes` 给出原因），未知模型输出稳定性或文本工具协议显式降级记录但不静默换模型；路由决策落 `.routes/decisions.jsonl` 与 RunLog `model_route`，同一任务切换模型额外记录 `model_switch`（from/to model 与原因）。
- **项目小组支持手动加入后续新增的全局成员预设**：全局「多模型项目小组」预设池新增角色后不会自动改动已有项目的固定成员名单；项目设置「多模型 Agent 项目小组」名册新增 **「+ 从全局预设添加」** 下拉，可一键从全局预设池选择角色加入本项目小组成员（自动生成不冲突的成员 ID 并带出名称、角色、描述预设，其余模型/执行器/提示词可再按成员微调）；在成员卡切换全局预设时，原本空白的名称/描述与 `custom` 角色也会自动跟随预设填充；全局保存预设后看板立即刷新预设池，无需重载页面。成员卡支持点击标题或右侧「编辑/收起」折叠（同一时间只展开一名成员），新增成员后自动展开新卡片，减少名册区纵向占用。

### 修复
- **项目群聊任务面板文字/标签重叠**：任务面板根节点同时是固定高度的滚动 flex 列（`.tp` + `.pc-panel`），分组 `.tp-group` 之前允许收缩（默认 `flex-shrink:1` 且 `min-height:0`），任务分组变多时各组被压扁导致行内标签与标题互相遮挡；现分组 `flex: 0 0 auto` 不收缩，行固定最小高度/行高、标签不压缩、标题占满剩余宽度省略，面板按内容高度正常纵向滚动。
- **同类看门狗/状态漂移隐患补强**：① 看门狗读取任务文件遇到解析失败或瞬时半写（执行线程高频非原子重写任务文件）时跳过本轮，不再误判状态变化或文件移走而强制停止；② 看板任务服务禁止修改/删除/清空正在执行的任务（含批量删除逐条拒绝、清空整项目拒绝），要求先在项目卡片点「强制停止」，`adopt_comments` 同样补运行态守卫；③ 审查复用执行器已注册的任务停止信号，不再覆盖并在审查结束时提前注销，避免审查后的合并窗口脱离看门狗与强制停止控制；`tests/test_watchdog.py` / `tests/test_finish_retry.py` 补回归用例。
- **PM 拆分任务后被执行看门狗误杀为 cancelled**：`create_tasks` 在 `close_current=true` 时提前把原任务文件写成 `status: done`，但执行线程仍在运行；看门狗每 10 秒巡检发现「执行中任务状态非 in_progress」即判定状态漂移并强制停止，导致拆分成功的任务被记成 `cancelled`（备注误显示「已被用户在看板强制停止」），caresy 父任务因此被连续取消 4 次。现 `create_tasks` 只写拆分进度并提示 `finish(action="split")`，任务状态写回与归档统一由执行器在收到 finish 后完成；新增看门狗回归测试覆盖。
- **其他同类误 blocked 路径排查**：审查模型未给出有效结论（finish 参数重试耗尽 / 强制收尾 / 协议异常）由误判 `fail` 改为 `error` 保持待补审，不再触发无意义返工；Anthropic `529 overloaded` 与 Cloudflare `520`–`524` 纳入可重试 HTTP 状态（529 同时走限流降并发）；响应体解码错误（`httpx.DecodingError`）按网络传输故障重试；OpenAI / Anthropic 畸形响应（非对象 JSON、`message` / `content` / `tool_calls` 非对象、usage 非法字段）统一转为可重试响应异常或安全忽略，不再以未预期异常直接 blocked；新增 `tests/test_llm_response_retry.py`。
- **模型返回异常/ finish 参数不完整不再直接 blocked**：HTTP 成功但空内容、结构异常或非 JSON 响应时现在会原地重试 2 次（总计 3 次尝试）后仍失败才按 LLMError 兜底；模型调用 finish 缺少 summary/有效 action 或参数 JSON 被截断时，先作为可恢复工具错误回给模型要求补齐重试（累计 3 次，含强制收尾轮），仍不完整才转 blocked 并在备注写明缺失字段；`tests/test_finish_retry.py` 覆盖正常重试、截断 JSON、混合工具调用配对、收尾轮重试与响应异常重试。
- **归档列表只显示最后 30 个任务**：`/api/state` 的 `archived` 轻量元数据此前被硬截断为 `archived[-30:]`，导致 `done/` 目录超过 30 个任务文件时归档计数和列表都不完整（例如实际 44 个只显示 30 个）；现返回全部归档的轻量元数据（仍只含 id/标题/优先级/状态，不含正文），桌面与移动端 summary 均与 `done/*.md` 数量一致。
- **设置页刷新后丢失当前分区**：设置页左侧菜单选择分区（如「应用」）此前只改内存状态，刷新网页后会回到默认「大模型接入」；现分区选择写入 localStorage（`ta-settings-section`），刷新/重开页面保持上次停留的分区，URL 深链 `?section=` 仍优先生效。
- **非 Windows 开机自启动开关误导**：Linux / Docker 下打开「开机自启动」此前会提示「已开启」后立即回弹，后端仍返回 `enabled: true` / `设置未变化` 并留下误导日志；现 `app_autostart.supported=false` 时设置页开关直接禁用，标签与提示说明「仅 Windows 安装版支持；Linux 可用 systemd 服务，Docker 可用 restart 策略」，`POST /api/app-autostart` 在非 Windows 返回明确 400 错误，已开启状态按实际回读。
- **全局角色预设按钮间距**：设置页「多模型项目小组」里「补齐全部内置角色预设」与「+ 新建角色预设」收拢为右侧并排按钮组（8px 间距），不再被 `space-between` 分散到说明文案与右侧边界之间。

### 变更
- **归档/待办长列表分页与聊天任务面板懒加载**：看板页与项目页的「已归档」列表改为每页 10 条（仅渲染当前页 + 页码按钮，仍从新到旧）；主任务列表维持每页 10 条分页；项目群聊右上角「任务」面板的各分组（待办 / 执行中 / 受阻 / 已取消 / 已归档）默认只渲染前 8 条，提供「加载更多（还有 N 条）」按 8 条追加与「收起」复位，避免任务多时一次性铺开全部行。
- **依赖图（DAG）连线与布局优化**：节点仍按最长路径分层，但层内改为按依赖重心排序（多轮上下扫描）减少交叉；跨层长边在中间层占用空位，路径穿过空槽不再压过节点卡片；同节点多条出入边自动分散到节点底边/顶边端口，连线改为自上而下平滑贝塞尔曲线且箭头与目标状态同色；悬停节点高亮直达依赖边并弱化其余节点/连线，节点尺寸略微加高以容纳两行文字。
- **发往模型的内置提示词与工具定义统一改为英文**：系统提示词（工作方式/结束协议、资源约定、外部内容安全、执行环境、项目架构与经验记忆维护约定、子代理指引、人工审批提示）、项目小组角色职责补充、独立审查 Agent 系统/任务提示词、返工与审查申诉模板、子代理与评论区 @ 成员提示词、任务/外部 Harness 提示词、上下文压缩摘要提示、循环护栏与外部内容安全声明、文本工具协议及全部工具 schema 描述改为英文，减少中英混排导致的指令歧义与 token 消耗；用户任务正文、项目文档、工具返回的原始内容/命令输出保持原语言。提示词缓存版本更新为 `2026-12-16.v5`。
- **汇率设置页同步显示最近一次自动获取汇率**：`usd_to_cny_source=auto` 时，自动获取成功（或从缓存恢复）后把内存中的 `usd_to_cny` 回退/显示值同步为最近一次成功汇率（4 位小数），设置页数值框与「当前生效汇率」保持一致，不再同时显示默认 7.2 与 6.7061；点「立即更新」后前端草稿同步刷新；手动模式与从未成功获取时不改写；同时修复汇率模块收到整个 `AppConfig` 时无法识别 manual 来源的问题。

## [0.42.1] — 2026-12-16

### 修复
- **GitHub 安全扫描告警收口**：升级构建期 `vue-tsc` 到 3.4.1（改用 `picomatch`，移除受影响的传递依赖 `minimatch@9.0.9`）；CORS 响应头对请求 `Origin` 与配置 `cors_origins` 统一剥离 CR/LF 防响应头注入；出网白名单对 GitHub 更新源改用 hostname 精确匹配；禅道 Token 缓存键、API Key 审计标签与并发池键改用 PBKDF2 派生（不再对敏感值直接单次 SHA-256）；Provider 网络错误不再把带 `appsecret`/`access_token` 的完整 URL 写入异常信息；新密码写入路径统一走显式 PBKDF2 哈希函数；i18n 辅助脚本补齐反斜杠转义；修正测试中的 ReDoS 正则与 URL 子串断言。

## [0.42.0] — 2026-12-16

### 新增
- **禅道任务源适配器（M3）**：新增 `orcsy/task_sources/zentao.py`（注册名 `zentao`、短键 `zt`），仅用禅道 REST API v1（18.x+，不兼容旧版 `?m=task&f=json`）：凭据可填 API Token（`at_` 开头直接放 `Token` 头，或 `token:` 前缀）或 `账号:密码`（调 `POST /api.php/v1/tokens` 换 Token，内存缓存 30 分钟、不落盘，401 自动重登一次）；所有请求带 `Accept-Language` 兼容新装实例默认语言为空的场景。`task` 对象按执行拉取（`scope: {execution_id, object: task}`；`list_scopes` 列全部项目的执行，parent 为项目名；单执行项目 `/executions/{id}/tasks` 返回错执行时校验 `execution` 字段并回落 `/tasks?search=1` 过滤）；`story` / `bug` 按产品拉取（`scope: {product_id, object: story|bug}`；缺省可由执行详情或项目关联产品推导唯一产品，多产品报错要求指定）。默认 task 只拉 `wait/doing`、story/bug 默认排除 `closed`，支持 `filters.statuses` 与 `filters.assigned_to`（账号/姓名/`@Me`）；需求列表逐条取详情，`spec` + `verify` 转 Markdown 并把 verify 单列 `## 验收标准`，任务 `desc`、Bug `steps` 走内置 HTML→MD；优先级 `pri` 1~4 → P1~P4（`mapping.priority` 可覆盖）；`base_url` 支持子路径并自动剥离末尾 `/index.php`、`/api.php`，404 / 非 JSON 给出 18.x+ 与 base_url 提示。内核 `http_json` 的 4xx 错误消息会附上服务端 JSON `error/message` 短文本。看板任务来源表单补禅道对象选择（任务/需求/Bug）、执行/产品 scope 下拉与三语文案（47 键基础上新增 11 键，含繁中补全）。新增离线契约测试 `tests/test_zentao.py`（7 组）与真实实例验收脚本 `tools/zentao_acceptance.py`；已用临时 Docker `easysoft/zentao:23.0` 开源版实例跑通 task（单执行/多执行）/story/bug 全链路导入与去重验收（2026-12-16）。
- **任务源收口（M6）**：`docs/api.md` 补 `/api/project/task-sources/{test,scopes,sync}` 三端点与 `task_sources` 变更语义（键缺失保持原值、`[]` 清空、凭据引用不回传）；双语用户指南新增 §10.36「第三方任务源（Azure DevOps 等）」并同步官网指南页；`tests/config_samples/config-task-sources.yaml` 配置样本（配置往返测试覆盖）。安全复核并加固两处：外部导入正文剥离保留的 `<!-- orcsy:... -->` 系统节标记（防伪造审查/进度节）；`POST /api/project` 的 `task_sources[].credential_ref` 只允许系统生成，调用方手填或指向别处秘密的引用被拒绝（只能提交明文 `credential` 或留空沿用已存引用）。
- **任务源前端管理（M5）**：项目设置新增「任务来源（第三方面板）」区块——来源列表（新增/删除/启用开关）、类型下拉（取自 `/api/state` 的已注册适配器 `task_source_types`）、面板地址、凭据（密码框，已配置显示占位「已配置（留空保持原值）」）、「测试连接」（显示成功信息或可操作错误）、「列出项目」（填 scope 项目下拉）、状态/类型白名单、区域路径、迭代路径、负责人（`@Me` 支持）、自动拉取间隔、单次上限、API 版本、导入任务需人工审批开关；已保存来源的测试/选面板由后端按 source.id 回查已存凭据引用，无需重新输入 PAT；保存随项目保存事务写入 SecretStore，凭据留空沿用已存引用；新建项目先保存后在「设置」里配置。项目卡片「拉取 Issues」按钮升级为「同步任务」下拉（拉取 Issues / 各已配置来源 / 全部来源），看板与项目两视图同款；单个来源打开同步预览弹窗（复选框列表、全选/取消全选、已导入默认不勾选、全选计数、导入选中，结果摘要「导入 N，跳过 M，失败 K」与行级错误），「全部来源」逐个同步并汇总提示。三语文案（47 键）与 390px 移动端布局实测通过。
- **Azure DevOps 任务源适配器（M4）**：新增 `orcsy/task_sources/azure_devops.py`——用个人访问令牌（PAT，Basic 认证）连接 Azure DevOps Cloud（`dev.azure.com/{org}`、`{org}.visualstudio.com`）与 on-prem（`https://server/tfs/Collection`）：`test` 测试连接（401/403/404 给可操作提示）、`list_scopes` 列项目（continuationToken 分页）、`fetch` 用 WIQL 按状态/类型/Area/Iteration/负责人过滤取 ID（单值过滤条件单引号加倍转义、控制字符清洗、`@Me` 宏），再用 `workitemsbatch` 分批取字段（单次最多 200 条），默认排除 Closed/Done/Removed 关闭项；标题/描述/验收标准映射为任务（描述与验收标准经 HTML→Markdown，验收标准单列 `## 验收标准`），标签按 `;` 拆分，优先级标签 P0~P4 优先、否则 ADO Priority 1~4 → P1~P4（可用 `mapping.priority` 覆盖），`api-version` 缺省 7.1、失败自动回退 6.0（`options.api_version` 可配）。新增内置 HTML→Markdown 转换器 `orcsy/task_sources/html_md.py`（标准库实现，零新增依赖；`script`/`style`/`iframe` 等连同内容剥离，只放行 http(s)/mailto 链接，覆盖段落/标题/粗斜体/行内代码/代码块/嵌套列表/引用/表格/图片）。内核补充：`SourceError` 带 HTTP 状态码、`http_json` 可选返回响应头、`mapping.priority` 与 `options` 配置清洗。离线契约测试 `tests/test_azure_devops.py` 8 组通过；并已用真实 Azure DevOps 实例完成端到端验收（2026-12-16，组织 eom-official / 项目 orcsy-test：测试连接 → 列项目 → 预览 → 导入 3 条 → 重复跳过，标签优先级 / 验收标准 / 粗体 HTML 映射正确）。
- **第三方任务源内核（Task Source，M2）**：新增 `orcsy/` 下的 `task_sources/` 包（`base.py` 定义 `ExternalTask` / `Scope` / `Provider` 协议与统一的出网校验、回环免代理、传输抖动重试、错误脱敏 HTTP 助手；`importer.py` 把外部任务落成 `tasks/*.md`，stem 去重复用 Issues 规则并包含 `done/` 归档、来源横幅与 20k 截断、可选 `requires_human_approval`；包入口提供适配器注册表、配置清洗与统一同步入口）。项目配置新增可选 `task_sources` 列表（来源 id 创建后不可变并进任务文件名；`base_url` 只收 http(s) 且不得带用户名密码；凭据只存 SecretStore 引用，看板保存时入凭据库，`/api/state` 只出「已配置」标记与掩码），加载即清洗、保存字节级往返；出网白名单按各来源 `base_url` 自动派生；任务源定时同步并入现有 Issue 拉取循环（禁用/仅手动的来源跳过，连续失败按 1×→2×→4× 退避、上限 1 小时，成功复位）。新增端点 `POST /api/project/task-sources/test`（草稿配置测试连通性）、`/scopes`（列出可选面板/列表）、`/sync`（手动同步，支持 `preview` 只预览与 `item_ids` 勾选导入）。（M2 阶段内置适配器为空；Azure DevOps 与禅道适配器分别由后续 M4 / M3 实现并注册。）
- **现有仓库 token 自动迁入系统凭据库**：启动迁移现在会一并处理项目 `repo` 绑定里的明文 token——写入 SecretStore 后 `config.yaml` 只保留 `token_ref` 引用；Issue 拉取时按引用运行时解析，不回写配置。已有引用但残留明文（手改配置）时以明文为当前值写回引用并清除明文；无凭据库时跳过，行为不变。
- **评测起步模板与多次运行指引（ECO-03）**：看板「评测」页新增「复制起步模板」按钮（`GET /api/eval/template`），一键复制内置 `templates/eval.yaml` 起步清单（2 个填好示例 + 8 个占位槽，附 blind/heldout 语义、`tuning_used` 红线与「10 个黄金样例即可起步」口径的注释），保存为项目根目录的 `eval.yaml` 即可开改；评测页提示与双语用户指南同步补充「同一清单至少完整执行 2 次再下结论，一过一败按失败处理」的多次运行规则；随附模板进入自检（防清单格式漂移），官网指南页已同步更新。
- **预算硬闸支持美元单价**：`budget.prices` 里每个模型可以选币种——按美元计价的外国模型在单价后标 `currency: usd`（缺省仍为人民币，旧配置无需修改），并新增可调的美元→人民币汇率 `budget.usd_to_cny`（缺省 7.2）。美元单价按汇率折算成人民币后计入单任务成本上限与项目当日台账，国内外模型可以混用、共用同一个以人民币计的上限；同时另记一笔原生美元小计，设置页「各项目今日用量」与用量页会显示「≈ ¥X · 其中美元原价 $Y」，超限提示里也带上美元原价，方便对账。汇率是闸门用的估算口径，实际结算价以厂商账单为准。看板「设置 → 预算与成本」的单价表每行新增币种下拉，并新增汇率来源选择、手动汇率与「立即更新」。
- **美元汇率自动更新**：新增 `budget.usd_to_cny_source`（缺省 `auto`；`manual` 则只用手动值）。自动模式下每天取一次汇率：主源中国货币网（中国外汇交易中心）人民币汇率中间价，主源不可用时改用备用源 jsDelivr 上的 currency-api。24 小时内直接用缓存，过期后重新获取；获取失败先用上次成功的值，从未成功过才回退手动 `usd_to_cny`；失败后 1 小时内不重试。缓存落 `state/exchange_rate.json` 跨重启保留；出网白名单自动放行两个来源主机。应用启动后台预取一次，看板可「立即更新」（`POST /api/budget/exchange-rate/refresh`）。只有标了美元币种的单价才会触发汇率获取——人民币单价不碰汇率。

### 修复
- **设置页保存预算时丢失缓存单价**：看板保存「预算与成本」时，后端只保留了输入/输出两个单价，此前配置的缓存单价会被悄悄丢弃并回落成输入价；现在输入、输出、缓存三项单价连同币种一并保留。

## [0.41.0] — 2026-12-14

### 修复
- **审查模型与成员任务模型撞名时审查被静默跳过**：此前模型互斥校验（R4）只比对项目级生效任务模型，小组成员经「全局 → 项目 → 预设 → 成员」继承链得到的模型与审查模型同名时，配置保存全部通过、运行期跳过该成员审查且只写 warning 日志，表现为「审查没生效」。现保存期四个入口（项目保存、全局 review 节、全局 llm 节、agent_profiles 预设节）一律拒绝并点名冲突成员；手改 `config.yaml` 的成员级撞名加载时只告警不拒启（避免旧配置升级后起不来），启动日志 error + 看板项目卡片审查块 warning 同步点名；运行期守卫行为不变（仍为最后兜底，绝不执行同模型审查）。
- **非 Windows 平台不导入依赖 `ctypes.wintypes` 的沙箱模块**：SEC-06 收尾新增的跨平台导入点（配置校验 `network_allow`、看板注入沙箱台账目录）在 Linux 上会 ImportError 导致加载配置/启动看板失败；现已改为按平台跳过，非 Windows 上 `network_allow` 只做基础非空校验，`/api/exec-sandbox/cleanup` 返回明确提示而非 500。
- **LSP 版本探测把报错当版本**：`gopls --version` / `go --version` 这类不支持的参数形式，其报错输出会被当成版本号写进矩阵；现只采信**退出码 0** 的输出，并依次尝试 `--version` / `version` / `-version` / `-v`。

### 新增
- **Windows 原生本地沙箱（SEC-06）**：Windows 原生且未配置 Runner 时，Agent `run_command` 用 AppContainer SID（默认）或低权限本地用户（每次运行重置随机密码，不落盘）启动；项目目录授予 Modify，工具链目录/`grant_paths` 授予 Read+Execute；用户凭据库与 `%LOCALAPPDATA%` 未授权不可读；Job Object 绑定并终止进程树（可配单进程内存/活动进程上限）；临时输出在 `%PUBLIC%\OrcsySandbox` 并自动清理。网络三档：`off`（默认无网络）/ `full`（完全放行）/ `allowlist`（域名/端口经 WFP 过滤，条目 `host[:port]` 支持域名/IP/CIDR，域名由宿主启动时解析一次，动态会话自动回收）。看板「高级执行」可配置并有「清理沙箱痕迹」一键回收 ACL/临时目录/AppContainer profile/本地用户（跨重启 ACL 台账）。需要 `SeAssignPrimaryTokenPrivilege`（通常管理员），不可用时 fail closed，绝不回退同用户；本机组策略未授予该特权时可改用 `localuser` 模式（走 `CreateProcessWithLogonW`，免特权）。WFP 的 GUID、结构体布局已与 microsoft/windows-rs 官方常量逐一核对，权重编码与 `ALE_USER_ID` 值类型经真机实测修正。
- **看板 Windows 沙箱配置块补外发**：此前 `exec_sandbox.windows` 未随 `/api/state` 外发，设置页草稿永远回退默认（enabled=false），任意保存都会把已开启的沙箱静默关掉；现已完整外发并回填。
- **LSP 运行时版本矩阵（SEC-05 收尾）**：新增 `LSP_RUNTIME_MATRIX`，逐语言声明 language server 二进制、运行时前置条件与安装指引（server 名取自 multilspy 各实现实际启动的二进制）；`lsp_runtime_matrix()` 只读探测 server/运行时是否就绪与版本（`shutil.which` + 版本子命令 3s 超时，不启动任何 server）。LSP 启动失败报错现在附带「矩阵检测缺失项 + 安装指引」，不再只说「请确认已安装」；新增只读端点 `GET /api/lsp/matrix`（按需，不进 `/api/state` 以免 5s 轮询反复探测），响应带 `runner_configured`/`context` 标注探测上下文——配置了 Runner 时 server 实际在 Runner 容器内启动，App 侧结果可能与之不一致。

## [0.40.1] — 2026-12-13

### 修复
- **技术栈探测支持嵌套仓库/单仓多项目**：新建项目时自动探测不再只看根目录，会继续扫描 `frontend/`、`backend/`、`packages/*` 等嵌套子目录（最多 3 层、12 个项目目录，跳过 `node_modules`/`dist`/`tasks`/隐藏目录与符号链接）；Stack / Run / Test 按 `目录: 内容` 合并，根目录有 manifest 时也一并保留。无 manifest 时仍留空，不瞎猜。
- **技术栈探测扩展语言覆盖**：新增 Ruby（Gemfile/Rakefile，识别 Rails/Sinatra/Hanami/Grape）、Dart/Flutter（`pubspec.yaml`）、Swift/Xcode（`Package.swift`/`*.xcodeproj`/Podfile）、Scala（sbt/Mill）与 Elixir（Mix/Phoenix）；Java/Gradle 与 Maven 现在区分 Kotlin、Android、Spring Boot，并补上对应的 run/test 命令。Flutter 的 `android/`/`ios/` 等生成目录与 Gradle 的 `app/` 模块不会重复计入技术栈。

## [0.40.0] — 2026-12-12

### 新增
- **批量添加任务（任务源 M1）**：项目卡片新增「批量添加」，对话框逐行填写任务标题并选择优先级，点「+ 添加一行」继续加行，一次最多创建 200 个任务（单行 ≤200 字，超长逐行报错）。标题归一化后与现有任务及批内重复去重（可勾选包含已归档）；点「批量添加」后逐行返回 `created/skipped/errors`，单行失败不影响其他行。新增 `POST /api/task/batch-create`（`items: [{title, priority, description?}]`，兼容 `text` 每行一个标题/行首 `[P1]` 的脚本导入），审计只记行数与开关、不记标题/正文。
- **Markdown 文档一键导入（任务源 M1）**：批量添加对话框新增「导入 MD 文档」，一次可选单个或多个 `.md` / `.markdown`；标题优先取 frontmatter `title`，其次首个一级标题（ATX/Setext），否则用文件名，其余内容写入任务正文；frontmatter `priority` 合法时生效，代码围栏内的 `#` 不误判。导入后可在行内预览/修改正文，重复与失败文档单独列出。新增 `POST /api/task/import-markdown`（`dry_run` 只解析预览），单文档 ≤200 KB、单批 ≤50 个且总大小 ≤400 KB；正文清理保留的 `<!-- orcsy:... -->` 系统节标记；审计只记文档数与开关，不记文件名/标题/正文。
- **安全审查保留量与默认门禁策略调优**：新增 `review.max_issues`（1~500，默认 100）与 `review.security_fail_on`（`major` 默认 / `blocker`），设置页「任务审查」卡片可直接调整。任务正文与返工输入只保留严重度优先的有限问题条数（单条 message 1200 字符、纯文本兜底 4000 字符），超出部分在摘要注明「另有 N 条未列出」，未列出的问题仍计入 verdict 与汇总计数；质量门/安全审查单次最多保留 200 条证据，避免大仓库密钥扫描把证据文件撑爆。`security_fail_on=major`（默认）表示密钥泄露与依赖 CVE 都阻断，`blocker` 表示仅高置信密钥阻断、CVE 只留提示；该阈值独立于项目 `quality_gate.fail_on`，关闭或放宽质量门不会静默放宽安全门。
- **审查证据契约（防挑刺）**：AI 审查的 blocker/major 必须附 `criterion`（违反的验收标准）与 `evidence`（代码路径/复现命令输出/测试失败），或可选的 `repro_command`；缺失时由系统自动降级为提示（`review.require_evidence` 默认开），不再仅凭模型一句结论阻断合入。任务正文每条审查意见附 `[id:xxxxxxxx]`，`review.json` 完整记录 `verified/verification/criterion/evidence/repro_*/rebuttal/disposition`（修复未核实问题统计恒为 0 的问题）。
- **执行 Agent 审查申诉 + 审查复核**：返工轮可在 `finish.review_disputes` 中按 issue_id 提交理由/证据/反证命令；executor 写入「## 审查申诉」节并随审查提示词提交复核。审查模型必须撤回申诉成立的问题，或填写 `rebuttal` 说明不成立；只重复原结论、无 rebuttal 的申诉项自动降级。人工已驳回/撤回的问题按 `file+line+severity` 指纹跨轮过滤。
- **人工逐条接受/驳回审查意见**：看板运行详情新增审查问题列表（证据、复现命令、裁决状态）与「接受/驳回」按钮；`POST /api/task/review/disposition` 写回 `review.json`、追加 `review_issue_disposition` 事件、审计 `task.review_disposition` 与任务进度。驳回理由必填、仅看板登录会话、执行中任务拒绝；全部阻断项驳回后显示「重新入队（应用驳回）」，不自动重跑。指标新增真实 accepted/rejected/withdrawn/pending 与 `human_rejection_rate`。
- **返工验证与复现门禁**：`review.require_rework_verification`（默认开）要求返工轮 `finish(completed)` 前必须运行 test/build/lint/typecheck 并成功（`review_no_tests` 任务豁免，设置页可关）；`review.verify_repro`（默认开）对审查提供的 `repro_command` 由系统复跑，退出码 0（未复现）降级、非 0 记录复现、超时/被拒绝保留原严重度。只允许命令白名单内的验证类命令。

### 变更
- **安全审查独立成节**：安全审查结论写入「## 安全审查结果」，不再覆盖「## 审查结果」；该节纳入任务指纹的系统节白名单，重跑/补审不会因系统追加内容触发 `stale_lease`。安全审查通过摘要（含密钥扫描/CVE 状态）作为机器证据传给 AI 审查提示词，AI 审查不再重复报告密钥/CVE 类硬性问题，聚焦认证、授权、注入与数据流等语义风险。

### 修复
- **手动停止任务可视化重新入队**：任务行与只读任务详情对「已取消 / 受阻 / 已完成」显示「重新入队」，不再需要手改任务文件 `status: open`；执行中任务仍须先「强制停止」，待审批任务仍须在详情同意/拒绝。重新入队时清除上一轮 `finished_at` 并写入 `requeue_seq` 插队戳，避免旧结束时间污染等待/端到端口径。

## [0.39.0] — 2026-12-12

### 新增
- **任务事务的进程/端口清理与人工回滚（SEC-01 收尾）**：事务启用时记录任务启动的 `run_command` 进程组、`dev_server_*` 服务、浏览器、外部 Harness 与 Runner 内命令；任务成功收口或自动回滚时终止这些进程并校验端口释放（POSIX 进程组 `killpg`，Windows `taskkill /T`，后者 best effort）。`transaction.json` 新增 work_root/branch/isolation/run_id/进程/端口/计数等字段，并在任务开始时写 `running` 初稿，进程崩溃后仍可定位。看板任务弹窗的「运行记录」新增事务状态、基线、隔离级别与「回滚到此事务基线」按钮；新增 `GET /api/task/transaction` 预览与 `POST /api/task/rollback`（仅看板登录会话，API Key 拒绝；执行中/已回滚/worktree 已清理时明确拒绝），人工回滚写审计与 `transaction_manual_rollback` 事件。修复回滚失败仍删除 worktree/分支的 bug，并新增 `transaction_skipped` 跳过原因留痕。强隔离仍复用 Runner 容器 / `command_prefix`，本轮不新增每任务容器/命名空间。

### 变更
- **Harness M3 收尾（Linux 真机 + 异常路径）**：Ubuntu 24.04.5 上 Claude Code 2.1.220 与 Codex CLI 0.166.0 通过完整 `TaskExecutor` 任务（真实改码 + 单测，146.7s / 25.4s），由 Orcsy 重算 diff 后合入。系统验收四类边界：停止 8s 内 `cancelled` 且无残留进程；异常退出 0.8~7.3s `error`（Claude 换不存在模型、Codex 用非法参数）；未登录 2.7s / 14.2s `error`；断网由 Harness 150s 超时终止、无假完成。Claude adapter 新增 `--claude-home`（与 Codex `--codex-home` 对称，隔离凭据目录）；两个 adapter 在 CLI 无结构化结果时把 stderr 关键错误行回填摘要，未登录/网络/参数原因可直接显示。新增 `tests/test_harness_adapters.py`、`tools/harness/m3_acceptance.py`（`--cli` / `--only` 可复跑），`tests/test_harness.py` 增加敏感环境变量不继承与停止后孙进程回收断言。
- **成员级外部 Harness 选择（Harness M2 收口）**：项目小组成员可在看板「项目小组」名册中单独选择编码执行器与已注册 Harness（留空继承项目，显式空串清除覆盖）；`/api/state` 回显成员级配置与最终生效执行器，保存项目时未携带这些键的旧调用方保持原值。项目不是 Git 仓库、含嵌套仓库（gitlink）、未启用每任务 worktree 隔离、未注册 Harness 或角色不产出代码时，看板禁用 external 并显示原因；后端预检仍 fail closed。
- **Harness 注册表可视化编辑**：设置页「外部 Harness 注册表」新增可视化表单（名称、可执行文件绝对路径、每行一个 argv、输入/输出方式、超时、模型身份、用量上报），支持添加/删除与前置校验；保留「JSON 编辑」高级模式，两者可互相切换，保存后立即生效。「检测本机 CLI」可自动探测 Claude Code / Codex（npm 包装/原生 exe、版本、默认模型）并填入模块化 adapter 预设；检测到多个 CLI 时弹出多选（默认全选）。每条 Harness 默认折叠，点击标题展开编辑（手动新增时自动展开），避免多行表单拉高页面。
- **Harness M3 首验（Claude Code / Windows）**：新增 `tools/harness/claude_code_adapter.py` 协议桥（实现位于 `orcsy/harness_adapters/claude_code.py`），把 Claude Code `-p --output-format json` 映射为 Orcsy 终结事件（含 usage），并支持 `--allowed-tools` 放行命令执行。Windows 真机完成真实工作树任务（除零修复 + 单测），Claude 自行执行 `python -m unittest -q` 并回报 3 项通过；Orcsy 重算 diff 并安全合入。安装版通过 `orcsy-web.exe harness-adapter claude-code` 内部子命令运行协议桥（不依赖外部 Python），并修复 frozen 子进程 stdout 代码页导致的中文摘要乱码。Linux 验收已于 2026-12-12 完成（见上条）。
- **Codex CLI 具名 adapter（M3）**：新增 `orcsy/harness_adapters/codex.py`，把 `codex exec --json` 的 thread/turn/item 事件映射为 Orcsy 终结事件（含 usage），默认 `--approve-for-me`（workspace-write + 自动审批，Windows 可用）；检测本机 CLI 现在同时识别 Codex。Windows 真机完成真实工作树任务（除零修复 + 单测，Codex 自行执行 `python -m unittest -q` 3 项通过），源码编排 115.2s、安装版 176.5s；安装版通过 `orcsy-web.exe harness-adapter codex` 运行。

### 修复
- **Python 严格语法门禁**：`pyrightconfig.json` 覆盖 `orcsy/`、`tests/`、`tools/`，把「可能未绑定变量 / 未定义变量 / self·cls 参数」提升为 error；修复 40 处 `sys.stdout.reconfigure` 的 `TextIO` 类型访问、`resp`/`persisted`/`gl` 等 27 处可能未绑定，以及 `AppConfig` 未导入、`_Ctx` 内部方法签名等问题。`npx pyright@1.1.390` 现为 0 errors；`.vscode/settings.json` 同步启用相同诊断，`CONTRIBUTING.md` 增加检查命令。
- **示例配置与内置模板不同步**：`config.example.yaml` 的成员级执行器说明已更新，但 `orcsy init` 内置的 `CONFIG_EXAMPLE` 仍是旧注释，导致 `test_config_example` 回归失败；两处已同步。

## [0.38.0] — 2026-12-10

### 新增
- **外部告警（邮件 / Webhook）**：任务完成/受阻、审查退回/审查异常、待审批、项目熔断与预算暂停可按规则推送到邮箱或 Webhook。支持事件级开关与通道选择、冷却时间与重复提醒次数、全局限流、SMTP / Webhook 两种通道、SecretStore 凭据引用、出网白名单与发送审计；设置页新增「告警通知」分区，可分别发送测试并查看最近发送记录。默认关闭，告警失败不影响任务执行。
- **分层循环防护**：按「同参数调用 / 同结果重复 / 窗口内重复 / 轮询类工具」分层计数并设置阈值，连续无进展时先注入警告、再强制收尾，避免模型反复重读同一批文件或空转；轮询类调试工具单独豁免，不误伤正常的等待与拉取日志。
- **任务看门狗与执行状态保护**：执行中的任务禁止在看板直接改状态，保证「强制停止」入口始终可用；任务文件被删除、归档或被外部改走状态时，看门狗自动中止仍挂起的执行线程，调度器随即恢复，避免僵尸执行与重复认领。
- **跨平台命令引导与终端噪声清理**：系统提示词按实际执行环境注入 Windows/Linux、可用 shell、路径分隔符与 argv 规则；明确 `run_command` 为 `shell=False`，`&&`/`|`/`>` 等独立 shell 运算符直接提示拆分，命令不存在时提示用 `where`/`Get-Command` 或 `which` 确认，避免 AI 在 Windows PowerShell/cmd 与 Unix sh/bash 之间反复盲试。Docker Runner 模式按 Runner 容器（默认 Linux）引导。命令输出新增 ANSI 颜色码、NUL、零宽字符清理，减少控制字符被抄进源码。
- **命令执行 Runner（Docker Compose 默认）**：`docker compose up -d` 用同一镜像启动 `orcsy`（App）与 `orcsy-runner`（命令执行）两个容器。Runner 只挂 `/projects`，不挂载 App 的 `/data`，Agent 的 `run_command` 通过共享 Unix socket 在 Runner 内执行，因此读不到 `config.yaml` / API Key；Runner 不可用时 fail closed，不回退本地执行。单条 `docker run` 保持旧本地模式；`ORCSY_RUNNER_SOCKET` 可显式接入外部 Runner。`orcsy-runner` 提供 `orcsy runner` 子命令，cwd 限制在 `--root` 内，支持超时、强制停止与进程树终止。当前阶段覆盖 `run_command`；`dev_server_start` 与外部 Harness 仍在 App 内执行。现有单容器用户复用原 `/data` 与 `/projects` 挂载，切换到 Compose 即可，不需要重建数据。
- **合入前质量门（P0 阶段②）**：项目配置新增 `ci`（默认关闭）与 `quality_gate`（默认关闭）。`ci` 在任务 worktree 的**已提交成果**上按序执行 lint / 类型 / 构建 / 测试，必需步骤失败会跳过 AI 审查并复用返工闭环（正文写入「## CI 门禁结果」），可选步骤失败只告警；`quality_gate` 是 VAL-01 确定性检查：幻觉依赖（pyproject/requirements/package.json 中不存在的导入）、未处理异步（Python `create_task` / 单行 `fetch`）、重复代码块与 Python 复杂度跳变，输出可复现 PASS/FAIL，重要问题同样阻断并写入「## 质量门结果」。命令为 argv 数组、不经 shell，加载期与运行期都受命令白名单约束；看板「项目设置」提供可视化编辑器（CI 步骤 / 质量门开关 / 阻断级别 / 排除 glob）。`quality_gate` 在未开启自动提交的工作区模式同样生效（用 `git status` 取未提交变更、以 `HEAD` 为基线），不再因“无提交基线”静默跳过；同时内置**离线密钥扫描**：对所有文本类变更文件按高置信格式规则（OpenAI/Anthropic/AWS/GitHub/GitLab/Google/Slack/JWT/PEM/Bearer/URL token/连接串密码）检出明文凭据并阻断，证据只记录类别、行号与最多 4 字符预览，不写入完整密钥；扫描独立于 `masking.enabled`，可用 `quality_gate.exclude` 排除误报。
- **结构化 AI 审核**：审查问题按「重要（blocker/major）/ 小（minor）/ 改动前已存在（`pre_existing`）」三分类；存在未处置重要问题时确定性强制不通过；返工轮逐条核对上轮问题、已解决不重复提出；审查提示词附带 CI / 质量门结果作为机器证据。
- **评测看板入口（ECO-01/02）**：顶部新增「评测」页：选择项目与项目内 `eval.yaml`，预览清单（基线/任务数/blind/heldout），后台执行验收并生成报告；结果展示成功率、盲测/留出分组与逐任务证据，可下载报告 JSON 或导出含清单/schema/策略/提示词/轨迹/校验和的工件包 zip。验收命令受项目命令白名单约束，清单路径限制在项目目录内；作业在内存中运行，重启后需重新生成。
- **任务级事务沙盒（SEC-01 首版）**：新增全局 `transactional_sandbox`（默认关闭，仅 worktree 模式）。任务取消或执行异常时可按配置回滚 worktree 文件（`git reset --hard` + `git clean`，保留 `tasks/` 与 `AGENT.md`）、记录本次启动的临时服务；审查/CI/质量门失败默认保留成果供返工。事务 ID、回滚原因、恢复/删除文件数、服务数与失败原因写入 RunLog（`transaction_*` 事件）与 `transaction.json`；回滚失败保留现场并标记 `transaction_rollback_failed`。设置页「高级执行」新增开关与回滚触发条件。
- **审查发现核实（VAL-02 首版）**：AI 审查的结构化问题写入任务正文前，核对文件是否存在、路径是否越界、行号是否在文件范围内；未能核实的问题标注「未核实：原因」并保留展示，但不参与「结论通过但仍有重要问题」的强制不通过守卫，避免模型幻觉位置卡死任务。核实结果随 `review.json` 留档；人工采纳率/误报率已纳入 OBS-01 `review_issues` 指标。
- **可选 LSP 语义层（multilspy）**：新增 `lsp` 配置（默认关闭）与 `orcsy/lsp.py`；`code_map` 支持 `definition/references/document_symbols/workspace_symbols`，Python 开箱使用 `jedi-language-server`，其他语言需安装对应 server。LSP 失败/未启用时回退现有代码图谱。Docker 部署下 App 只做代理，server 实际在 `orcsy-runner` 内启动，Runner 只挂 `/projects`，不接触 `/data`；未配置 Runner 的本地模式仍为 App 内启动且默认关闭。
- **代码图谱 v2（CTX-01 增强）**：新增 Go/Rust/C#/Java/Kotlin、C/C++/Objective-C、PHP、Ruby、Swift、Scala、Dart、Lua、Perl、Elixir、F#、R、Groovy 等语言路径索引与基础符号抽取，并补齐 Kotlin `fun` 方法与顶层函数；`CodeSymbol.scope`，`code_map` 支持 `Server.Start` 类方法查询；新增本地导入依赖图与 `kind=imports|dependents`；支持按文件 mtime/size 的磁盘增量缓存（`<配置目录>/state/code_graph/`），未变化文件不重解析；项目级 `code_graph` 部分覆盖全局配置。
- **提示词跨项目共享前缀（CTX-02 增强）**：通用输出/结束协议移到提示词最前，`# 角色` 之后的项目名、AGENT.md、工作环境才项目专属；不同项目可复用 `# 角色` 之前的前缀。`prompt_cache_info()` 新增 `shared_prefix_chars/hash`；新增固定基准测试，验证 500 行指南下稳定前缀占比 ≥95%（实测 96.68%）。
- **重规划历史看板（ORC-01 增强）**：新增 `GET /api/replan` 返回计划快照、失败/重规划次数、触发记录与计划任务；项目卡片新增「重规划历史」弹窗；项目级 `replan` 可部分覆盖全局次数/耗时倍数。
- **指标口径 v2（OBS-01 增强）**：任务新增 `created_at`/`finished_at`（终态写入、重新入队清除）与可选 `manual_revision_minutes`；指标新增等待时间、人工修订时间、可验收补丁数与审查问题采纳/误报率（VAL-02），单位合格补丁成本改用「done 且有 commit 或审查 pass/skipped」口径。
- **模型单价表支持缓存单价**：`budget.prices` 新增可选 `cache`（元/百万 tokens，缺省按 prompt 单价兼容旧配置）；预算硬闸与 OBS-01 成本指标按「未缓存输入 × 输入价 + 缓存输入 × 缓存价 + 输出 × 输出价」计算。设置页单价表改为「模型下拉选择 + 输入/输出/缓存」三列。
- **安全审查补强**：项目 `quality_gate.cve_mode` 支持 off/auto/online/offline，offline 读取项目内 CVE 快照、online/auto 调 OSV，未执行时显式 `not_run`；`review.security_enabled` 默认开启，AI 审查前先跑确定性密钥扫描 + 可选 CVE（不额外调用模型）；`GET /api/runs/detail` 新增 `agent` 参数按 actor/agent_name/role 过滤消息级事件。
- **通用 Harness M0/M1（P1）**：新增 `orcsy/harness.py`，定义本机外部编码 CLI 的启动与 JSONL 结果契约——绝对可执行路径 + argv 数组、`shell=False`、最小环境变量、stdin/prompt_file 输入、恰好一个终结事件、超时/停止终止整个进程树、单行 64KB/总量 8MB/500 事件上限，诊断与事件字段统一脱敏；`preflight_harness` 在无 worktree 隔离、硬预算无可信用量、审查模型身份不可验证时 fail closed。新增顶层 `harnesses` 注册表与项目/成员 `runner: builtin|external`、`harness` 配置；`TaskExecutor` external 分支执行外部 CLI，但只采信 Orcsy 重新计算的工作区改动，继续走既有审查/提交/落地链路；claims 指纹包含 Harness 名称与配置摘要（builtin 指纹不变）。项目设置新增「编码执行器」选择；设置页新增「外部 Harness 注册表」JSON 编辑器（保存前校验，失败不写配置）；中英文使用说明已补。`tests/test_harness.py` 与 `tests/test_harness_executor.py` 覆盖契约、配置往返与假 CLI 端到端。M2 的成员级看板/注册表编辑与 M3 真实 Claude Code 验收待排期。
- **安全审查证据与完成证据（P1）**：质量门结果新增 `checks` 显式状态——`secret_scan` 通过/失败，`dependency_cve` 在未配置联网审计时固定标记「未执行」并说明原因（不把「没报错」当「CVE 已通过」），审查提示词同步显示。任务完成时自动汇总「[完成证据]」写入结果备注：验证类命令（test/typecheck/lint/build）的退出码、截图数量、CI/质量门结论；无证据时明确写「未采集到」。证据同时写入 RunLog `completion_evidence` 事件与 `meta.json.evidence`，单任务验证条数封顶 20，只存类别/退出码/工具名，不存命令参数。
- **操作级风险分级（SEC-02）**：全局 `operation_policy`（默认关闭）把工具调用/命令分为只读、测试、本地写入、提交、合并、部署六档，按 `allow / ask / deny` 决策；`deny` 优先于任何 allow，内置高危命令（`rm -rf /`、`mkfs*`、`shutdown*` 等）始终拒绝；`commit/merge` 默认走看板审批、`deploy` 默认拒绝，`full_access` 也不绕过 deny。风险档与决策写入 RunLog（`operation_risk` 事件）；看板「权限模式与环境」可逐档编辑并维护额外拒绝 glob。
- **最小权限执行层（SEC-03）**：全局 `exec_sandbox`（默认关闭）为 Agent `run_command` 净化敏感环境变量（KEY/TOKEN/SECRET/PASSWORD/CREDENTIAL/AUTH），可配置例外 `env_allow`；支持 `command_prefix` 套外部沙箱（如 bwrap/firejail）提供网络/文件隔离。净化与前缀使用写入 RunLog（`security_event`）。系统必需变量与显式 `env.vars` 保留；Windows 未配置前缀时仅做环境净化，不宣称完全沙箱；看板「权限模式与环境 → 高级执行」可开关并配置保留变量/命令前缀。
- **代码图谱（CTX-01）**：全局 `code_graph`（默认关闭）建立文件/符号/导入索引，Agent 新增 `code_map` 工具先查符号或路径锁定候选文件，再读取正文；Python（AST）与 JS/TS/Vue（正则）符号，跳过依赖/构建目录与二进制，带文件数/大小上限与截断标记。查询写 RunLog `code_search`；未启用时工具不进入 Agent 工具集。看板「权限模式与环境 → 高级执行」可开关并调整索引上限。
- **稳定前缀与 KV Cache 计量（CTX-02）**：系统提示词把 `ARCHITECTURE.md` / `PROJECT_NOTES.md` 动态记忆移到尾部，稳定内容前置；新增 `prompt_cache` 事件记录前缀版本/长度/哈希。LLM 用量统一解析 OpenAI `cached_tokens` / Anthropic `cache_read_input_tokens` 与 `cache_creation_input_tokens`，写入 `model_call` 事件和用量台账（total/项目/角色/成员/逐日聚合）；旧记录无字段按 0 兼容。
- **动态重规划（ORC-01）**：全局 `replan`（默认关闭）在 PM 拆单时记录 `tasks/.plans/<parent>.json` 计划快照；任务最终受阻时按「显式计划失效标记 / 连续两个子任务同类型失败 / 耗时超预估倍数」触发。触发后创建 PM 重规划任务、把依赖失败任务的下游任务置为 `blocked + replan_pending` 阻止级联，每个计划最多重规划 N 次（默认 2），历史与 RunLog `replan_trigger` 可追溯。单个任务失败且无下游时不触发。`create_tasks` 新增可选 `estimate_minutes`；看板「权限模式与环境 → 高级执行」可开关并调整重规划次数/耗时倍数。
- **成本/质量/返工闭环指标（OBS-01）**：新增 `GET /api/metrics`（需登录，`?project=&days=1~180&compare=1`），从 RunLog、用量台账与任务快照聚合吞吐、取消率、审查返工率、P95 执行时长、单位合格补丁成本与缓存命中率；`compare=1` 对比上一窗口，吞吐上升但返工/取消恶化时返回「非有效扩容」警告。响应含版本与口径定义，可作为 JSON 报告导出；未配单价的模型成本按 0 计。用量页新增「闭环指标」卡片：7/14/30/90 天切换、吞吐/取消率/返工率/P95/单位成本/缓存命中六项指标与「非有效扩容」警告；新增逐日趋势图（完成/审查返工双柱，悬停显示取消数与成本）。
- **盲测评测资产与工件导出（ECO-01/02）**：新增 `orcsy eval --manifest eval.yaml --out report.json [--export bundle/]`。清单冻结任务集、基线 commit、验收 argv、blind/heldout 划分与人工耗时；`heldout + tuning_used` 拒绝加载。报告按「任务完成 + 验收全部通过 + 审查非 fail」计算成功率，含分组、人工修订/等待时间与口径定义。工件包导出清单、报告、工具 schema、策略快照、提示词模板、运行轨迹（脱敏）与 SHA-256 校验和。
- **latest/stable 更新通道（阶段④）**：设置页「应用」新增更新通道（默认 `latest`，兼容旧配置）。`latest` 取版本号最高的 Release；`stable` 取说明标注「发布通道：stable」的最新 Release，无标记时明确报错而不是回退未标记版本。在线检查改为拉取 Release 列表（Gitee/GitHub），附件选择、架构匹配与 SHA256 校验不变；手动导入本地安装包仍可升/降级，不受通道限制。`build/release.py` 新增 `--channel stable` 与 `--promote`（只改说明标记，不重新构建/上传）。
- **设置页功能搜索**：设置页顶部新增铺满整行的搜索框，支持按分区/开关/字段名称搜索（如 API Key、预算、日志、沙箱、429），选中后自动跳转对应分区、按需切到对应工具 Tab，并高亮目标控件约 2.6 秒。
- **凭据迁移 OS 凭据库（SEC-04）**：新增 `secret_store`，优先使用 Windows Credential Manager / macOS Keychain / Linux Secret Service；headless/Docker 无凭据库时降级为 0600 `secrets.json`，也可用 `ORCSY_SECRET_BACKEND=env` 只读注入。全局 `llm`、`review.llm`、项目 `llm`/`review_llm`、Agent 预设与项目小组成员 Key 在启动时自动迁移：`config.yaml` 只保留 `api_key_ref`，看板保存新 Key 直接写凭据库；`/api/state` 新增后端状态，设置页显示当前是 OS 凭据库还是文件降级。迁移不覆盖原配置，ref 无法解析时 fail closed。
- **Runner/LSP 健康与回收（SEC-05）**：`/api/state` 新增 15s 缓存的 `runner_health`（不可用不阻塞 5s 轮询），设置页「高级执行」显示命令/LSP Runner 状态；Runner 内 LSP 查询串行化，避免同一 language server 并发查询与关闭竞态，30 分钟空闲自动关闭残留会话。

### 变更
- **安全架构文档与路线图重排**：新增 `docs/design-credential-security.md`，明确 OS 凭据库（静态保护）与单个共享 Runner（执行隔离）不可互相替代；路线图新增 SEC-04 凭据库、SEC-05 Runner/LSP 硬化、SEC-06 Windows 本地沙箱、LSP 运行时按需下载，并重排 P0/P1/P2。
- 运行台账新增 `ci.json` / `quality.json` 工件与 `ci_*` / `quality_*` 事件；任务正文新增「## CI 门禁结果」「## 质量门结果」系统节（随任务归档）；`finish.issues` 新增可选 `pre_existing` 字段。以上均为向后兼容的增量扩展，未配置门禁的项目行为不变。

- **看板去掉内部需求编号**：设置页与项目弹窗不再显示 `SEC-02` / `SEC-03` / `CTX-01` / `ORC-01` / `VAL-01` 等内部编号，只保留用户可读的功能名称；文档与源码注释中的编号保留，便于需求追溯。
- **无文件改动的完成语义放宽**：任何角色（含后端/前端等代码角色）执行冒烟、巡检、只读核对类任务时，`finish(action="completed")` 且 `files_changed` 为空即按只读/验证任务直接 `done`，不再因 worktree 无改动误判 `blocked`。若 Agent 声明了 `files_changed` 但 worktree 实际无改动，仍判 `blocked`，保留对自相矛盾“假完成”的拦截。
### 修复
- **嵌套仓库生成提交说明漏掉后端改动**：AI 生成 Commit Message 时，子仓库此前只用 `git diff` 读取未暂存改动——已 `git add` 的改动、未跟踪新文件内容、以及「子仓库已单独提交、父仓库指针待更新」的改动全都不可见，常只生成前端说明。现在改为读取 `git diff HEAD`（含暂存）、补充未跟踪新文件内容预览，并为指针待更新的子仓库附上 `旧指针..HEAD` 的提交标题与 numstat；文件清单统一标注仓库前缀（如 `backend/src/...`）。人工把关页的嵌套文件 diff 预览、丢弃与排除也改为按仓库分组传参，避免预览为空、排除失效；AI 生成提交说明时同样跳过页面已勾选的排除文件，不把不提交的临时产物写进说明。
- **审查任务收敛与任务正文保护**：结果节改为带起止标记（HTML 注释），替换时只删标记块；旧格式结果节只消费连续列表/表格块，不再把「结果节到下一个标题」之间的任务正文（含 PM 创建任务的标题/审查范围）一起吃掉。PM 拆单给 QA/UI/安全审计角色时必须写 `description`（审查范围/验收标准，否则 `create_tasks` 拒绝）。只读验证角色（QA/UI/安全）只有 minor 问题时 Bug 照常登记但任务直接完成，仅 blocker/major 才 `wait_retest`，避免大项目陷入无限回归。
- **QA 回归轮数支持不设上限**：项目小组的 `max_qa_rounds` 接受 `-1`（不设上限），正数上限由 1~10 放宽到 1~100；看板输入框与提示同步，调高或设为 `-1` 时自动重新入队此前因轮次超限受阻的任务。大项目或 UI 视觉审查需要多轮回归时，不再被 10 轮硬熔断。
- **配置热重载补强（保存即生效，无需重启）**：看板保存设置/项目配置后，正在执行的任务不打断，配置在**下一个任务边界**生效——调度器在同一周期内重建 Agent 并续跑，不再等下一轮调度与最长 300 秒间隔；`QA 最大回归轮数`、审查轮数等收尾判定值在判定时读取最新配置；调高 QA 上限会自动重新入队此前因 `QA 联调回归已达上限` 受阻的任务（含旧版本未写 `block_reason` 的历史任务）；日志文件路径保存后立即切换文件 handler。修复重建期间再次保存导致新配置被吞（代际保护）、重建异常杀死调度线程、以及 web 侧 Agent 构建遗漏操作策略/执行沙箱配置的问题。看板 host/port 与直接手改 `config.yaml` 仍需重启。
- **补审审查根误用不存在的 worktree**：含嵌套仓库（gitlink）的项目会回退主工作区执行，但审查 error 后的补审仍固定在 `.worktree-arranger` 下审查，工具全体报「目录不存在」，模型空转 20+ 轮后把环境故障误判成审查不通过、任务被 blocked。补审现按任务实际执行模式选择审查根（隔离 worktree / 项目主目录），审查根不存在时前置快速失败（`verdict=error`，保持待审、不启动模型），并在审查提示词中加入环境故障止损：最多再试 2 个路径，`finish(action="cannot_do")` 映射为 error 而非 fail，不触发返工。
- **注入防护误伤**：`exfiltrate_secret` 不再把 HTTP 方法 `POST` 与 JSON 字段 `Password` 的组合判成外传指令，外传规则要求「动词 + 凭据 + 外部目的地址」三要素（回环地址除外）；注入话术分硬/软两档，只有「忽略既有指令 / 索要系统提示词 / 角色覆盖」直接对模型下指令的话术才阻止高影响操作，提到运行命令或密钥只标注不可信并记入运行台账。修复 `session_read` 读取含 `POST /api/... Password` 的联调共享键后，QA 的 `run_command` / `http_request` / `dev_server_start` / 浏览器工具被整轮封锁、任务只能 `blocked` 的问题。
- **API Key 输入框空值时不再显示眼睛图标**：大模型接入、任务审查、模型项目小组及项目模型绑定（含小组成员）的密钥输入框改为仅在已有输入时提供显示/隐藏切换；留空保持原密钥时不再出现无意义的眼睛按钮。
- **升级失败弹窗误报（首次打开看板提示「升级过程中出现非预期异常」）**：升级结果标记原先固定放在共享 `%TEMP%\orcsy-update-result.json`，测试/其它 Orcsy 实例写入的失败标记会在 30 分钟内被真实安装版消费，弹出并不存在的升级失败。现在结果标记只绑定到当前实例配置目录 `state/orcsy-update-result.json`，并在 `run_local_install` 开始时写入一次性的 `state/orcsy-update-intent.json`：结果必须携带相同随机 `install_id` 且 `app_dir` 匹配才会被启动消费，没有 intent、ID 不一致或安装目录不一致的标记只清理、不弹窗。新版不再读取或兼容共享 `%TEMP%` 的旧标记（无配置的测试/CLI 使用进程私有临时目录）；回归测试也已隔离并清理。实际升级未执行时不会再误报。
- **非看板页面超大屏右侧空缺**：设置、技能、用量页移除 `max-width` 限制，桌面端占满可用宽度；小屏/中屏断点与原布局不变。

- **工作区模式质量门被静默跳过**：默认不自动提交时任务在项目工作区运行，`quality_gate` 因“无提交基线”直接跳过，开关看似打开却不生效。现改用 `git status` 收集未提交/未跟踪变更、以 `HEAD` 为基线执行规则，失败正常阻断并转返工；非 git 项目仍明确记录跳过原因。
- **受阻原因以 `[` 开头时损坏任务文件**：`block_notes` 等 frontmatter 字段直接拼接 YAML，值含 `[PLAN_INVALID]`、冒号或 `#` 时解析失败（任务被标成“缺少 title”），并连带阻断重规划触发。现统一用安全标量写入（必要时双引号转义），解析往返测试覆盖。
- **动态重规划 RunLog 事件丢失**：`replan_trigger` 在 run 结束、recorder 关闭后才触发，原实现无法写入。现任务结果携带 `run_id`，`RunStore.append_event` 支持向已结束 run 追加事件并同步 `meta.event_count`；真实触发链路已实测可见。
- **Docker 构建可能复用旧源码**：`uv sync --no-editable` 在版本号未变时不重装项目包，镜像可能保留旧 `orcsy`。Dockerfile 增加 `--reinstall-package orcsy`，保证源码层变化一定进入镜像。

## [0.37.0] — 2026-12-03

### 新增
- **任务评论区与 `@` 成员征求意见**：每个任务一条持久化评论线程（人类 / Agent / 系统均可发言，随任务归档）。
  评论里 `@` 项目小组成员（单 Agent 模式下为「项目 Agent」）会触发一次**只读**的独立运行，成员查看任务与讨论后把意见回帖；意见仅为建议，不改变任务状态。中文后可直接接 `@`，无需空格。
- **任务审批门（执行前人工把关）**：任务可标注 `requires_human_approval: true`，或打开全局开关 `task_approval.enabled`（默认关）。需要审批的任务在领取前挂起为 `awaiting_approval`——不建 worktree、不消耗 token——直到在看板同意或拒绝（意见必填）。
  任务标注优先于全局开关；同意只放行**一次**执行，返工 / 重新入队 / 同意后编辑任务都会重新审批；超时可配置为转受阻 / 视为拒绝 / 仅提醒。
- 设置页「调度与看板」新增「任务审批门」卡片；任务弹窗新增审批三态选项与评论区（`@` 补全、回复、审批操作）；顶栏「待审批」面板新增任务审批分区。
- PM 拆单工具 `create_tasks` 支持逐个子任务标注 `requires_human_approval`。
- 评论区新增「采纳到正文」：把评论一键追加进任务正文「补充需求」节——评论区是讨论与依据（对执行器不可见），正文才是执行输入；待办/待审批/受阻任务可用，待审批任务采纳视为编辑并重新触发审批。
- **项目群聊与 `@` 定向指派**：项目页新增「卡片 / 聊天」两种展示方式——聊天式像聊天软件，左侧是全部项目群组、右侧是群聊窗口（点选切换）。在群聊里发消息即可派发任务：`@单个成员` 定向指派（只有该成员能接取，底层走 `assignee` 过滤），不 `@` 走 PM 拆单，`@多个成员` 建任务并向每位成员征求只读建议；`/进度 @成员` 确定性查询该成员当前进度（读任务文件、零 LLM）。
- 项目卡片群组化：卡片显示小组徽标与最后一条群聊消息预览，点「群聊」进入独立群聊页（`/#/group`）；手机端适配（顶栏/底栏高度扣减、聊天分栏堆叠）。
- **移动端运行日志自动刷新**：手机端展开「运行日志」后随轮询节奏自动更新（新增轻量 `GET /api/logs` 端点，只回 60KB 日志尾部，不带全量状态），收起即停不耗流量；手动「刷新」按钮保留。新增 `tests/test_logs_endpoint.py`。

### 变更
- **清除看板密码自动关闭手机远程连接**：设置页清空登录密码（关鉴权）且无 `api_keys` 兜底时，若服务仍绑定在非回环地址（0.0.0.0 / 局域网 IP），host 自动收回 `127.0.0.1` 并在保存消息中说明——无鉴权看板不再暴露在局域网。有 `api_keys` 时远程仍受 API Key 保护、保留绑定；显式把 host 设为 0.0.0.0 且无凭据仍被安全守卫拒绝（400）。新增 `tests/test_remote_autoclose.py`。
- **任务状态域新增 `awaiting_approval`**（原为 `open / in_progress / done / blocked / cancelled`）。这是对 API 契约的一次显式扩展：读取方可能遇到该状态，请按「等待人工、未在执行」处理；`POST /api/task/status` 不接受直接写入该状态。审批门默认关闭，不开启时既有工作流完全不受影响。详见 `docs/api.md`。
- **「补齐内置角色预设」扩展为全部七角色**：此前只补 0.31.0 的三个新角色预设（devops / ui_critic / security），现按 id 缺哪补哪——含原四角色（pm / backend / frontend / qa）的可编辑副本，预设 id 与 produces_code 与后端内置角色元数据对齐。按钮文案改为「补齐全部内置角色预设」。
- **全部内置角色默认轮数统一 40**：`BUILT_IN_ROLES` 各角色的 `default_max_turns` 从 20/35/40 混合统一为 40——成员未配置轮数且无预设引用时（回退链 `member → 预设 → 角色默认 → 项目 max_agent_turns` 的角色默认一环），PM（原 20）与 QA / ui_critic / security（原 35）的长任务不再被更低的默认上限截断；已有显式配置（成员/预设/项目级）不受影响。「补齐内置角色预设」生成的预设轮数同步统一 40。
- **内置技能 env-setup（环境引导）模板改为全英文**：预检诊断、镜像直下、包管理器安装、PATH 修复与验证流程的技术内容不变（命令/URL/表格原样保留），说明文字全部英文化，便于模型与多语言团队统一理解；旧中文模板哈希已登记进内置技能升级迁移表，未改动过的存量副本随服务启动自动升级，用户改过的副本不受影响。
- **预算单价表支持可视化配置**：设置页「预算与成本」新增模型单价表编辑器（模型名 + prompt / completion 元/百万 tokens，可增删行，保存即生效）——此前只能在 config.yaml 的 `budget.prices` 手写，成本上限对没配单价的模型形同虚设且难被发现。后端保存链路同步收紧校验：空模型名 / 非数字 / 负价明确报错（不再静默忽略），非法保存不破坏原有配置。
- **补齐剩余不可视化配置项**：此前只能手写 config.yaml 的四块配置全部进设置页——① 「运行与成本 → Git 自动化」：自动提交合并开关、Agent 提交作者名/邮箱（项目级仍可覆盖）；② 「模型与团队 → 任务评论与 @ Agent」：@ 征求意见开关与并发/每日/轮数四项上限；③ 「应用 → 网络与反向代理」：CORS 允许来源、信任代理链 IP/CIDR、对外公网地址、启动自动打开浏览器（反代/穿透部署用）；④ 「调度与看板」：日志级别（下拉，保存立即生效）与日志文件路径（下次启动生效）。`/api/state` 相应补暴露 `task_comments_cfg` 与 `web_cfg.trusted_proxies/public_url`，logging 保存分支新增 level/file（非法级别明确报错）。

### 修复
- **看板长任务期间页面连接超时**：HTTP 处理线程创建失败等资源性异常会沿 accept 循环上抛，监听循环整体退出后 TCP 握手仍能完成但永远无人处理请求——浏览器报 `ERR_CONNECTION_TIMED_OUT`，进程与托盘看着都"活着"。现捕获资源性异常丢弃单连接、监听循环异常后短歇自愈重启；新增超 2 秒慢请求 WARNING（含活跃线程数）。新增 `tests/test_web_accept_survival.py`。
- **看板轮询拖到 5 秒**：`/api/state` 的 git 改动探测缓存过期后走同步重算——任务执行期 worktree/git 操作密集，探测会从 ~0.7s 拖到数秒，每次轮询都变成慢请求。改为缓存过期立即回旧值、后台单飞线程重算（与既有注释的设计意图对齐）；缓存时间戳改取计算完成时刻（重算耗时不再计入缓存年龄）；`full_state` 总耗时 ≥2s 时输出分段分解日志定位瓶颈。
- **受阻任务写明是谁受阻**：任务标 `blocked` 时正文/进度写明执行角色——大模型基础设施错误路径的进度行带角色（单兵模式显示「Agent（单兵模式）」）；审查连续不通过/审查连续失败达上限转 blocked 时补写「Agent 处理结果」节（含负责角色），「## 审查结果」保持在结果节上方。
- **看板页右侧横向溢出**：看板网格列宽 `minmax(400px,1fr)` 在窄视口撑破容器产生横向滚动条，改 `minmax(min(400px,100%),1fr)` 并加 `overflow-x: clip`；卡片头徽章行与任务标题行允许收缩换行（项目页同规则核对）。
- **待审批红点外圈黑框**：移动端顶栏徽标选择器误把铃铛图标一并绝对定位——按钮内容全脱离文档流塌成空壳，焦点环从红点旁露出黑弧。徽标改用独立 `.bell-count` 类（铃铛恢复正常显示），`.mbtn` 焦点环改主题色。
- **小屏项目卡片按钮显示不全**：≤768px 时卡头徽章行独占一行（不再与标题并排被裁掉右缘徽章），底部操作按钮行去掉桌面滚动条预留的右内边距，全部按钮换行完整显示。
- **升级结果误报**：`%TEMP%` 里的升级结果标记（跨重启/跨安装包存活）此前无时效校验——手动安装包升级后的首次启动会把几天前的历史残留当成本次升级结果，弹出「上次升级未完成」误报（刷新即消失，版本号实为新版）。现按标记文件时间限 30 分钟内消费，过期残留静默清理。
- **任务弹窗在小屏显示不全**：桌面端任务弹窗新增高度上限（`min(92vh, 880px)`）与卡片内滚动，14 寸笔记本上顶部内容不再被截断；描述输入框与评论列表的默认高度相应收紧。
- **项目卡片徽章圆角不统一**：「待人工提交」用的是 NButton（走 8px 圆角）而「小组 / 审查开启」是 NTag（走 2px 小圆角，主题未覆盖 `borderRadiusSmall`），同排徽章方圆不一。统一改用 NTag（保留点击打开人工把关提交与 hover 反馈）。
- **受阻任务在看板卡片直接展示原因**：新增 frontmatter `block_notes`（受阻原因全文，与分类码 `block_reason` 并列）——`finish` 空参数等协议不完整场景被降级 blocked 时，原因此前只写在任务正文结果节里，卡片上只看到「受阻」不知道为什么。所有受阻路径统一持久化、开工时清除，经 `/api/state` 暴露，受阻卡片橙色展示（悬停看全文）。
- **LLM 瞬时故障重试窗口扩至 89 秒**：本机网关链路在 LLM 流量高峰期阵发 RST（实测串行单发 25%、并发 4 达 75%，空闲期 36 并发 0 RST），旧档位 4 次尝试 2+4+8=14s 窗口扛不住 30~60s 抖动，长任务最后一轮被判死 blocked。扩为 6 次尝试、退避 (2,4,8,15,30,30)；429 仍尊重厂商 Retry-After，401 等确定性错误不重试，退避中强制停止仍秒级打断。另传输层故障（超时/RST）触发同池请求一起静默退避，不再满速撞墙放大失败率。
- **文本工具拦截二进制文件**：grep/read_file/edit/multi_edit 直读 `bin/Debug` 下的 .dll 等二进制，`errors="replace"` 全变乱码污染运行日志与模型上下文。新增 `_is_binary`（头部 8KB 含 NUL 即二进制，GNU grep 同款）统一入口拦截：grep 跳过二进制并补全忽略清单（bin/obj/dist/build，与 list_dir/glob 对齐），read_file 拒读，edit 拒编（防写坏文件）。

## [0.36.0] — 2026-11-27

### 新增
- **风险分级审批 Phase 0+1（合入前，单机单审批人）**：新增全局 `risk_approval` 配置与本地风险评估（路径 + 内容规则）。
- 高风险合入前在合并锁外等待看板人工批准，绑定任务 commit 与 diff digest；批准后继续 premerge/合入，拒绝/超时/内容变化阻断并保留任务分支。
- 只有看板登录会话可批准，API Key 不能代批；默认只拦高风险，超时默认 60 分钟（可配 1~1440），多人会签明确留待 Phase 2。
- 审计写 `risk_approval.request|approve|reject|timeout|cancel|stale`；运行台账新增 `risk_assess` / `risk_approval_request` / `risk_approval_decision` 事件与 `risk.json`；任务正文增加「## 风险审批」。
- 看板：待审批弹窗增加风险合入审批段（等级/原因/文件数/增删行/意见），顶栏徽标合并计数；设置页新增「风险审批」分区。
- **风险审批 Phase 2A（外部会签骨架）**：配置升到 `CONFIG_VERSION=3`，新增 `approval_providers`（GitLab/GitHub/飞书/钉钉/fake 类型）、`approvers`（email↔Provider 身份）与 `risk_approval.{provider,quorum,allowed_approvers,callback_url,poll_interval_seconds}`。
- 新增持久化 quorum 引擎：按 email 白名单去重计数、一票否决、超时/取消/Provider 故障 fail closed、重启复用已批准请求；`POST /api/risk-approval/callback/{provider}` 免登录但强制 HMAC 验签。
- 看板支持 Provider 选择、高风险会签人数、email 白名单、callback_url（含「使用当前访问域名」）、轮询间隔与审批人映射；待审批弹窗显示会签进度/审批人/外部链接。
- **风险审批 Phase 2B（GitLab/GitHub 审批工单）**：Provider 创建 issue，审批人评论 `/approve` 或 `/reject 原因`，Orcsy 轮询计数；不推送代码分支。支持 GitLab `X-Gitlab-Token` 与 GitHub `X-Hub-Signature-256` Webhook 验签。
- **风险审批 Phase 2C（飞书/钉钉审批实例）**：飞书用 tenant_access_token 创建审批实例并轮询 task_list；钉钉用 gettoken 创建 processinstance 并轮询 operation_records；按 Provider 账号映射 email 计数。两者当前仅轮询，Webhook 暂未启用。
- **审批 Provider 可视化配置**：看板「设置 → 运行与成本 → 审批 Provider」支持 GitLab/GitHub/飞书/钉钉/fake 的添加、编辑与删除；密钥只显示掩码、留空保持原值；「+ 添加 Provider」旁的 ? 列出各家最小权限。
- 说明：Provider 凭据可在看板可视化配置；也可继续手改 config.yaml 的 `approval_providers`（适合自动化/CI），设置页选择名称并配置 quorum/白名单/回调。

### 修复
- 看板 keep-alive 连接上连续 POST 时，raw body 缓存未按请求重置，第二个请求会复用上一个 body，剩余字节被当成下一请求行（501 Unsupported method）。现于每个 POST 开始时重置，并新增 `test_web_keepalive_post.py` 回归。
- 审批 Provider 访问回环地址（本机自托管 GitLab 等）时不再走系统代理：此前本机常驻代理会把 `127.0.0.1` 请求转发到上游，表现为 502/连接重置/超时；公网 Provider 仍遵循代理设置。
- GitLab 审批工单：`/approve`、`/lgtm` 是 MR 保留 quick action，issue 上无法使用且不会产生 note；新增 `orcsy approve` / `orcsy reject 原因` 无斜杠写法。
- 钉钉 Provider：支持 `form_component_values`（按控件 label 提交）并兼容真实 `operation_result` 字段，修复空表单 820001 与会签永远 0/N。
- 飞书 Provider：审批实例 `form` 改为控件数组，修复真实模板 1390001 表单格式错误。
- 审查门：新增任务级 `review_no_tests`（审查不跑测试）；提示词明确「未运行测试」与 pytest 退出码 5 不算失败。
- 会签拒绝时记录拒绝人，`risk.json` 的 `by` 不再为空。
- 会签回调只按 `external_id` 匹配请求；GitLab 与 GitHub 的 issue 编号可能相同（如都叫 #3），webhook 会错投到另一家的请求。现按 Provider 名称隔离并优先匹配 pending 请求，新增回归用例。

## [0.35.0] — 2026-11-26

### 新增
- **Windows ARM64 原生安装包与自更新**：CI 在 `windows-11-arm` 上产出 `orcsy-setup-{ver}-windows-arm64.exe` 与 `orcsy-update-{ver}-windows-arm64.zip`（PyInstaller 不支持交叉编译）；更新器按运行进程架构选包，ARM64 版本缺少更新包时明确报错，不会回退安装 x64 仿真版。
- **构建脚本架构参数**：`build.py` 新增 `--arch` 与 `--skip-frontend`，跨架构构建直接拒绝；`installer.iss` 通过 `/DArm64` 参数化输出名与 `ArchitecturesAllowed`；发布清单与预发布 smoke 覆盖 arm64 产物。

### 修复
- **Linux 便携包解包失败**：tar 顶层启动器 `orcsy` 与包目录 `orcsy/` 同名，`tar -xzf` 报 `Not a directory`；启动器改名为 `orcsy.sh`（`install.sh` 同步调整），预发布 smoke 改为纯 Python 校验（`build/verify_packages.py`）：覆盖 zip/tar/deb 结构并直接列出缺失成员，不再依赖 `unzip`/`dpkg-deb` 的输出格式。

## [0.34.0] — 2026-11-25

### 新增
- **上下文摘要式压缩（Phase 2）**：裁剪旧工具结果前先请求任务模型生成 ≤400 字要点，追加为「上下文压缩摘要」消息，已确认事实不再随占位化丢失；摘要失败降级为「工具名 + 结果片段」的确定性摘要。同步修正 token 估算（中文按 ~0.7 token/字符，旧实现低估约 2 倍）。
- **项目经验记忆 `PROJECT_NOTES.md`（Phase 2）**：与 `ARCHITECTURE.md` 并列的长期经验通道（测试/构建命令与坑、环境怪癖、依赖约束），任务启动注入首尾共 1500 字（最新条目在尾部优先可见），`update_project_notes` 支持 append/replace，单文件上限 8000 字符；设置页「项目架构记忆」组一键开关。
- **项目归档包含长期记忆**：`archive-project` 与看板「立即归档」的打包内容增加 `ARCHITECTURE.md`、`PROJECT_NOTES.md`、`LONG_TERM_MEMORY.md`，换机/回灌不丢项目经验。
- **项目经验记忆满额归档（Phase 2）**：`PROJECT_NOTES.md` 达 8000 字符上限后，append 返回可执行指引；`update_project_notes` 新增 `mode="archive"`，把全文归纳摘要归档到 `LONG_TERM_MEMORY.md`（带日期段落、上限 20000 字符、超出自动裁剪最旧），同时把 `PROJECT_NOTES.md` 精简为该摘要后继续追加；长期记忆不整篇注入，按需 `read_file` 读取。
- **项目级合入前重测试点（P0）**：默认关闭，显式配置 `premerge_test_enabled` 与 argv 数组 `premerge_test_command`；隔离候选中合入最新主分支或已验收 stage 基线后运行测试，白名单/审批/停止/600 秒超时约束生效；测试失败或基线变化不合入，成果分支保留。stage 模式只允许主工作区恰等于已落地增量，拒绝额外人工改动。
- **发布前 smoke 与稳定化证据**：增加打包 CLI/附件检查、配置分块保存与全目录快照恢复回归；明确 1.0 起仅维护最新 1.x 次版本。Windows 签名与真实目标安装、生产观察期仍待验收。

### 修复
- 普通合并冲突执行 abort，stage 增量 apply 先预检，避免已知冲突直接污染主工作区；不对用户工作区执行无条件 reset。
- 合入前重测关闭后保留已配置命令；补审合入经过同一门禁。API 文档按当前登录锁定 401 与可选乐观锁兼容行为修正。
- **看板多语言切换修复与兜底**：修复切换语言后部分下拉选项与标签仍残留旧语言（角色/工具分类/权限/模型协议/存储目标等在组件初始化时一次性取值、未随语言更新的 11 处）；切换语言后整页刷新一次，确保所有数据源按新语言重新初始化（路由与语言偏好保留）。
- **任务草稿找回**：切语言整页刷新或异常中断后重新打开看板，会提示「检测到未完成的任务草稿」，一键回到对应任务弹窗恢复继续编辑；页面卸载前同步落盘，防抖窗口内的最后输入不丢。
- **项目卡片布局**：展开某张项目卡的任务列表时，同行其余卡片不再被拉高出底部空白；修复窄卡片下标题被徽章行挤压成竖排一字一行的问题（看板与项目页同修）。

### 变更
- 文档：README 特性区按主题合并精简（21 → 11 条，英文区 -63% 字符），补齐 Phase 2 记忆与归档描述；中文 README 版本徽章与包版本对齐。

## [0.33.0] — 2026-11-23

### 新增
- **多目标存储与备份/归档（S2 + 评估⑤）**：新增 `storage_targets` 注册表，把配置备份与项目任务归档的存储目标统一为 `local` / `webdav` / `s3`；`backup` 由扁平单目标（`target_type`/`url`/`username`/`password`）改为 `target` 引用目标名（CONFIG_VERSION 1→2，旧扁平 backup 自动迁移，幂等）
- **S3 兼容存储目标**：`orcsy/storage.py` 提供 Local / WebDAV / S3 三类 provider；S3 用 stdlib `hmac/hashlib` 实现 AWS Signature V4（零第三方依赖）；远程请求统一过出网白名单（修复历史 WebDAV 直连绕过）；MinIO、腾讯云 COS、阿里云 OSS 等 S3 兼容接入点可用
- **项目任务归档（评估⑤）**：`archive-project` 把一个项目的 `tasks`（含 `done/`）+ `AGENT.md`（可选 `runs/<项目>`）打包为快照推送到存储目标；定位「快照分发 / 合规审计」，单向（自动回灌后续再设计）
- **备份/归档看板设置区**：设置 → 数据与合规 → 备份与归档，存储目标增删改、备份/归档目标与保留份数，凭据三态脱敏（键缺失保持 / 空串清除 / 非空换新）
- **CLI 扩展**：`backup-config --target`、`restore-config --target`、`archive-project`

## [0.32.3] — 2026-11-22

### 新增
- **老版本升级接入三新角色的两处入口（devops / ui_critic / security）**：升级只扩充了可选角色清单，老配置的预设池仍是原四个默认预设。设置页「多模型项目小组」新增「补齐内置角色预设」按钮——按内置角色元数据生成三个预设进草稿（带职责模板与默认轮数，模型默认继承全局），确认后保存生效；新建项目的默认小组名单扩展为七角色，预设缺位时成员留空引用走角色内置默认。指南 §10.13 附两步接入说明

## [0.32.2] — 2026-11-22

### 修复
- **更新按钮文案双 V 前缀**：Release tag 自带版本前缀（Gitee 发 `V0.32.0`、GitHub 发 `v3.8.1`），顶栏「正在安装 v{target}…」「发现新版本 v{p0}」等文案又自带 v 前缀，渲染成「正在安装 vV0.32.0…」。新增 `fmtVer` 剥离 tag 的 V/v 前缀后归一展示（纯版本号原样通过），接入顶栏安装按钮、App「发现新版本」弹窗与设置页更新提示三处；手动导入更新包的版本从文件名提取、本就是纯版本号，不受影响

## [0.32.1] — 2026-11-22

### 修复
- **设置页页脚按钮间距**：`.sfoot` 增加 `gap: 8px`——「保存更新配置 / 检查更新」等并排按钮此前紧贴（与 `.btnrow` / `.pkg-btns` 的间距规范对齐），设置页所有共用该页脚的配置卡片一并统一

## [0.32.0] — 2026-11-22

### 新增
- **更新源仓库 URL 支持 GitHub**：自更新源此前硬编码按 Gitee 解析（API 路径与 access_token 查询串鉴权），填 GitHub URL 会拼出死地址。现按仓库 URL 的 host 识别平台——host 含 `github` 走 `api.github.com/repos/{o}/{r}/releases/latest` + `Authorization: Bearer` 头鉴权（带 `X-GitHub-Api-Version` 固定版本头）；其余（gitee.com / 自托管 Gitea 等 v1 兼容源）保持既有 Gitee 行为，自托管镜像不受影响。两平台 Release JSON 的 tag_name / assets / browser_download_url / digest 字段结构一致，附件仍认 `orcsy-update-*.zip` + 同名 `.sha256`（或 API `digest` 字段）
  - GitHub 私有仓库：附件下载鉴权头仅在内存留存（不进 update_state、不随 /api/state 外发）；httpx 跨域重定向自动剥离 Authorization，匹配 302 落预签名 CDN 的要求
  - GitHub 的 API 域名（api.github.com）与仓库域名不同：出网白名单在 repo 含 github.com 时自动推导放行，updater 另有运行时放行兜底，无需手工补 egress.extra_hosts
  - 看板设置页「应用」的更新源标签/占位符与 en / 繁中语言包同步更新；config.example.yaml 注释同步

## [0.31.1] — 2026-11-22

### 修复
- **升级安装线程非预期异常兜底**：0.30.0 的 `updater._auto_backup_config` 引用未导入的 `_Path`，每次手动升级都在安装线程抛 `NameError`；而 `_install_worker` 只捕获 `UpdateError`——异常无声杀死线程，无结果标记、无错误提示，前端挂单版本永不回归，看板遮罩永久卡「应用正常升级中」（0.31.0 包已修复 `_Path` 缺失）。本次加固：非预期异常一律落安装日志（含 traceback）、写失败结果标记（重启后如实弹窗）、翻 error 态，绝不静默；新增 `RESULT_REASONS[install-unexpected-error]` 文案与回归测试

## [0.31.0] — 2026-11-21

### 新增
- **Phase 2 扩展专业职能角色（§3.1）**：VALID_AGENT_ROLES 与 BUILT_IN_ROLES 新增三个标准角色——
  - **🛠️ 运维/DevOps 工程师（`devops`）**：容器化/CI/CD/K8s 声明/环境配置的编写维护（可写代码）
  - **👁️ UI 视觉审查专家（`ui_critic`）**：浏览器渲染页面的纯视觉把关，逐条 `report_bug` 派给前端修复（只读验证角色）
  - **🔒 安全合规审计工程师（`security`）**：变更范围静态扫描 + 依赖 CVE 检索 + 数据流风险识别（只读验证角色）
  - 三者均附内置职责模板（英文 markdown）+ `build_role_prompt_extra` 专属分支 + 看板角色选项/图标/语言包
- **空 worktree 自愈兜底**：任务沙盒建立完成后自动校验非空基线——worktree 检出零跟踪文件而基准分支有内容时，自动强制移除重建，消除实测偶发的「Agent 面对空目录只能 blocked」（约 1/8 运行）

### 变更
- **只读验证角色语义统一**：`ui_critic` / `security` 与 QA 同列「只读验证型角色」——报 Bug 后保持打开等回归（不误归档 done）；验收通过零文件改动时正常完成（不误判空转 blocked）。executor 两处 `team_role == "qa"` 特判改为 `in READONLY_VERIFY_ROLES`

## [0.30.0] — 2026-11-21

### 新增
- **冲突自愈（§3.3）**：worktree 成果合入主工作区冲突不再直接 blocked——标记续跑保留成果，同一角色下轮消解冲突后重新合并（限 2 次自愈，耗尽转人工）
- **DAG 可视化（§3.2）**：项目卡新增「依赖图 (DAG)」——分层 SVG 节点图，按状态着色、依赖边箭头、点击节点直达任务详情，无第三方依赖
- **按 Agent 聚合视图（④）**：用量页角色行可点击展开该角色最近运行清单
- 小组成员卡新增「接口 base_url」覆盖——混合多家接入点时逐成员独立指定端点

### 修复
- git 提交身份设置保存漏写（分块保存路径）
- RunSummaryT 类型补 turns 字段


### 新增
- 小组成员卡新增「接口 base_url」覆盖（留空继承预设/项目/全局）——混合多家接入点时每个成员可独立指定端点；「获取模型列表」按成员实际生效的 base_url 拉取

## [0.28.0] — 2026-11-21

### 新增
- **配置格式版本化（S1）**：`config_version` schema 世代号 + 注册表迁移器——旧世代配置加载即迁移，世代超前拒绝启动，存盘恒写当前世代；破坏性 schema 变更从此必须注册迁移器并附历史样本
- **历史配置回归集（S1）**：0.24 / 0.26 世代真实样本进入测试集，save→load 深度无损 + 字节级稳定断言覆盖全部 23 个顶层分区——系统性消灭「看板保存静默重置用户配置」类缺陷
- **配置备份/恢复（S2）**：`orcsy backup-config` / `orcsy restore-config` CLI；备份归档（config.yaml + sessions.json，chmod 600）支持本地目录与 WebDAV 推送；**升级前自动备份**（install_update 内置，失败不阻止升级）——兑现「升级失败可回滚」
- 熔断/恢复行为细节与文档同步（运行台账保留期指路等）

### 修复
- 看板登录密码迁至「应用」独立卡片：保存与调度/端口/日志保留解耦（旧实现改密码会顺带提交其它半编辑草稿）
- 子代理并发预算迁至「运行与成本」独立分区，保存与工具/命令/权限大包解耦

## [0.27.0] — 2026-11-21

### 新增
- **`llm.extra_body` 扩展请求体**：逐键合并进 chat/completions 请求（同名键覆盖内置字段）——中转/自建服务的兼容逃生舱（设置页 JSON 编辑框）
- **文本工具协议兜底（`tool_protocol: text`）**：服务端工具解析器与推理输出互斥的中转（think 混入正文触发解析 400）也能跑通完整任务——请求不带 tools，工具清单注入 system，模型正文输出 `<<TOOL_CALLS>>` 标记块由客户端解析；任务与审查循环共用
- Docker 镜像内置 **pytest**：Python 项目测试环境开箱即用
- 连接向导/二维码支持公网域名地址（public_url）

### 修复
- 文本协议双重转义还原（弱模型把 `\n` 写成字面 `\n` 导致文件单行化）
- 思考截断轮（推理烧满 max_tokens）不再硬失败，走 nudge 恢复路径
- 文本协议指令与 nudge 针对推理模型强化（标记块必须出现在正文）
- `save_config` 漏写 llm.extra_body（看板任意保存静默重置）；review.llm 写回同步补上
- 修复 pending_changes 缓存键缺陷（同项目名不同目录命中陈旧探测结果）

## [0.26.0] — 2026-11-20

### 新增
- 首次安装 7 步使用引导动画（含大模型接入与小组底座步骤）
- 窄窗口 / 移动端归档列表可见（轻量元数据）
- 看板响应提速（嵌套仓库 git 探测缓存，~0.9s → ~0.17s）

### 修复
- 项目页崩溃（回滚中断留下的懒加载断言）；设置页分组标签不随语言切换；手机连接弹窗关闭无反应
- 全站三语残留清零，繁體包全面修正

## [0.25.0] — 2026-11-17

### 新增
- Phase 1 团队记忆：项目架构黑板报（ARCHITECTURE.md 协同维护与开工透传）
- 需求批次跨 Agent 动态共享剪贴板（session_share/session_read，批次终态物理销毁）
- 任务详情页依赖前序成果一键查看与关联跳转
- 嵌套 Git 仓库兼容与人工把关提交

## [0.24.0] — 2026-11

### 新增（V1 可信流水线 R1~R6）
- 运行台账与回放（run_id → 事件 / diff / 测试 / 审查 / 用量）
- 幂等与断点续跑（任务指纹、租约心跳、提交前二次校验）
- 预算硬闸（token/成本上限，软停 + 硬停）
- 熔断停机与人工恢复
- 写操作审计（audit.jsonl）与统一出口白名单（egress）
- 移动端远程访问：受信代理真实 IP、Cookie+Bearer 双认证、连接向导与二维码、PWA

## [0.22.0] — 2026-11

### 新增
- 多模型项目小组（PM / 后端 / 前端 / QA）与 DAG 任务依赖引擎
- 强制 Worktree 沙盒隔离 + 人工把关提交
- 任务内只读子代理并发探索（delegate_explore）
- 防死循环四重熔断、QA 回归闭环（report_bug → 修复 → 回归）
- 登录密码 PBKDF2 密文存储与终端重置（orcsy reset-password）

## 签名与支持窗口

- Windows 安装包代码签名：**暂缓**。当前 GitHub 自动发布的 Windows 安装包与更新包均未签名；个人自签证书不建立公众信任，也不消除 SmartScreen 警告。本轮仅校验最终附件 SHA256（防损坏/错配，不认证发布者），S5 签名出口仍未完成。
- 1.x 支持窗口：只支持最新的 1.x minor 版本（该 minor 的补丁版本可继续修复）；发布新的 minor 后，旧 minor 不再接收 backport。
- 0.x：仅提供升级路径，不承诺 backport 或长期维护；0.x 修复进入当前开发线，用户应升级到最新版本。
