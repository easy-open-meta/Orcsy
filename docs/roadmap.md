# Orcsy 未来开发路线图（Development Roadmap）

> 状态：**规划与演进蓝图**
> 初始制定版本：**v0.21.0**　|　当前版本：**v0.46.2**
> 核心演进主线：**从「单兵执行」到「多角色项目小队协同」，再到「具备自愈、长期团队记忆与智能演进的工业级无人研发组织」**。
>
> **当前优先级（2026-11-28 重估）**：V1 R1~R6、Phase 1/2 的角色扩展、冲突自愈与 DAG，
> 以及 S1 配置版本化、S2 备份/升级演练底座、S3 API 文档均已交付；0.33.0 已加入
> local/WebDAV/S3 多目标备份与项目归档；0.34.0 交付 Phase 2 上下文记忆（摘要式压缩、
> 项目经验记忆与满额归档）；0.35.0 交付 Windows ARM64 原生安装包与自更新；
> 0.36.0 交付风险分级审批 Phase 1/2（看板单人审批 + GitLab/GitHub/飞书/钉钉多人会签）。
> **2026-11-28 新增人机协同需求**：任务评论区 + `@Agent` 意见（#11）、任务级人类审批门（#12），
> 顺序为 #11 → #12 → 风险审批 2D → CI 门禁/结构化审核 →
> latest/stable → 安全门禁与完成证据（详见 §8）。
> **2026-11-30 优先级对调**：原 P1（人机协同与质量/差异化能力）升为 P0，
> 原 P0（S1–S5 门槛核验、发布完整性、阶段③/④前置）降为 P1 暂缓；
> 暂缓只调整排期，不改变 §7 的 1.0 出口标准。
> **#11 / #12 已实现，已随 0.37.0 发布**：
> 任务评论区（`@` 成员只读意见）与任务审批门（三态标注 + 全局开关、批准凭证
> 放行一次、超时策略）落地；新增任务状态 `awaiting_approval` 是对外契约的一次
> 显式扩展（兼容约定见 [`api.md`](api.md)）。设计与默认取值见
> [`design-task-comments-approval.md`](design-task-comments-approval.md)。
> **#13 项目群聊 + @指派已实现，已随 0.37.0 发布**：项目卡片改为群组
> 展示；项目级群聊作为派单入口——消息 → 建任务，`@成员` 定向指派（写入
> `assignee`，其余成员不可接取），不 @ 则走 PM 拆单；`/进度 @成员` 查进度。
> 设计与默认取值见 [`design-project-chat.md`](design-project-chat.md)。
> **2026-12-04 纳入外部优化需求并重排**：《Orcsy 优化需求分析文档》v0.1 的
> 14 项（SEC/CTX/VAL/ORC/OBS/ECO）已完成对照分析，详见 §8.5。P0 收敛为
> **可信执行**：确定性质量门（VAL-01，与阶段② CI 门禁合并）、写操作/命令
> 风险分级（SEC-02）、命令不可信与最小权限（SEC-03）；latest/stable、
> 安全审查证据与通用 Harness 由 P0 降为 P1；P2 增加进度外化、审查发现验证、
> 并行候选补丁与模型能力路由。文档中的 20% Token 下降、90%/95% 缓存命中等
> 均为**待实测参考值**，不作为硬性承诺。
> **2026-12-05 P0/P1 落地进展**：VAL-01/CI 门禁、SEC-02/03、CTX-01/02、ORC-01、
> OBS-01、ECO-01/02、latest/stable 与安全审查证据（离线密钥扫描、CVE 显式状态、
> 完成证据）均已实现（未发版）；通用 Harness M0/M1 已实现（执行器 external 分支与配置接线），M2 部分完成，M3 真机验收待做（**2026-12-12 已收尾，见 §8 Harness 行**）；SEC-01 事务沙盒 MVP（worktree 文件回滚）已实现；
> 看板已补 SEC-03/CTX-01/ORC-01 配置与指标卡片/逐日趋势图；评测入口已落地。
> **2026-12-06 P1 增补**：CTX-01 v2（Go/Rust/C#/Java/Kotlin 符号、类方法作用域、本地导入依赖图、mtime/size 增量缓存、项目级覆盖）、CTX-02 v2（通用协议前置的跨项目共享前缀 + 95% 固定基准）、ORC-01（`/api/replan` + 看板重规划历史 + 项目级覆盖）、OBS-01 v2（created_at/finished_at、等待时间、人工修订时间、可验收补丁口径、审查问题采纳/误报率）、VAL-02（审查裁剪与问题统计）、安全审查（OSV/离线 CVE、默认独立安全审查轮、按 Agent 消息级回放）已实现；SEC-01 强隔离、Harness M3、S4/S5 等仍按原优先级保留（**2026-12-12：SEC-01 进程/端口与人工回滚已收尾；强隔离按 Runner/命令前缀复用，见 §8**）。
> **2026-12-06 安全架构重排**：新增 P0「凭据安全」：API Key 从 config.yaml 迁入
> OS 凭据库（DPAPI/Keychain/Secret Service），配置只保留 `api_key_ref`；Runner
> 保持**单个共享容器**，不按任务多开，LSP 继续在 Runner 内执行；Windows 无 Docker
> 场景的本地低权限沙箱列为 P1，LSP 运行时在线下载列为 P2。详见
> [`design-credential-security.md`](design-credential-security.md)。
> **2026-12-06 P0 已落地**：SEC-04 SecretStore/`api_key_ref` 启动迁移与看板保存、
> SEC-05 Runner 健康状态/LSP 空闲回收均已实现并部署验证；Windows 本地沙箱（P1）
> 后于 2026-12-14 收尾并随 0.41.0 发布，LSP 运行时下载（P2）仍待实现。
> **2026-12-09 新增需求（2026-12-10 定 P2）**：新增
> [`design-task-sources.md`](design-task-sources.md)：批量添加（M1 已于 2026-12-12 实现）+
> 禅道（REST API v1）/ Azure DevOps 任务源，**排 P2**，目标 0.46.2+；M1 批量添加
> 已交付，M2~M6 合计 14~18 人日，不阻塞 1.0，详见 §8.7。0.38.0 已交付的
> 外部告警、分层循环护栏、任务看门狗与配置热重载补登记到 §8.2。
> **1.0 门槛剩余 S4 生产金丝雀与 S5 发布工程**，
> S1~S3 的已交付不等于所有退出标准都已实证通过（见 §7）。
> **2026-12-11 决定：1.0 暂不发布，S1~S5 与发布出口证据整体移到最后（P3 · 最后）。**
> 新增质量/发布主线：四阶段流程优先补合入前重测、可复现机器门禁、风险审批与
> latest/stable 更新通道；它们是增强项，是否纳入 1.0 门槛须先按 §8 的决策点确定，
> 不把评估稿当既成政策。通用 Harness 为 P1 可选差异化能力，先做 M0 契约与安全
> 基线，再做假 CLI 旁路和 Claude Code 实测；云下发 UI 为 P2 可选交付通道，
> 在发布分级、回退与信任边界明确后实施。两者均不默认阻塞 1.0。
> 详见 [`design-release-quality-gaps.md`](design-release-quality-gaps.md)、
> [`design-generic-harness.md`](design-generic-harness.md)、
> [`design-dashboard-ota.md`](design-dashboard-ota.md)；Phase 3 长期知识/测试资产当时仍后置（2026-12-21 已提至 P1，见下）。
> **2026-12-21 优先级调整**：将「QA 测试资产、外部知识引用、历史任务召回与运行异常转任务」由 P2 提至 P1（详见 §8 表行）；Phase 3 对应条目同步改为 P1，1.0 出口标准不变。其中**外部知识引用（轻量引用注入）已实现（2026-12-21）**，见 [`design-knowledge-references.md`](design-knowledge-references.md)；其余子项待做。
> V1 依据与核查见 [`docs/plan-v1-trusted-pipeline.md`](plan-v1-trusted-pipeline.md)，
> Phase 1 设计见 [`docs/design-team-memory-phase1.md`](design-team-memory-phase1.md)。

---

## 1. 核心设计哲学与团队记忆原则

大模型在处理复杂研发工程时，面临两大天然瓶颈：
1. **上下文窗口与记忆衰退**：对话历史越长，Token 消耗呈几何级数增长，且模型注意力极易被历史排障噪音稀释（灾难性遗忘与幻觉）。
2. **多模型角色异构**：团队中不同 Agent 各司其职且可能绑定不同厂商模型（如 PM 用 Claude 强推理、后端用 DeepSeek-Coder、测试用 GPT-4o），直接传递未整理的原始对话文本（Messages History）在技术上不可行且极不经济。

因此，Orcsy 坚守 **「结构化产出物与精准透传（Artifact-based Handoff）」** 的团队记忆演进哲学：
> **不直接共享原始聊天轮次，而是将记忆沉淀为高层次结构化知识、文件产出与上下文摘要，在正确的时机精准喂给对应的角色。**

---

## 2. 核心演进方向一：项目小组协同与长期团队记忆增强

### 2.1 项目架构黑板报与动态演进记忆（`ARCHITECTURE.md` / `SCRATCHPAD.md`）

- **现状痛点**：目前后置任务通过 `depends_on` 只能拿到直接前置任务的交付摘要；面对几十个任务组成的超大项目时，缺乏全局系统架构蓝图，开发容易盲人摸象。
- **演进方案**：
  1. **架构黑板报机制**：在项目根目录（或 `tasks/.architecture.md`）维护一份轻量、高密度的全局系统架构备忘录；
  2. **角色协同维护**：
     - **项目经理 PM**：在首次拆解系统需求时梳理核心架构分层、模块边界、关键技术选型与公共数据模型；
     - **前后端开发**：在完成重大核心接口或数据表变更后，按轻量协议在黑板报追加新增的关键路由与文件导引（限制 200 字以内增量）；
  3. **只读低成本消费**：所有角色的任务启动时，系统自动抽取黑板报前 2000~4000 字符注入系统提示词作为全局参照，以极低 Token 成本维持小队成员对项目全貌的共识。

> **实现状态（2026-11-17，Phase 1）**：已落地 `orcsy/agent/prompts.py` 注入（前 3000 字符）、
> `update_architecture` 专用工具（只写 `ARCHITECTURE.md`，PM replace / 开发 append，
> **正文要求英文以节省 token**）、PM/开发角色维护协议与设置页「项目架构记忆」工具分类。设计见
> [`docs/design-team-memory-phase1.md`](design-team-memory-phase1.md)。

### 2.2 需求批次临时共享剪贴板（Team Session State / Ephemeral Bus）

- **现状痛点**：在「后端开发 → 前端对接 → QA 联调」流水线推进时，某些运行时生成的临时状态（如本地微服务临时启动端口、测试账号动态生成的 JWT Token、临时测试数据库 DSN）无法方便地向下游传递。
- **演进方案**：
  1. **批次临时状态总线**：在同一调度轮次或同属于一个父需求（`parent_id`）的协作会话内，提供轻量键值剪贴板；
  2. **工具扩展**：开发角色可调用 `session_share(key, value)` 暂存非代码运行态信息，QA 在联调测试时可调用 `session_read(key)` 直接读取测试凭证或端口，免去繁琐的日志正则捕获；
  3. **生命周期回收**：需求验收归档（或人工终止）时，临时剪贴板立即被物理销毁，敏感凭据不在任务文件中长期留痕，兼顾效率与安全。

> **实现状态（2026-11-17，Phase 1）**：已落地 `orcsy/runtime/session_bus.py` +
> `session_share` / `session_read` 工具；批次沿 `parent_id` 追到根需求，状态存
> `<配置目录>/state/session_bus/`，批次全部终态后物理删除，7 天 TTL 兜底。
> 设计见 [`docs/design-team-memory-phase1.md`](design-team-memory-phase1.md)。

### 2.3 历史已完成任务智能召回（Task Memory & Vector RAG）

- **现状痛点**：随着项目推进，`tasks/done/` 归档了数以百计的已完成任务。新任务下发时，Agent 无法从相似历史任务中吸取已有的解决方案。
- **演进方案**：
  1. **本地任务嵌入索引**：在数据目录维护轻量向量索引或 BM25 检索库，任务归档时将 `title + description + 审查意见 + 变更文件` 向量化；
  2. **先验经验推荐**：新任务下发时，系统自动搜索最相似的 2~3 个历史已解决任务，提取其解决思路与修改过的核心文件路径，注入到任务提示词的「📚 相似历史任务参考」节中；
  3. **降低探索轮数**：开发 Agent 一上手即可直奔相关历史代码位置，大幅压缩探索阶段的 `list_dir` / `grep` 轮次。

### 2.4 任务内动态只读子代理并发探索（Task Subagents / Fan-Out Delegation）

- **现状痛点**：单任务执行内部采用严格串行对话循环（大模型思考 15s → 调单一工具 → 等结果回写 → 再思考），在面临中大型工程摸底（如 PM 探索 20+ 轮）时耗时累积达到 4~5 分钟，且主上下文被大量文件片段噪音稀释。
- **演进方案**（详见 `docs/design-task-subagents.md`）：
  1. **探索委托工具**：为主 Agent 提供 `delegate_explore` 工具，支持单次并发派生 2~4 个轻量只读子代理；
  2. **轻量并发摸底**：各子代理在独立轻量线程中并行探索各自目录/关注点，完成 2~4 轮后向主 Agent 汇报高度提炼的结构化 Markdown 调研报告；
  3. **耗时极致压缩**：以“单轮并发”取代“数十轮串行”，探索阶段耗时由 4 分钟压缩至 30~45 秒（提速 4~6 倍），主上下文保持极度纯净。

---

## 3. 核心演进方向二：研发小队角色丰富与编排智能化

### 3.1 扩展专业职能角色

在当前 `pm`、`backend`、`frontend`、`qa` 4 大核心角色基础上，进一步扩充标准职能预设库：
1. **运维与 DevOps 工程师（`devops`）**：
   - 负责 Dockerfile、docker-compose、CI/CD 脚本、K8s 声明与环境配置编写维护。
2. **UI / 视觉审查专家（`ui_critic`）**：
   - 利用本地 Chromium 浏览器截图工具，对照设计规范或视觉指引对前端页面排版、间距与响应式缩放做纯视觉审美与体验把关。
3. **安全合规审计工程师（`security`）**：
   - 在代码合并前执行静态代码扫描与依赖组件 CVE 检索，识别 SQL 注入、越权与硬编码密钥风险。
4. **系统架构师（`architect`）**（已实现）：
   - 从零项目的冷启动：技术选型、系统架构设计、可运行示例骨架与 `ARCHITECTURE.md` / `AGENT.md` 规范输出；空项目时由 PM 先指派架构子任务，后端/前端/QA 任务依赖它后再开发。

### 3.2 可视化 DAG 依赖编排与流水线看板

- **交互演进**：在 Web 看板提供类似有向无环图（DAG）的节点连线编辑器；
- **直观拓扑展示**：直观展示需求从 PM 拆解、前后端分叉并行、合并到 QA 验收的全链路节点，节点实时显示「等待中 / 执行中 / 回归中 / 已完成」状态及对应模型耗时，支持拖拽连线调整依赖关系。

### 3.3 合并冲突自动变基与自愈（Auto-Rebase & Conflict Self-Healing）

- **现状痛点**：多任务并行并在 worktree 合入主分支时，若触碰同个公共文件（如路由注册表或 `package.json`），可能会引发 Git 合并冲突，目前需打回返工或等人工介入。
- **演进方案**：
  - 合并冲突发生时，系统不直接报错，而是为该开发角色自动构建一个「冲突消解专用任务」；
  - 提示词注入冲突文件标记（`<<<<<<<` / `=======` / `>>>>>>>`），由开发 Agent 结合前后端意图自动解决冲突并跑单元测试，验证通过后自动完成提交，进一步降低人工介入频率。

### 3.4 可插拔外部编码执行器（Generic Harness，评估稿）

- **现状痛点**：内置 `builtin` 编码循环绑定自有 LLM 协议与内置工具沙箱，无法直接复用外部已成熟的编码执行器（Claude Code、Codex CLI 等）在 Git worktree 内完成「探索 → 编码 → 测试」，也无法让受限国产模型与顶级 CLI 编码能力互补。
- **演进方案**（详见 [`docs/design-generic-harness.md`](design-generic-harness.md)）：
  1. **权责分离**：Orcsy 继续负责任务调度、隔离、验收与落地；外部 Harness 只负责发现与编码，仅交付「工作目录改动 + 执行结果」；
  2. **可选旁路**：`runner: builtin | external` 逐项目/逐成员选择，默认 `builtin` 不变；无 Git、嵌套 Git 等无可靠单 worktree 隔离的场景首期拒绝外部运行；
  3. **结果真值**：退出码 0 ≠ 任务完成；`completed` 需结构化成功结论 + Orcsy 自行计算的可提交改动；硬预算、隔离、审查独立性无法保障时 fail closed 拒跑。

> **状态（2026-11-23 重估）**：评估稿，**尚未实施**；列为 P1 可选差异化能力，M0 安全基线先行，实施与 S 系配置/审查链路有交叉，须协调合并，不默认阻塞 1.0.0。四项产品决策已全部确认：**部署信任等级 = 首期只跑本机可信 CLI（A 档，OS/容器强隔离与远程 Harness 单列 P3）**；**预算/审查 = 不可计量/不可确认即 fail closed，关闭须显式配置表达**；**通用范围 = 白名单具名 adapter、不承诺零配置**；**首个验收 CLI = 假 CLI → Claude Code → Codex**。实施按 **M0（契约 + fail-closed 安全基线）→ M1（后端旁路）→ M2（配置与产品入口）→ M3（真实 CLI 逐名接入）** 推进，粗估 M0–M2 约 2–3 周、首个真实 CLI 另 1–2 周。

---

## 4. 核心演进方向三：质量闭环与测试资产沉淀

### 4.1 测试用例资产化（Automated Test Asset Accumulation）

- **测试工程师深化**：QA 不仅负责一次性黑盒联调验证，还鼓励在开启 `allow_test_scripts` 时，自动把手动发现的 Bug 复现步骤转化为持久化的端到端自动化测试脚本（如 Playwright / pytest / vitest 用例）；
- **回归测试集常态化**：项目后续任务每次执行 Review 审查或回归联调时，自动重跑这些历史沉淀的测试用例，防止系统在快速迭代中产生代码退化。

### 4.2 运行态日志与异常自动捕获转任务（Sentry / Log Watcher 集成）

- 监控开发服务（`dev_server`）或外部测试环境的运行时异常；
- 监听到未捕获异常或 5xx 告警时，自动组装堆栈并生成带 `[Bug]` 标签的 Markdown 任务注入项目任务队列，由小队自动排查修复。

---

## 5. 阶段规划与演进里程碑

```
┌────────────────────────────────────────────────────────────────────────┐
│  v0.22.0 当前里程碑（已交付）                                            │
│  - 多模型项目小组自由组合（PM、后端、前端、QA）                           │
│  - DAG 任务依赖引擎（depends_on 与上游交付摘要透传）                      │
│  - 强制 Worktree 沙盒隔离 + 安全落地主分支不默认提交（人工把关 Commit）    │
│  - QA 联调测试、report_bug 缺陷提单与回归测试闭环                        │
│  - 全局 agent_profiles 预设池与项目 team 双层配置                       │
│  - 任务内动态只读子代理并发探索（delegate_explore，提速 4~6 倍）           │
│  - 防死循环四重熔断（同文件读取拦截/连续只读熔断/物理轮数上限/上下文扩容）  │
│  - 登录密码 PBKDF2 密文存储与终端快捷重置（orcsy reset-password）         │
│  - Windows arm64 便携包 + 双架构命名规范对齐                             │
│  - Vue Router 4 标准化 Hash 路由 + 深度链接与浏览器历史支持               │
└──────────────────────────────────┬─────────────────────────────────────┘
                                   │
                                   ▼
┌────────────────────────────────────────────────────────────────────────┐
│  Phase 1：团队记忆深化与瞬时总线（近期，已交付 2026-11-17）               │
│  - 落地项目架构黑板报（ARCHITECTURE.md 协同维护与开工透传）              │
│  - 单需求批次跨 Agent 动态共享剪贴板（服务端口与动态 Token 透传）          │
│  - 任务详情页增加依赖前序成果一键查看与关联跳转                          │
└──────────────────────────────────┬─────────────────────────────────────┘
                                   │
                                   ▼
┌────────────────────────────────────────────────────────────────────────┐
│  已交付功能发布（2026-11-17 ~ 2026-11-21）                               │
│  - v0.26.0：首次安装 7 步引导动画、窄窗/移动端归档列表、看板响应提速、      │
│    全站三语残留清零                                                      │
│  - v0.27.0：llm.extra_body 扩展请求体 + 文本工具协议兜底                  │
│    （tool_protocol=text，解析器与推理输出互斥的中转可跑通完整任务）、      │
│    文本协议健壮性修复（双重转义/思考截断）、Docker 镜像内置 pytest、       │
│    用户指南 4.4.1 工具卷挂载与 env.vars 注入                              │
└──────────────────────────────────┬─────────────────────────────────────┘
                                   │
                                   ▼
┌────────────────────────────────────────────────────────────────────────┐
│  Phase 2：高级角色扩展与冲突自愈（中期，与 S 系并行）                     │
│  - 引入 DevOps 运维与 UI 视觉审查角色【P2】                             │
│  - 强化 Git 并发合并冲突自动 Rebase 与自愈机制【P1】                     │
│  - 看板提供可视化的 DAG 流水线节点图【P1】                               │
└──────────────────────────────────┬─────────────────────────────────────┘
                                   │  ※ 三项均已交付：0.30.0 冲突自愈 + DAG；
                                   │    0.31.0 devops/ui_critic/security
                                   │    扩展角色 + 空 worktree 自愈兜底。
                                   │
                                   ▼
┌────────────────────────────────────────────────────────────────────────┐
│  Phase 3：长期知识库 RAG 与全自动化资产沉淀（2026-12-21 提至 P1）      │
│  - 历史已完成任务向量检索与相似经验推荐【P1，依赖 S1 冻结任务格式】    │
│  - QA 联调自动化测试用例沉淀与全局回归套件【P1】                       │
│  - 外部监控告警自动捕获转待办 Bug【P1】                                │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 6 V1 可信流水线（已交付）

### 6.1 定位修正

方向从「可信单实例」收窄为：

> **能在断网内网、Windows 工作站上用国产模型跑完「拆单 → 开发 → 联调 → 审查 → 提交」的无人值守研发流水线，代码与密钥不出网。**

「可信」（留痕、幂等、预算、熔断）是支撑该定位的**工程底座**，不作为单独卖点：同类项目已把原子锁、预算硬闸、审批门、审计日志做成免费基线，Orcsy 的差异化在**离线零依赖、桌面形态、国产模型与镜像生态、出站脱敏、CDP 浏览器联调**。

### 6.2 改造项与顺序

顺序不可打乱：R1 是其余三项的证据基础。

| 编号 | 改造项 | 关键交付 | 里程碑 |
| --- | --- | --- | --- |
| R1 | 运行台账与回放 | 统一 `run_id`；`meta.json / events.jsonl / diff.patch / test.log / review.json / usage.json`；看板回放 | M1 |
| R2 | 幂等与断点续跑 | 任务指纹、带 TTL 心跳的租约、续跑决策表、提交前二次校验 | M2 |
| R3 | 预算硬闸 | token/成本上限；软停（项目日窗）+ 硬停（单任务）；`blocked + block_reason` | M3 |
| R4 | 熔断停机 | 连续失败/窗口失败率；项目级暂停、可解释横幅、人工恢复 | M4 |
| R5 | 写操作审计 | `logs/audit.jsonl`；登录、任务、设置、提交、API Key 全留痕 | M5 |
| R6 | 统一出口白名单 | 应用自身 HTTP 全经 `egress` 判定；子进程出网以审计与代理约束 | M5 |
| P2 | 只读聚合契约 | `GET /api/state/export`，不实现跨实例协调 | 预留 |

### 6.3 与现有能力的边界（不重造）

- **已有、只接入**：审查门（不通过不合并、返工上限）、任务 DAG、worktree 生命周期、脱敏、用量台账、登录/会话/失败锁定、启动恢复。
- **明确不改**：任务状态域（`open/in_progress/done/blocked/cancelled`）、`depends_on` 语义、端口与四种部署方式、Apache-2.0。**例外（2026-11-28）**：§8.3 #12 人类审批门需新增 `awaiting_approval` 状态（或在 `blocked` 上扩展 `block_reason`），属于对外契约变更，须按 S1/S3 做配置/API 兼容与文档同步，不静默改状态语义。
- **明确不做**：多实例/集群、SSO/外部 IdP；替换内核为 harness adapter（改为 `runner: external` 旁路）、自动回滚（保留 WIP 更可审计）。**内置本地账号/RBAC 已改排入 1.x（Phase 2D）**，用于替代共享密码的单人模型，但不做 SSO。

### 6.4 里程碑

| 里程碑 | 周期 | 退出标准 |
| --- | --- | --- |
| M0 基线冻结 | 第 1 周 | schema 评审通过；`tests/run_all.py` 全绿 |
| M1 运行台账 | 第 2–4 周 | 任意 `run_id` 可还原事件、diff、测试、审查与成本（已随 0.24.0 发布） |
| M2 幂等续跑 | 第 5–7 周 | 100 次扫描 1 次提交；三处崩溃注入 0 重复提交（已随 0.24.0 发布） |
| M3 预算硬闸 | 第 8–9 周 | 超限 1 轮内停止；`block_reason=budget_exceeded`（已随 0.24.0 发布） |
| M4 熔断停机 | 第 10–11 周 | 连续失败自动暂停且原因可解释、可人工恢复（已随 0.24.0 发布） |
| M5 审计与出口 | 第 12–13 周 | 写操作 100% 留痕；出口判定用例全绿（已随 0.24.0 发布） |
| M6 外部 harness（可选，未实施） | 独立排期 | 先以假 CLI 验证安全契约、builtin 行为不变；后续 M0~M3 见 [`design-generic-harness.md`](design-generic-harness.md)，与本表 V1 里程碑不混用 |

只有 8 周时：做 M0–M3，砍 R4 的自动恢复与 R6，保留 R5；P2 全部延后。

### 6.5 版本策略

V1 可信流水线 R1~R6 已随 **0.24.0** 发布；**0.25.0** 为 Phase 1 团队记忆
（架构黑板报 / 批次共享剪贴板 / 依赖成果跳转）与嵌套 Git 仓库人工把关提交的
功能发布；**0.26.0**（首装引导 / 看板提速 / 三语清零）与 **0.27.0**（文本工具
协议兜底 / extra_body / Docker 内置 pytest）均为已交付的体验与兼容性发布。
后续以 **§7 S1~S5 退出验证**和 §8 剩余工作排期；1.0 不按日历定，须以
**S1~S5 全部退出**（含正式金丝雀观察、配置 schema 冻结和全量回归）为门槛。

### 6.6 与 Phase 1~3 的关系

Phase 1/2 已交付主要功能；剩余工作以 §7 稳定化和 §8 四阶段质量/发布增强为主，
Phase 3 的知识召回、测试资产与运行异常转任务已提至 P1（2026-12-21），按子项分阶段交付。详细设计、数据模型、验收用例
与风险止损见 [`plan-v1-trusted-pipeline.md`](plan-v1-trusted-pipeline.md)。

---

## 7. 1.0 稳定化路线图（S1~S5）：1.0.0 的门槛工程

> 背景：V1 底座与 Phase 1 已交付，功能面已齐。**1.0.0 的语义是「向后兼容契约
> 生效」而非质量奖**——minor 升级保证配置/数据/API 向后兼容，补丁可安全替换
> 生产环境。门槛本质是「敢承诺不弄坏用户的配置与数据」，S1~S5 即为此而设
> （S=Stability，编号刻意避开 V1 已用的 M0~M6）。
>
> **2026-12-11 状态：1.0 暂不发布，本节 S1~S5 全部后置至路线的最后一段**，
> 退出标准与证据要求不变；只调整排期，不降低门槛（排期见 §8）。

| 编号 | 改造项 | 关键交付 | 退出标准 |
| --- | --- | --- | --- |
| S1 | 配置与数据格式版本化 | `config_version` 与显式迁移器已交付；现有 0.24/0.26 文件是构造回归夹具，含后续新增分区，不等同历史原始导出；直接设置服务往返已补测试 | 真实旧版配置与 HTTP 看板完整往返仍待补证，尤其可信 0.25 样本；不能以构造夹具和服务直调用替代端到端验收 |
| S2 | 升级演练 + 配置备份/恢复 | 升级前自动备份及 local/WebDAV/S3 目标已交付（0.28.0/0.33.0）；隔离目录模拟迁移/故障/恢复已覆盖，非真实 N-1 二进制升级 | N-1 → N 数据目录交接、失败恢复演练和 smoke 回归通过；完整安装/降级实测仍待补证，云目标扩展不作为 1.0 门槛 |
| S3 | 对外 API 契约成文 | `docs/api.md` 已交付；明确稳定端点集合与弃用流程 | 文档与实际认证/错误码一致，第三方按稳定端点可消费 |
| S4 | 生产金丝雀期 | live 实例连续 4–8 周跑真实项目 | 零数据丢失、零升级后人工修配置、无重复提交/预算越界；积累可审计证据 |
| S5 | 发布工程收尾 | Windows 签名已决定暂缓（个人自签证书不能建立公众信任）；本轮仅对最终附件做 SHA256 门禁、发布说明和手动恢复演练 | 支持窗口与安装验证仍待实证；签名出口未完成，未签名发布不得声称解决 SmartScreen |

### S4 生产观察记录（未开始，不能视为已完成）

S4 的退出标准要求正式生产实例连续观察 4–8 周。当前仓库仅记录观察方法和证据格式；没有把开发机验证、CI smoke、发布准备或短期试跑计入 S4 观察期。

**观察前置条件**

- [ ] 指定一个正式运行实例、负责人、开始日期和计划结束日期（4–8 周）。
- [ ] 固定运行版本、配置快照标识、项目范围和数据目录备份位置。
- [ ] 确认运行台账、审计日志、任务状态变更和提交记录可导出且可追溯。
- [ ] 建立每日或每个任务周期的观察记录，不采集 API Key、密码或任务正文中的敏感值。
- [ ] 明确缺陷升级联系人、暂停条件和恢复步骤。

**每次观察记录**

| 字段 | 记录内容 |
| --- | --- |
| 时间窗口 | UTC 起止时间、运行版本、实例标识 |
| 任务统计 | 新建、完成、受阻、取消、重试数量 |
| 数据完整性 | 配置、任务、运行台账、审计日志是否可读；备份是否可恢复抽查 |
| 升级结果 | 是否发生升级；是否需要人工重配；使用的包与 SHA256 |
| 提交与预算 | 是否有重复提交、重复执行、预算越界或异常熔断 |
| 缺陷与处置 | 事件编号、影响、证据链接、修复版本、回归结果 |

**S4 退出证据包**

- [ ] 连续 4–8 周的原始观察记录和汇总表。
- [ ] 零数据丢失的核对结果，包含抽样范围和备份恢复证据。
- [ ] 零升级后人工修配置的记录；如有例外，必须解释并判定退出失败或延长观察。
- [ ] 零重复提交、零预算越界的运行台账查询结果。
- [ ] 生产缺陷及修复的完整闭环；未关闭的 blocker 不得退出。
- [ ] 负责人签字或等价审批记录，以及最终版本和配置快照索引。

**当前证据备注（2026-11-24）**：CI 构建、SHA256 校验和 prepublish smoke（打包 CLI 安装依赖可能联网）只能作为发布工程证据，不能替代生产观察。S4 尚未开始，未形成连续观察数据，也未达到退出标准。

### S5 发布工程证据（待验）

- [ ] CI 构建生成七个预期附件及各自 `.sha256`，逐一校验文件名、大小和摘要；下载后再次校验且不含多余附件。
- [ ] Linux amd64 便携包解压后通过语法编译及打包 CLI `--version`；Windows 更新 zip 与 ARM64 便携 zip 的必要文件存在。
- [ ] Windows amd64 安装包、Windows ARM64 便携包、Linux amd64/arm64 便携包与 deb 在对应目标环境完成安装、启动、升级及手动恢复实测，附运行日志、版本和摘要。
- [ ] 发布说明引用对应 CHANGELOG 条目，明确未签名与 SHA256 的边界；支持窗口按最新 1.x minor、0.x 不回补执行。

当前记录覆盖工作流定义、本地静态检查和待补充的目标环境证据；CI 全量构建、真实目标环境安装/恢复和签名均未在本记录中实证。S5 退出与 1.0 门槛仍待审查。

**执行顺序**（S 系内部顺序；2026-11-30 起整体暂缓，排期见 §8）：先核实 S1–S3 的未闭合退出证据，同时完善 S5 未签名发布的
完整性校验和手动恢复演练；签名已暂缓，不能据此宣称 S5 退出或 1.0 门槛已全绿。
S4 覆盖最后一段日历时间，进入正式 1.0 金丝雀后仅接受经评估的缺陷修复。
四阶段质量/发布增强（§8）可在金丝雀前验证，但未完成的可选能力不得临时
加入冻结中的发布。S1–S5 全部退出后再发 **1.0.0**；此后按 semver 管理
配置/数据/API 的兼容性。

---

## 8. 剩余工作优先级（2026-12-04 重排，2026-12-09 增补任务源）

**2026-12-09 增补**：新增任务源需求（批量添加 + 禅道 / Azure DevOps），经 2026-12-10
确认排 **P2**（设计稿待评审，见 §8.7）；0.38.0 已交付的外部告警与分层循环护栏补登记
到 §8.2。任务源为单向导入、外部内容按不可信输入处理，不纳入 1.0 门槛。

**2026-12-11 重排（1.0 暂不发布）**：1.0 不再作为近期目标，**S1–S5 与发布出口证据
（S1–S3 核验、S4 金丝雀、S5 支持窗口、发布完整性与回退演练、阶段③默认强制）
统一移到最后（P3 后置）**，只在准备冻结 1.0 时再启动，周期与退出标准不变（见 §7）。
当时主线按「非 1.0 的未完成能力」排序：**0.40.0 发版 → Harness M3 收尾（Linux +
异常/停止验收）→ SEC-01 剩余（进程/端口事务、强隔离、人工回滚）→ 安全审查保留量
与默认门禁策略 → SEC-06 Windows 无 Docker 沙箱（条件启动）→ P2 任务源（M1 批量
添加可随时插入）**。1.0 之前不再把 S 系进度计入日常排期。
**2026-12-12 进展**：Harness M3 收尾已完成（Windows + Ubuntu 24.04 双端真实 CLI，
停止/异常退出/未登录/断网场景系统验收；见 [`design-generic-harness.md`](design-generic-harness.md) §8）；
SEC-01 收尾也已完成（进程/端口台账、自动清理、人工回滚入口；见 §8 P1 行与
[`design-transaction-sandbox.md`](design-transaction-sandbox.md)）。安全审查保留量与
默认门禁策略调优也已完成（`review.max_issues` / `security_fail_on`、独立安全审查节、
门禁证据上限；见 §8 P1 安全审查行与 [`design-quality-gates.md`](design-quality-gates.md) §11）。
审查可靠性三档（证据契约、申诉复核、人工逐条裁决、返工验证门禁）也已完成，见
§8 P1 审查可靠性行与 [`design-review-agent.md`](design-review-agent.md) §11。
**2026-12-12 发版**：0.40.0 已发布（审查证据/申诉复核/人工裁决/返工门禁、任务源 M1 批量添加与 MD 导入、手动停止任务可视化重新入队）。下一项为 **SEC-06（Windows 无 Docker 沙箱，条件启动）** 或 P2 任务源 M2（Task Source 抽象）。
**2026-12-13 发版**：0.40.1 已发布（嵌套仓库/单仓多项目技术栈探测，Ruby/Flutter/Swift/Scala/Elixir/Kotlin/Android 识别）。**0.41.0 分支准备**：SEC-06 Windows AppContainer MVP 已实现（项目/工具链 ACL、用户凭据隔离、无网络默认、Job Object、fail closed、看板配置），待发版。

**2026-12-15 增补**：基于 Claude 官方《subagent 折叠进主循环》实践文章的对标评估
（设计稿 [`design-agent-loop-assessment.md`](design-agent-loop-assessment.md)，逐项
分析见 §8.8）新增三项小需求：**OBS-03 委派效果遥测（P3）**、**模型升级提示词审计
（流程项，已随本批直接写入 release-checklist.md）**、**ECO-03 评测冷启动样例与多次
运行指引（P2 尾文档批次）**。编号已核全仓无占用。对标同时固化三条非目标护栏（不折叠
多角色、不按强模型删减提示词、不引入工具延迟加载），防止后续误读文章建议。

**2026-12-04 重排**：按「先可信、再效能、后体验」重排。P0 收敛为三项可信工作：
确定性质量门（VAL-01，与阶段② CI 门禁合并）、写操作/命令风险分级（SEC-02）、
命令不可信与最小权限（SEC-03）。原 P0 的 latest/stable、安全审查证据、通用 Harness
降为 P1（发布/差异化项，不阻塞 1.0）；SEC-01、CTX-01/02、ORC-01、OBS-01、
ECO-01/02 为 P1；CTX-03、VAL-02、ORC-02、OBS-02 为 P2。逐项分析见 §8.5。
**参考指标待实测**：外部文档中的 Token 下降约 20%、缓存命中 90%/95%、事务开销
不超过 20% 等均为参考目标，须在固定基准任务上实测后确定阈值，不直接写死为验收门槛。
**1.0 门槛不变**：S1–S5 仍须按 §7 全部退出才发 1.0.0；本次新增项不自动进入 1.0 门槛。
**2026-11-30 历史说明**：曾将人机协同与质量/差异化能力升为 P0、S1–S5 降为 P1 暂缓；
本次只调整新增项与质量/发布项的相对顺序，不改变 S1–S5 的退出标准。
**优先级不等于 1.0 门槛**：四阶段流程的 0/1/2 人审批、latest/stable 等仍须先设计和
定政策；不能静默改掉现有人工提交门。
**2026-11-28 新增 #11 / #12**：已实现并随 0.37.0 发布，保留作已交付参照；
#12 与合入前的风险审批（阶段②）分层，不互相替代。详见 §8.3。

| 优先级 | 待办 | 依赖与交付边界 |
| --- | --- | --- |
| P0 · 人机协同 ✅ 已实现 | 任务评论区与 @Agent 意见（#11） | **已实现**（2026-11-30）：任务级持久化评论线程（`tasks/.comments/<id>.jsonl`，随归档迁移）；`@成员` 触发独立只读 Agent 回帖；并发/每日上限、幂等续跑；每次运行进 RunLog，评论与审批留审计。未决政策的默认取值见设计文档 §2 |
| P0 · 人机协同 ✅ 已实现 | 任务级人类审批门（#12） | **已实现**（2026-11-30）：三态 `requires_human_approval` + 全局开关 `task_approval.enabled`（默认关），任务标注 > 全局开关；领取前挂起为 `awaiting_approval`（零 token、零 worktree）；同意/拒绝意见必填，API Key 不可代批；**批准凭证只放行一次**，返工/重新入队/编辑后重新审批；超时 `block / reject / remind`。见 [`design-task-comments-approval.md`](design-task-comments-approval.md) §3.2 |
| P0 · 人机协同 ✅ 已实现 | 项目群聊与 @指派（#13） | **已实现**（2026-12-03，随 0.37.0 发布）：项目卡片群组化；项目级群聊日志（`tasks/.chat/project.jsonl`）；消息 → 建任务，`@成员` 写入 `assignee` 定向指派（其余成员不可接取，底层 `_select_member_for_task` 零改动）；不 @ 走 PM 拆单；`/进度 @成员` 查进度。见 [`design-project-chat.md`](design-project-chat.md) |
| P0 · 风险审批 ✅ 已交付 | 合入前风险分级审批（阶段②） | Phase 0+1 与 Phase 2A/2B/2C 已随 0.36.0 交付：看板单人审批、GitLab/GitHub 审批工单、飞书/钉钉审批实例轮询、email 白名单 + 持久化 quorum + 签名回调/面板；2D 内置账号/RBAC 排入 1.x。设计见 [`design-risk-approval-phase2.md`](design-risk-approval-phase2.md) |
| **P0 · 质量门 ✅ 已交付（0.38.0）** | 阶段② 确定性质量门 + CI 门禁 + 结构化 AI 审核（VAL-01） | **已实现**（2026-12-04，**已随 0.38.0 发布**）：项目级 `ci`（默认关）在任务 worktree 的已提交成果上按序执行 lint/类型/构建/测试，必需步骤失败跳过 AI 审查走返工；`quality_gate`（VAL-01，默认关）检查幻觉依赖、未处理异步、重复块、复杂度跳变与明文密钥泄露，工作区模式（未自动提交）也生效，重要问题阻断；审查问题三分类 + 未处置重要问题强制不通过。结果入 runlog（`ci.json` / `quality.json`）。见 [`design-quality-gates.md`](design-quality-gates.md) |
| **P0 · 安全执行 ✅ 已交付（0.38.0）** | 写操作与命令风险分级执行（SEC-02） | **已实现**（2026-12-04，**已随 0.38.0 发布**）：全局 `operation_policy`（默认关）六档风险 + allow/ask/deny；deny 优先、内置高危命令始终拒绝；commit/merge 默认 ask、deploy 默认 deny，`full_access` 不绕过；风险与决策入 RunLog；看板「权限模式与环境」可编辑六档规则与 deny glob。风险档至少含：只读、测试、本地写入、提交、合并、部署；策略配置可版本化导出。见 [`design-operation-risk.md`](design-operation-risk.md) |
| **P0 · 安全执行 ✅ 已交付（0.38.0）** | 命令不可信与最小权限执行层（SEC-03） | **已实现**（2026-12-05，**已随 0.38.0 发布**；Windows 原生隔离见 P1 SEC-06）：Agent `run_command` 净化敏感环境变量（KEY/TOKEN/SECRET/PASSWORD/CREDENTIAL/AUTH，系统必需变量与 `env_allow` 保留）；可配置 `command_prefix` 套 bwrap/firejail 等外部沙箱；净化/前缀写入 RunLog `security_event`。见 [`design-exec-sandbox.md`](design-exec-sandbox.md) |
| **P0 · 凭据安全 ✅ 已交付（0.38.0）** | OS 凭据库 + `api_key_ref` 迁移（SEC-04） | **已实现**（2026-12-06，**已随 0.38.0 发布**）：`keyring`（Windows Credential Manager / macOS Keychain / Linux Secret Service）优先，headless 降级 0600 `secrets.json` 或 `ORCSY_SECRET_BACKEND=env`；全局/审查/项目/预设/小组成员 Key 启动时自动迁移，config.yaml 只存 ref；看板保存直接写凭据库，`/api/state` 只出掩码与后端状态。**不替代 Runner**，解决的是静态泄露而非 Agent 身份。见 [`design-credential-security.md`](design-credential-security.md) |
| **P0 · 执行隔离 ✅ 已实现** | 单个共享 Runner + LSP-in-Runner（SEC-05） | Docker Compose 固定一个 `orcsy-runner`，不按任务多开；Runner 只挂 `/projects`，`/data` 为空 tmpfs；`run_command` 与 LSP（multilspy）均走 Runner；Runner 不可用 fail closed。看板「高级执行」展示 Runner 健康（15s 缓存）；Runner 内 LSP 查询串行化并 30 分钟空闲回收。**2026-12-14 补齐 LSP 运行时版本矩阵**（`LSP_RUNTIME_MATRIX` 逐语言 server/运行时/安装指引 + 只读检测与版本探测 + `GET /api/lsp/matrix` + 启动失败报错接入矩阵；见 [`design-lsp.md`](design-lsp.md) §6）。镜像内各语言 server 预装与「LSP 运行时按需下载管理器」仍按 P2 |
| P1 · Windows 原生隔离 ✅ 已实现 | 无 Docker 场景的本地低权限执行沙箱（SEC-06） | **已实现（2026-12-13 MVP，2026-12-14 收尾）**：Windows 原生、未配置 Runner 时用 AppContainer SID 或低权限本地用户（每 run 重置随机密码）启动 `run_command`；项目目录授予 Modify，工具链目录/`grant_paths` 授予 Read+Execute；用户凭据库与 `%LOCALAPPDATA%` 未授权不可读；Job Object 绑定进程树（可配内存/活动进程上限），输出走 `%PUBLIC%\OrcsySandbox` 并在命令结束清理；网络三档 off/full/allowlist（域名/端口经 WFP 过滤，动态会话自动回收，GUID/ABI 已与官方头文件核证）；看板「高级执行」可配置并有「清理沙箱痕迹」一键回收 ACL/临时目录/profile/本地用户。需要 `SeAssignPrimaryTokenPrivilege`（通常管理员），不可用时 fail closed，绝不回退同用户。见 [`design-exec-sandbox.md`](design-exec-sandbox.md) §6 |
| P1 · 安全执行 ✅ 已实现 | 事务性沙盒（SEC-01） | **MVP 已实现**（2026-12-05，默认关）：任务级事务记录 worktree 基线；任务取消/执行异常可按配置回滚文件（reset + clean，保留 tasks/AGENT.md）、记录临时服务；事务 ID/回滚结果入 RunLog 与 `transaction.json`。**2026-12-12 收尾**：新增进程/端口台账（`run_command` 进程组、`dev_server_*`、浏览器、外部 Harness、Runner 内命令），commit/rollback 时终止并校验端口释放；POSIX `start_new_session`+`killpg`，Windows `taskkill /T`（best effort）；事务记录持久化 work_root/branch/isolation/run_id，支持 `GET /api/task/transaction` 预览与 `POST /api/task/rollback` 人工回滚（看板运行记录内按钮、审计、RunLog `transaction_manual_rollback`）；修复 `rollback_failed` 仍删 worktree 的 bug；无法建立事务时写 `transaction_skipped` 原因。强隔离仍复用 Runner 容器 / `command_prefix`，**不新增每任务容器/命名空间**。见 [`design-transaction-sandbox.md`](design-transaction-sandbox.md) |
| P1 · 上下文成本 ✅ 已实现 | 代码图谱索引与搜索范围锁定（CTX-01） | **已实现（v2）**（2026-12-06）：多语言符号（Python/JS/TS/Vue/Go/Rust/C#/Java/Kotlin/C/C++/PHP/Ruby/Swift/Scala/Dart 等）、类方法作用域、本地导入依赖图、mtime/size 增量磁盘缓存与项目级覆盖；`code_map` 支持 `imports/dependents`；其他常见源码后缀先进入路径索引。见 [`design-code-graph.md`](design-code-graph.md) |
| P1 · 上下文成本 ✅ 已实现 | 稳定前缀与 KV Cache 友好提示词（CTX-02） | **已实现（v2）**（2026-12-06）：通用输出/结束协议前置，`# 角色` 之前形成跨项目共享前缀；`prompt_cache` 记录 prefix/shared hash；用量页展示缓存命中率；新增固定基准（500 行指南下 96.68%，目标 ≥95%）。见 [`design-prompt-cache.md`](design-prompt-cache.md) |
| P1 · 编排 ✅ 已实现 | 动态重规划触发器（ORC-01） | **已实现（v2）**（2026-12-06）：计划快照、三类触发、下游阻断、次数上限；新增 `GET /api/replan` 与看板「重规划历史」弹窗；项目级 `replan` 部分覆盖全局。见 [`design-replanning.md`](design-replanning.md) |
| P1 · 可观测性 ✅ 已实现 | 成本、质量、返工闭环指标（OBS-01） | **已实现（obs-2）**（2026-12-06）：新增任务 `created_at`/`finished_at`、等待时间、人工修订时间、可验收补丁数与审查问题采纳/误报率；单位合格补丁成本改为「done 且有 commit 或审查 pass/skipped」；看板指标卡/趋势图保留。见 [`design-metrics.md`](design-metrics.md) |
| P1 · 评测 ✅ 已实现 | 盲测评测资产（ECO-01） | **已实现**（2026-12-05）：`eval.yaml` 冻结任务/基线/验收/评分与 blind/heldout 划分；`orcsy eval` 执行验收命令并生成成功率、分组、人工修订/等待时间与口径报告；heldout 标注 `tuning_used` 拒绝加载。见 [`design-evaluation.md`](design-evaluation.md) |
| P1 · 评测 ✅ 已实现 | 评测工件可导出（ECO-02） | **已实现**（2026-12-05）：`--export` 导出报告/清单/工具 schema/策略快照/提示词模板/运行轨迹（脱敏）/复现说明/SHA-256 校验和；看板「评测」页支持清单预览、后台生成报告、结果查看、下载报告 JSON 与导出工件包（验收命令受项目命令白名单约束）。见 [`design-evaluation.md`](design-evaluation.md) |
| P1 · 发布 ✅ 已实现 | latest/stable 更新通道（阶段④） | **已实现**（2026-12-05）：`update.channel`（默认 latest）——latest 取最高版本 Release，stable 取说明标注「发布通道：stable」的最新 Release，无标记明确报错；在线检查改拉 Release 列表，附件/架构/SHA256 流程不变；手动导入仍可升降级；设置页可切换；`build/release.py --channel stable / --promote` 只改说明不重构建。见 [`design-update-channel.md`](design-update-channel.md) |
| P1 · 安全审查 ✅ 已实现 | 安全审查与完成证据、日志回放（阶段①②） | **已实现**：离线密钥扫描、CVE 显式状态、完成证据、独立确定性安全审查轮（默认开启）与按 Agent 消息级回放（`/api/runs/detail?agent=`）已落地。**2026-12-12 调优**：新增 `review.max_issues`（默认 100，严重度优先保留，任务正文/返工输入不再无限增长）与单次门禁 200 条证据上限（verdict 仍按完整问题集计算，summary 注明未列出条数）；新增 `review.security_fail_on`（默认 `major` = 密钥 + CVE 阻断，`blocker` = 仅密钥阻断、CVE 提示），独立于项目 `quality_gate.fail_on`；安全审查结论写入独立「## 安全审查结果」节并纳入指纹系统节（修复覆盖「## 审查结果」的 bug）；安全审查通过摘要作为机器证据进入 AI 审查提示词，避免重复报告。见 [`design-quality-gates.md`](design-quality-gates.md) §11 |
| P1 · 审查可靠性 ✅ 已实现 | 审查证据契约、申诉复核与返工回归门禁 | **2026-12-12 实现**：blocker/major 必须附 `criterion`+`evidence`（或 `repro_command`），缺失自动降级（`review.require_evidence`）；执行 Agent 可通过 `finish.review_disputes` 申诉，审查模型复核，无 `rebuttal` 的重复申诉项降级；人工可在看板运行详情逐条接受/驳回（`POST /api/task/review/disposition`，写回 `review.json`、审计/事件/进度，全部驳回后一键重新入队）；返工轮强制成功 test/build/lint/typecheck 证据（`review.require_rework_verification`，`review_no_tests` 豁免），审查提供复现命令时系统复跑核验（`review.verify_repro`）。见 [`design-review-agent.md`](design-review-agent.md) §11 |
| P1 · Harness ✅ M3 已通过 | 通用 Harness M0→M3 + Claude Code / Codex 双端验收 | **M0/M1 已实现（2026-12-05）**：`orcsy/integrations/harness.py` 提供绝对路径/argv、`shell=False`、最小环境、JSONL 单终结事件、超时/停止杀进程树、输出上限、脱敏与 fail-closed 预检；顶层 `harnesses` 注册表 + 项目/成员 `runner`/`harness`；`TaskExecutor` external 分支把 CLI 结果映射回既有审查/提交/落地链路，改动真值由 Orcsy 重算，claims 指纹含 Harness 摘要；假 CLI 端到端测试通过。**M2 已完成（2026-12-10）**：项目设置可选执行器/Harness、设置页可视化编辑 `harnesses` 注册表（可切换 JSON，含本机 CLI 一键检测预设，安装版同样支持）、中英文说明；项目小组成员可单独覆盖执行器/Harness（留空继承项目），生效摘要回显最终执行器；项目非 Git、含嵌套仓库、未启用每任务 worktree、未注册 Harness 或非代码角色时前端禁用 external 并说明原因。**M3 首验（2026-12-11）**：Windows 真机 Claude Code 2.1.341 与 Codex CLI 0.166.0 经 `orcsy/harness_adapters/` 协议桥完成真实编码任务，均可自行执行单测；Orcsy 重算 diff 后安全合入。**M3 收尾（2026-12-12）**：Ubuntu 24.04.5 真机 Claude Code 2.1.220 / Codex 0.166.0 通过完整 TaskExecutor 任务（146.7s / 25.4s），停止 8s 内 cancelled 且无残留进程，异常退出 0.8~7.3s error，未登录 2.7s/14.2s error，断网由 150s 超时兜底且无假完成；新增 `--claude-home` 隔离凭据目录、stderr 错误行回填摘要、`tests/test_harness_adapters.py` 与可复跑 `tools/harness/m3_acceptance.py`。**剩余**：Gemini/OpenCode 与远程 Harness/强隔离（P3 轨道），不阻塞 0.40.0 |
| P2 · 进度状态外化 ✅ 已实现 | 进度状态外化（CTX-03） | **已实现（2026-12-17）**：新增 `orcsy/tasks/state.py`（`<tasks_dir>/.state/<id>.json`，version 1 + revision/updated_at + 原子写/进程锁 + checkpoint 上限 20）；每轮工具进度映射 phase（exploring/editing/testing/debugging/planning）并与任务 Markdown 解耦；执行启动/恢复/收尾与中断恢复自动写回；新增只读工具 `read_task_state` 与任务提示词中的紧凑 Externalized Progress State 摘要（断点续跑/上下文压缩后按需读取，不重放历史）；`tests/test_task_state.py` 覆盖并发写、版本、摘要边界与工具。 |

| P2 · 审查发现验证 ✅ 已实现 | LLM 审查定位调整与审查发现验证（VAL-02） | **已实现（首版+统计）**（2026-12-06）：文件/行号核实、未核实展示、审查裁剪；OBS-01 `review_issues` 聚合采纳率/误报率（结构性代理）；结果随 `review.json` 留档 |
| P2 · 智能并行、写入单线程 ✅ 已实现 | 智能并行、写入单线程（ORC-02） | **已实现（2026-12-17）**：新增 `orcsy/runtime/candidates.py`——WIP 提交登记为候选补丁（`<tasks_dir>/.candidates/<id>.json`：branch/base/head/files/role/parallel_group/run_id），`MergeCoordinator` 与 worktree setup 共用 ProjectAgent 的同一把合并锁串行执行共享分支写入；合入前校验候选 task_id/branch/head 来源，不一致拒绝并阻断；合并/冲突/阻断/异常决策写入候选及 `.candidates/decisions.jsonl`（递增 coordinator_step、target_head、原因）；发 RunLog `candidate_created` / `merge_decision` 事件；并行波次写入 `parallel_group`；`tests/test_orc02_coordinator.py` 覆盖并发单写、来源拒绝、冲突/异常账本与提交登记。 |

| P2 · 模型路由能力检查 ✅ 已实现 | 模型路由能力检查（OBS-02） | **已实现（2026-12-17）**：新增 `orcsy/llm/model_capabilities.py` 维护上下文窗口/最大输出/工具调用协议/输出稳定性标签；执行前按任务正文+指引估算上下文需求并检查工具与最小输出；不足则拒绝（`blocked + block_reason=capability_mismatch`），未知模型输出稳定性或 text 工具协议显式降级记录但不静默换模型；路由决策写入 `<tasks_dir>/.routes/decisions.jsonl` 与 RunLog `model_route`；跨模型重跑写 `model_switch` 事件（from/to model、原因、run_id 可区分）；`tests/test_obs02_model_routing.py` 覆盖标签、allow/degrade/reject、拒绝阻断与切换留痕。 |
| P2 · 可观测性 ✅ 已实现 | Agent 行动轨迹外化（OBS-04，暂定） | **已实现（2026-12-18）**：新增 `orcsy/activity/__init__.py` 进程内 `ActivityRegistry` / `ActivityHandle`（最多 200 Agent、每 Agent 最近 20 步、完成后保留 5 秒 recent；目标/摘要脱敏截断，不展示思考正文与完整工具输出）；LLM 循环模型等待与工具开始/完成、执行器阶段（CI/质量门/安全审查/审查/提交/合入/落地/风险审批/审批等待）、审查 Agent 独立行、子代理独立活动与父子关联 + RunLog `subagent_started`/`subagent_finished`；新增 `GET /api/activity`（鉴权同 `/api/state`，纯内存无磁盘 I/O，支持 `project`/`include_recent`/`max_steps`）；Dashboard 顶部「Agent 行动轨迹」面板独立 2s 轮询（页面隐藏暂停/失败退避/本地计时/展开最近步骤/三语/移动端）；`tests/test_activity.py` 与 `tests/e2e_web.py` 覆盖。见 [`design-agent-activity.md`](design-agent-activity.md) §15 |

| P2 | 云下发 UI（HTML OTA，阶段④的可选通道） | 先定资产/确认应用/恢复内置界面的产品决策；只从用户配置的更新源、默认关闭，先实现运行时覆盖并核验兼容矩阵、SW、回滚和发布源信任边界；不承诺后端热修，不能绕过 latest/stable 发布政策 |
| P1（2026-12-21 由 P2 提至）· 外部知识引用 ✅ 已实现 | QA 测试资产、外部知识引用、历史召回与运行异常转任务 | **外部知识引用（轻量引用注入）已实现（2026-12-21）**：新增项目级 `knowledge_refs`（本地文件/目录 + 公网 http(s) URL，最多 50 条，含路径/URL/ID 校验与 YAML 字节往返）、`orcsy/agent/knowledge.py` 与只读工具 `read_knowledge(id)`（本地路径沙箱、目录有界列表、URL 复用 egress/SSRF 逐跳校验与 HTML 转文本，20k 截断）；任务与审查系统提示词仅注入轻量索引（`# External Knowledge References`，描述 200/整节 8000 截断，动态尾部不破坏缓存前缀，`PROMPT_CACHE_VERSION=2026-12-21.v6`）；工具纳入 `EXTERNAL_CONTENT_TOOLS`（不可信声明、注入扫描、taint）与只读策略；`GET /api/state` 暴露 `knowledge_refs`，`POST /api/project` 缺键保持/显式清空，URL 主机自动派生 egress 白名单；看板项目设置「外部知识引用」区块与三语 i18n；配置样本、`tests/test_knowledge_refs.py`、`docs/design-knowledge-references.md` 与双语用户指南 §10.37/官网指南同步。**其余子项未实现**：QA 测试资产沉淀、历史任务召回、运行异常转任务分别依赖可运行测试门禁、出网控制/格式冻结、部署监控；完整 RAG 与资产沉淀按子项分阶段推进；不自动进入 1.0 门槛。见 [`design-knowledge-references.md`](design-knowledge-references.md) |
| P2 | 文本协议 think 区兜底解析、功能开关/一键版本回滚 | 先防排练性调用误执行；开关须兼容配置迁移，版本回滚须先验证包与配置可降级边界 |
| P2 · 开发者体验 🚧 未实现 | LSP 运行时按需下载管理器 | Windows 原生模式优先检测系统 Node/Go/Rust/JDK/.NET；缺失时用户显式选择下载固定版本便携运行时，SHA256/签名校验、License 展示、离线导入/卸载/回滚；Docker 模式不下载 Windows 运行时 |
| P2 · 任务源 ✅ M1–M6 已实现 | 批量添加 + 禅道 / Azure DevOps 任务源接入 | **M1 已实现（2026-12-12）**：`POST /api/task/batch-create` + `POST /api/task/import-markdown` + 项目卡片「批量添加」对话框；逐行标题 + 优先级下拉、「+ 添加一行」、MD 文档导入（frontmatter title/首个 H1 识别标题、其余写入正文）、单行 ≤200 字、单次 ≤200 行、标题归一化去重（现有/批内/可选归档）、`dry_run` 预览、部分成功不回滚；兼容纯文本列表/行首 `[P1]` 导入；审计只记行数/文档数与开关。**M2 内核已实现（2026-12-15）**：`orcsy/task_sources/`（Provider 协议 + 注册表 + 配置清洗 + 导入器 + 统一同步入口）、项目级 `task_sources` 配置节与字节级往返、凭据只存 SecretStore 引用（看板保存时入库，`/api/state` 零明文）、现有 repo 明文 token 启动自动迁入 SecretStore、出网白名单按来源 base_url 派生、任务源定时同步并入现有拉取循环（失败退避上限 1 小时）、`POST /api/project/task-sources/{test,scopes,sync}`；自检 `tests/test_task_sources.py` 9 组。**M4 Azure DevOps 适配器已实现（2026-12-15）**：`azure_devops.py`（PAT Basic 认证、项目列表 continuationToken 分页、WIQL 状态/类型白名单 + 引号加倍转义、workitemsbatch ≤200 分批、Priority 1~4→P1~P4 且标签 P0~P4 优先、关闭项过滤、api-version 7.1→6.0 自动回退、三种 base_url 形态）+ `html_md.py` 内置 HTML→Markdown（剥离 script/style、链接协议过滤、嵌套列表/表格/代码块）；`options.api_version`/`mapping.priority` 入内核清洗；契约测试 `tests/test_azure_devops.py` 8 组（离线 mock）+ 2026-12-16 真实实例验收通过（Azure DevOps 组织 eom-official / 项目 orcsy-test：测试连接/列项目/预览/导入/去重，标签优先级与验收标准映射正确）。**M5 前端来源管理已实现（2026-12-16）**：项目设置「任务来源（第三方面板）」区块（来源列表/类型/凭据留空保持/测试连接/列出项目选 scope/状态·类型·Area·Iteration·负责人过滤/拉取间隔与上限/API 版本/启用/需人工审批）、项目卡片「同步任务」下拉（拉取 Issues / 各来源 / 全部来源；看板与项目两视图同款）、同步预览弹窗（复选框/全选/导入选中/结果摘要与行级错误）、已存来源测试/选面板按 source.id 回查已存凭据不重输；三语 i18n 47 键 + 桌面/390px 移动端浏览器实测通过。**M6 已实现（2026-12-16）**：`docs/api.md` 补 task-sources 三端点与 `task_sources` 变更语义；双语用户指南新增 §10.36 第三方任务源（官网 guide/guide-en 同步拼接 + TOC 刷新）；`tests/config_samples/config-task-sources.yaml` 配置样本；安全复核（导入正文剥离保留 `<!-- orcsy:... -->` 系统节标记、`credential_ref` 仅系统生成拒手填、脱敏/注入/SSRF 复核记录入设计稿 §8）。**M3 禅道适配器已补做（2026-12-16）**：`orcsy/task_sources/zentao.py`（注册名 `zentao`、短键 `zt`）支持 REST API v1（18.x+），API Token 或 `账号:密码` 登录换 Token（内存缓存、401 自动重登，请求带 `Accept-Language` 兼容默认语言为空的实例）；`list_scopes` 按对象返回执行（task，parent=项目名）或产品（story/bug）；拉取任务/需求/Bug（需求逐条取详情映射 spec+verify→「验收标准」节，Bug steps HTML→MD），默认 task 只拉 wait/doing、story/bug 排除 closed，支持状态白名单与负责人（`@Me`）；单执行项目任务列表按 `execution` 校验回落 `/tasks?search=1`；离线契约测试 `tests/test_zentao.py` 7 组 + 临时 Docker 禅道 23.0 开源版真实实例验收通过（task 单执行/多执行、story、bug 全链路 + `tools/zentao_acceptance.py`）；M5 前端补禅道对象（task/story/bug）与执行/产品 scope 字段及三语 i18n。**M1–M6 已全部完成**。单向导入，不写回外部面板、不做附件/评论同步；外部内容按不可信输入处理，可选强制人工审批。见 [`design-task-sources.md`](design-task-sources.md) §11 |
| P2 · 评测冷启动 ✅ 已实现 | 起步 eval 样例与多次运行指引（ECO-03） | **已实现**（2026-12-15）：`templates/eval.yaml` 起步清单（2 个填好示例 + 8 个占位槽，含 blind/heldout 语义、`tuning_used` 红线与「10 个黄金样例即可起步」口径注释）；新增 `GET /api/eval/template`，看板评测页「复制起步模板」按钮一键复制存为项目根 `eval.yaml`；评测页提示与双语用户指南补「同一清单至少完整执行 2 次再下结论，一过一败按失败处理」；随附模板进自检 `tests/test_evaluation.py`（防清单格式漂移）；官网 guide/guide-en 已同步。见 [`design-agent-loop-assessment.md`](design-agent-loop-assessment.md) §6 |
| 流程 · 发布治理 ✅ 已生效（2026-12-15） | 模型升级提示词审计（流程项，零代码） | 已随本批写入 [`release-checklist.md`](release-checklist.md)「Before tagging」条件项：默认/推荐模型档或 harness preset 默认模型变更、或单次发布内角色提示词新增规则 ≥3 条时，发布前审计一次（为旧模型写的防错指令是否仍必要、规则冲突/Frankenprompt、输出协议与 `finish` 语义一致、`guide_max_chars` 阈值合理性），结论留档 CHANGELOG 或设计稿附录。见 [`design-agent-loop-assessment.md`](design-agent-loop-assessment.md) §5 |
| P3 | Codex 及后续具名 adapter、远程 Harness/OS 强隔离 | Claude Code 证实契约后用 Codex 检验抽象；Gemini/OpenCode、强隔离和远程接入分别估算，不宣称任意 CLI 零配置 |
| P3 | OneDrive/SharePoint、只读聚合契约 | Graph provider 与现有 S3 协议不同；模型档位 UI 已实现（全局/项目/预设/成员/审查，仅对支持厂商模型显示）；`GET /api/state/export` 按需启动 |
| P3 · 可观测性 🚧 未实现 | 委派效果遥测（OBS-03） | 唯一新增记录点：`tool_delegate_explore` 完成时补写 runlog `delegation` 事件（子代理数、逐子代理轮数/耗时/token、结论长度；不改 usage 存储格式）；metrics 口径 `delegation_usage` / `delegation_token_share` / `post_delegation_exploration_rounds`（委派后主 Agent 手动只读探索轮数中位数，结构性代理信号）；指标页「委派」卡 + 有委派/委派后大量手动探索/无委派三类样例单测。v2 路径级 `delegation_path_overlap` 视 v1 数据再定，未立项。见 [`design-agent-loop-assessment.md`](design-agent-loop-assessment.md) §4 |
| **P3 · 最后（1.0 出口，1.0 暂不发布）** | S1–S3 退出证据核验 + S4 金丝雀 | 真实旧配置迁移/升级恢复/API 契约核对；正式 4–8 周真实任务观察，发现缺陷优先修复而非继续叠功能；**排在所有非 1.0 工作之后**，退出标准不变 |
| **P3 · 最后（1.0 出口，1.0 暂不发布）** | S5 发布支持窗口与发布验证（签名暂缓） | CHANGELOG 已有规范；当前未签名，SHA256 仅防损坏不认证发布者；支持窗口/安装验证待实证，签名出口仍未完成；随 S1–S4 一起后置 |
| **P3 · 最后（发布主线）** | 合入前在最新已验收基线重测（阶段③） | 已实现项目级 opt-in + 显式 argv 门禁、隔离候选/超时/白名单/停止；小组 stage 候选包含已落地增量且拒绝额外脏工作区；**默认强制**与真实项目并发验收随发布主线后置，opt-in 能力已可用 |
| **P3 · 最后（1.0 出口，1.0 暂不发布）** | 发布完整性与回退演练 | 校验最终附件摘要、演练手动恢复；更新通道/上一可用版本恢复和 SW 缓存后续设计；自签名与公众发布者信任不等价，不以同源 SHA256 认证身份；随 S5 后置 |

### 8.1 执行顺序与交叉约束

0. **先收凭据安全（P0，2026-12-06 新增）**：SEC-04 把 LLM/更新源/仓库 token
   从 `config.yaml` 迁入 OS 凭据库，配置只保留 `api_key_ref`；Runner 继续作为默认
   执行边界，不因凭据加密而关闭。凭据库解决静态泄露，Runner 解决 Agent 执行；
   两者必须同时存在。见 [`design-credential-security.md`](design-credential-security.md)。
1. **先立质量门（P0，✅ 已实现未发版）**：阶段② CI 门禁（项目命令）与 VAL-01 内建
   确定性检查合并实施，再收口结构化 AI 审核。顺序为「项目命令门禁 → 内建规则 →
   LLM 审查」；质量门 FAIL 时 LLM 审查不得直接给出通过。与风险审批、人工提交门分层，
   不默许“机器通过即自动合并”。见 [`design-quality-gates.md`](design-quality-gates.md)。
2. **再收安全执行层（P0）**：SEC-02 先定风险档与拒绝优先策略，SEC-03 在同一策略
   语义上落最小权限执行；SEC-01 事务性沙盒在隔离技术选型与 SEC-03 基线明确后接入。
   三项都会触及 approvals / tools_cmd / config / egress / audit，按「策略 → 执行 →
   事务」串行集成；默认策略须安全评审，不能静默收紧或放松现有命令白名单。
3. **同步推进效能项（P1，按改动面分组）**：CTX-01/02 共享提示词与 LLM 循环，
   先代码图谱再稳定前缀；ORC-01 需要计划快照，与 DAG/团队编排串行；OBS-01 在
   RunLog/用量之上补闭环指标。所有比例指标先在固定任务集上实测，不以单次运行
   下结论，也不把参考值写成硬门槛。
4. **评测闭环（P1）**：ECO-01 先冻结任务/基线/验收/评分与留出集，ECO-02 再补
   可导出工件与脱敏；依赖 OBS-01 的指标口径与质量门的可复现证据，排在效能项之后。
5. **发布与差异化（P1，可与 P0 并行但不得抢改动面）**：latest/stable 先定通道
   与晋级政策；安全审查证据与日志回放补强；Harness 按 M0→M1 假 CLI→M2 配置/UI
   →M3 Claude Code 首验单独推进。它们与质量门/审查/RunLog 共享文件时串行集成。
6. **1.0 门槛不变（2026-12-11 起整体后置）**：S1–S3 核验、S5 签名与支持窗口、
   阶段③合入前重测、发布完整性演练统一排到所有非 1.0 工作之后；**1.0 暂不发布，
   不排期**，待准备冻结时再按 §7 退出标准执行，不因后置而降低标准。本次新增
   P0/P1/P2 项不自动纳入 1.0 门槛。开始正式金丝雀后不再混入未验收新能力。
7. **UI OTA 最后**：发布通道与回退规则就绪后再开；UI OTA 默认关闭，
   不用于掩盖需后端修复的缺陷。

**待定产品政策**：阶段②“低风险 0 人/高风险 2 人”是否真的改变提交权限；
阶段④ latest/stable 如何标记、谁批准晋级与默认通道；UI OTA 选清单还是 tag、
确认还是自动、是否提供重置命令/按钮；**#11** `@` 可触发的 Agent 范围（仅本项目
小组 / 可跨项目）、单任务并发与每日预算、意见是“仅建议”还是可阻断任务；**#12**
审批人范围（项目 owner / 指定人类账号 / 后续 RBAC 角色）、超时默认值与到期动作
（阻断 / 自动拒绝 / 仅提醒）、拒绝后回到 PM 重拆还是直接终止、批量拆单是否支持
批量审批。未决项只安排设计/试点，不写作已确认承诺。
**2026-12-04 新增待定项**：SEC-02 风险档与「拒绝优先」的默认策略由谁审批；
SEC-03 最小权限基线（网络、可写路径、敏感环境变量）；SEC-01 隔离技术选型与
回滚边界；VAL-01 首版语言与规则集；CTX-01 首版支持语言与索引更新方式；
ORC-01 重规划次数/成本上限；OBS-01「单位合格补丁成本」与人工返工率的统计口径；
ECO-01 首批盲测任务与验收测试维护人；ECO-02 脱敏规则与工件格式版本。
Phase 3 的知识召回、测试资产与运行异常转任务已提至 P1（2026-12-21）；1.0 仍按 §7 出口标准判定，不按日历。

### 8.2 已交付参考

0.33.0 已交付存储集群：`orcsy/storage/__init__.py` Local/WebDAV/S3 provider、
`storage_targets` 注册表与 `archive` 分区（CONFIG_VERSION 1→2 迁移），
`backup-config --target` / `restore-config --target` / `archive-project` CLI，
以及看板备份/归档操作；OneDrive/SharePoint（Graph）后置。此前的提交身份、
完成声明校验、逐角色协议、冲突自愈、DAG 与扩展角色亦已交付。设计与落地
边界分别见 [`design-storage-backup.md`](design-storage-backup.md)、
[`design-release-quality-gaps.md`](design-release-quality-gaps.md)、
[`design-generic-harness.md`](design-generic-harness.md)、
[`design-dashboard-ota.md`](design-dashboard-ota.md)。

0.38.0 已交付运维与稳定性增强：外部告警（SMTP 邮件与 Webhook，7 类事件、
事件级开关、冷却/重复提醒、SecretStore 凭据与出网白名单，默认关闭）、分层循环护栏
（`orcsy/runtime/loop_guard.py`，同参数/同结果/窗口内重复/轮询工具四维，只读与轮询豁免）、
任务看门狗与执行状态保护、配置热重载（保存即生效；host/port 与手改 config.yaml 仍需
重启）、跨平台命令引导，以及嵌套仓库提交说明、升级结果标记等修复。告警设计见
[`design-alerts.md`](design-alerts.md)，护栏设计见 [`design-loop-guard.md`](design-loop-guard.md)。

### 8.3 新增需求（2026-11-28，已于 2026-11-30 实现）：任务评论区与任务级人类审批

> 实现落地见 [`design-task-comments-approval.md`](design-task-comments-approval.md)。
> 以下为原始需求描述，保留作验收对照；其中「意见是仅建议还是可阻断」按**仅建议**实现，
> 「拒绝后去向」按**转受阻、可重新入队且会再次审批**实现，其余未决项的取值见设计文档 §2。

#### #11 任务评论区（支持 @ 项目小组任意 Agent）

- **目标**：在任务维度提供持久化评论线程，人类与 Agent 异步讨论；人类可 `@`
  项目小组任意成员/角色征求独立意见，不打断正在执行的任务。
- **数据模型**：评论按任务 sidecar 持久化（如 `tasks/.comments/<task_id>.jsonl`，
  随任务归档迁移），字段含 `id / task_id / author{type:human|agent|system, id, name}
  / body(markdown) / mentions[] / reply_to / run_id / created_at`；append-only。
- **入口**：看板任务详情评论流 + `@` 补全（项目 team 成员与角色）；API
  `GET/POST /api/tasks/{id}/comments`；未读与通知接入现有通知通道。
- **@Agent 触发**：解析 mention → 队列化独立只读 Agent 运行（不占任务执行锁、
  不改文件），注入任务目标 + 当前 diff + 最近 N 条评论 + 被 `@` 角色提示词；
  结果作为 Agent 回复写回评论流；同一 mention 幂等去重。
- **约束**：只读（禁 git 写与文件修改）；单任务并发上限与每日预算；敏感值脱敏；
  评论进 RunLog/审计；断网可用；`@` 未知成员明确报错。
- **验收**：人类评论 `@` Agent 后限定时间内出现回复且工作区无改动；并发受限；
  重复投递不重复回复；重启后评论持久、归档可查；无密钥泄漏。
- **依赖**：任务模型/存储、看板、Agent 运行时、通知、masking、RunLog。

#### #12 任务级人类审批门

- **目标**：PM 拆单后，对需要人类决策的任务阻断执行，等人类审批（附意见）后
  再放行，避免“拆完就跑”。**只有任务显式要求或全局开关打开时才等待**，二者都
  未开启则按普通任务直接执行。
- **触发条件（优先级：任务标注 > 全局开关）**：任务 frontmatter
  `requires_human_approval` 为三态——
  - `true`：无论全局开关如何，都阻断等待；
  - `false`：即使全局开关打开也不等待（任务级显式豁免）；
  - 未标注：继承全局开关 `task_approval.enabled`（默认 `false`）。
  PM 拆单时可逐任务标注；未标注的任务跟随全局开关。
- **字段**：任务 frontmatter `requires_human_approval: true | false`（缺省 = 继承）；
  全局配置 `task_approval.enabled: false`（默认关）。可选 `approval_assignees`
  （默认项目 owner/指定人类账号）。审批人身份模型与风险审批 2D 账号/RBAC 共享，
  先落最小可用范围。
- **状态机**：满足触发条件时：`open → awaiting_approval → in_progress`（同意）
  / `blocked`（拒绝）/ `cancelled`（撤销）；等待期不消耗 token、不创建 worktree。
  不满足触发条件时保持原状态直接执行，不产生审批记录。
- **流程**：调度器拾取任务 → 检测标记 → 写持久化审批请求 → 看板/API 展示待审批
  与评论线程 → 人类同意/拒绝（意见必填）→ 同意恢复执行，拒绝置 `blocked` 并
  记录意见 → 超时按配置策略处理。
- **与风险审批的边界**：本门在**执行前**（任务级，判断“做不做/怎么做”）；风险
  审批在**合入前**（变更级 quorum）。两者独立记录、可同时开启，不互相替代。
- **验收**：四种组合判定正确——任务 `true` 必等、任务 `false` 必不等（即使全局开）、
  未标注跟随全局开关；不等待的任务不产生审批记录、直接执行；等待中的任务不执行
  工具、无 token 消耗；同意后从原状态继续；拒绝后不合入；意见入库并在任务文件/
  评论展示；超时动作可配置；重启后待审批可恢复；审计事件完整。
- **依赖**：#11 评论区（承载意见）、任务模型/调度器、看板、通知、审计、恢复机制。
  新增 `awaiting_approval` 属于任务状态域与 API 契约变更，须按 S1/S3 做兼容与
  文档同步（见 §6.3）。

### 8.4 新增需求（2026-11-30，已于 2026-12-03 实现）：项目群聊与 @指派

> 设计见 [`design-project-chat.md`](design-project-chat.md)。以下为原始需求描述，保留作验收对照；
> 群聊定位、查进度触发方式、入口形态等未决项按设计文档 §10 的默认取值实现。

#### #13 项目群聊（项目卡片群组化 + @ 定向指派）

- **目标**：把每个项目卡片改为「聊天群组」形态，一个项目 = 一个群组；人类在群组里发消息
  派发任务，`@成员` 指定该成员为任务唯一执行者，未 `@` 时走现有项目小组模式（PM 拆单）。
- **数据模型**：项目级 append-only 聊天日志（如 `tasks/.chat/project.jsonl`），记录结构与 #11
  评论同构（`author{type,id,name} / body / mentions[] / kind / task_id / created_at`）；`kind`
  新增 `task_created` / `progress` / `system`。**任务文件复用现有 `assignee` 字段，不新增字段**。
- **消息语义**：确定性解析（无 LLM 意图分类）——默认建任务；抽取标题（去祈使前缀与 `@mention`）；
  单个 `@成员` → 写 `assignee` 定向指派；多个 `@` → 建任务 + 逐成员征求只读建议（复用 #11）；
  未知成员整条拒绝；单兵模式 `@agent` 落空串防无人接取。
- **入口**：新增独立路由 `/group/:project`（仿 `/commit` 子页）+ 卡片群组化（头像/成员/最后消息）；
  API `GET/POST /api/project/chat`；输入 `@` 展开成员列表供选择（复用 `TaskComments.vue` 补全正则，与后端 `_MENTION_RE` 一致）。
- **与 #11 边界**：项目群聊是「派单」入口，任务级讨论仍在 #11 评论区；两者共享 `@` 解析、互不替代。
- **验收**：`@Frontend` → 建任务且 `assignee=frontend` 且其它成员不可接取；不 @ → `assignee` 空路由 PM；
  `@PM` → `assignee=pm`；多个 @ → 建任务且逐成员触发只读建议；未知成员拒绝；单兵模式任务可被正常接取；
  日志 append-only、重启可读、审计留痕不记正文。
- **依赖**：#11 的 mention 解析（`parse_mentions`/`mention_candidates`）、`task_service.create_or_update_task`、
  `task_model.set_task_file_assignee`、看板路由与轮询、审计。M3 进度查询复用任务文件 `## 执行进度`。

### 8.5 纳入需求（2026-12-04）：可信执行、上下文成本与评测闭环

> 来源：《Orcsy 优化需求分析文档》v0.1（外部评审草案，2026-12-04 纳入）。
> 本节只做**对照分析与路线图排期**，不改变既有对外契约；每个 SEC/CTX/VAL/ORC/OBS/ECO
> 项在进入开发前仍须单独设计与评审。文档中的参考指标均为待实测目标，不作为硬性承诺。

#### 8.5.1 对照分析结论

- **新增能力（14 项）**：SEC-01/02/03、CTX-01/02/03、VAL-01/02、ORC-01/02、OBS-01/02、
  ECO-01/02。
- **与既有工作合并（不重复建设）**：
  - **VAL-01 与阶段②质量工作流合并**：「独立 CI 门禁 + 结构化 AI 审核」负责项目命令
    与语义审查，VAL-01 增加内建确定性检查（幻觉依赖、未处理异步、上下文退化产物）。
    两层都产出可复现证据，质量门 FAIL 时 LLM 审查不得直接通过。
  - **SEC-02 扩展现有风险审批**：复用 `risk_approval`/`approvals` 的审批与审计骨架，
    从「合入前变更级风险」扩展到「操作级风险」（只读/测试/本地写入/提交/合并/部署）；
    两者并存，不互相替代。
  - **SEC-03 叠加在命令白名单之上**：白名单与审批门仍是前置层，本项增加最小权限
    执行（网络、可写路径、敏感环境变量）与安全事件，不替换白名单。
  - **OBS-01 基于 RunLog/用量台账**：补闭环指标，不新建第二套账本。
  - **ORC-02 复用现有隔离**：团队 worktree 隔离与合并锁可直接复用，新增候选补丁
    管理与单写协调。
  - **CTX-03 与任务进度/RunLog 的边界**：已有任务文件进度与运行台账；本项重点是
    **对话上下文**不随进度反复更新而膨胀，不是再建一份进度存储。
- **保持既有结论**：本阶段不追求完全无人值守自动提交、不替代人工最终合入审批、
  不承诺所有语言与构建系统、不把参考指标直接作为硬门槛。
- **不建议照搬的部分**：0/2 人审批、部署自动执行涉及提交权限与生产变更，须先定
  政策；盲测样本量有限时结论必须标注置信边界；参考指标只在固定基准任务上对比。

#### 8.5.2 逐项对照与交付边界

| 编号 | 名称 | 与现有能力的关系 | 关键验收（可复现） | 依赖 |
| --- | --- | --- | --- | --- |
| SEC-02 | 写操作与命令风险分级执行 | 现有合入风险审批只覆盖变更级；本项覆盖操作级风险档，拒绝优先，提交/合并/部署须策略检查或人工批准 | 风险用例中提交/合并/部署无法绕过审批；拒绝优先可配置验证；每次高风险操作可追溯审批人、时间与策略版本 | approvals / config / audit / 审批 Provider |
| SEC-03 | 命令不可信与最小权限执行层 | 现有命令白名单 + 审批门是前置层；本项增加最小权限执行与安全事件 | 恶意命令测试集中越权访问敏感路径/外网/非必要端口被拒绝或隔离；安全事件关联任务与 Agent；基线可导出/回滚 | SEC-02 策略语义、egress、tools_cmd |
| SEC-01 | 事务性沙盒 | 新增；Worktree 只隔离文件，端口/服务/进程未隔离 | 高危命令测试集可拦截并回滚文件/进程/端口/临时服务；失败后仓库状态可校验；RunLog 可追溯；开销实测记录（参考 ≤20%，非首版硬门槛） | SEC-03、隔离技术选型 |
| VAL-01 | 确定性质量门 | 与阶段② CI 门禁合并；CI 跑项目命令，本项跑内建 AI 漂移规则 | 缺陷测试集检出幻觉依赖/未处理异步/退化产物；输出可复现；质量门 FAIL 时审查不得直接通过；误报率记录 | CI 门禁、review 提示词、完成证据 |
| CTX-01 | 代码图谱索引与搜索范围锁定 | 新增；替代盲目全仓搜索的前置步骤 | 固定基准任务 Token/输入 Token 可量化下降（参考 ~20%，以实测为准）；缓存命中不低于基线（参考 90%+）；探索轮次不上升；索引可重建/失败降级 | 工具层、提示词、缓存观测 |
| CTX-02 | 稳定前缀与 KV Cache 友好提示词 | 新增；调整现有提示词结构，不改变任务语义 | 团队基准缓存命中可量化提升（参考 95%+，以实测为准）；模板可导出、前缀变更版本化；动态后置不造成歧义 | prompts / llm / usage |
| CTX-03 | 进度状态外化 | 与任务文件进度/RunLog 部分重叠；重点是对话上下文外化 | 长任务对话上下文不随进度更新单调膨胀；状态可从文件恢复、支持断点续跑；缓存前缀不被频繁破坏 | task_model / runlog / agent loop |
| VAL-02 | 审查定位调整与审查发现验证 | 扩展结构化审查；确定性门后只审语义 | 发现展示前核对文件/行号/上下文；未核实的不作为确定结论；采纳率/误报可统计；不重复确定性门 | review、VAL-01 |
| ORC-01 | 动态重规划触发器 | 新增；依赖 DAG/计划快照 | 假设失效用例触发重规划并阻止错误沿 DAG 传播；单任务失败且下游有效时不误触发；原因与前后计划差异可追溯；次数/成本受限 | scheduler / task_model / DAG / team |
| ORC-02 | 智能并行、写入单线程 | 复用 worktree 隔离与合并锁；新增候选补丁协调 | 共享分支无多 Agent 并发写；合并冲突可追溯到候选补丁与协调步骤；并行不降低可合并率（基准验证） | worktree / merge lock / team |
| OBS-01 | 成本、质量、返工闭环指标 | 基于 RunLog/用量台账补指标 | 指定批次可查看成本/返工率/P95；扩容对比固定任务与代码基线、报告可导出；吞吐升但返工率恶化能明确提示；口径文档化 | runlog / usage / task / commit |
| OBS-02 | 模型路由能力检查 | 新增能力标签与路由检查 | 能力缺失时不静默换模型；降级/拒绝原因可查；同一任务跨模型执行记录可区分 | llm / config / usage |
| ECO-01 | 盲测评测资产 | 新增；独立于日常任务 | 至少一份可复现盲测报告；含任务集/基线/评分/成功率/人工修订与等待时间；留出集未参与调参；可用于评审决策 | 质量门、OBS-01、仓库任务筛选 |
| ECO-02 | 评测工件可导出 | 基于 RunLog/导出能力扩展 | 一次盲测可导出完整工件包（任务/用例/提示模板/工具 schema/策略/轨迹/补丁）；第三方可按说明复现；导出前脱敏；格式版本化 | ECO-01、runlog、release |

#### 8.5.3 建议排期批次

- **批次 A（P0）**：质量门——CI 门禁 + VAL-01 内建规则 + 结构化审查收口。
- **批次 B（P0）**：SEC-02 风险分级 → SEC-03 最小权限；SEC-01 在隔离选型与 SEC-03
  基线明确后接入。
- **批次 C（P1）**：CTX-01 代码图谱 → CTX-02 稳定前缀 → ORC-01 动态重规划 →
  OBS-01 闭环指标。
- **批次 D（P1）**：ECO-01 盲测资产 → ECO-02 工件导出（依赖批次 C 的指标口径与
  批次 A/B 的可复现证据）。
- **批次 E（P1）**：latest/stable、安全审查证据与日志回放、通用 Harness（与 A–D
  不同改动面时并行，不抢同一批接口）。
- **批次 F（P2）**：CTX-03、VAL-02、ORC-02、OBS-02。
- **1.0 门槛**：S1–S5 不变；批次 A–F 不自动进入 1.0 门槛。

#### 8.5.4 不纳入 / 需政策先行

- **部署自动执行**：SEC-02 只定义风险档与审批，不默认执行部署；是否接入部署须
  单独立项并评审生产权限。
- **0/2 人审批改变提交权限**：仍按既有政策讨论，不在本批静默改变提交权限。
- **完全无人值守自动提交**：非目标。
- **参考指标的硬阈值**：外部文档中的固定比例仅作为实测参考，不作为验收门槛。

### 8.6 2026-12-06 安全架构重排（凭据 + 执行隔离）

**背景**：Codex / Claude Code / MiMo Code 等本机开发工具常见做法是 OS keychain
或 0600 `auth.json`，其目标是防凭据落盘/备份/日志泄露，不是防 Agent 执行任意
代码。Orcsy 是无人值守编排器，`run_command` 与提示词注入面更大，不能只靠
“Key 加密”替代执行隔离。

**组合结论**：

```text
OS SecretStore      → Key 不落 config/backup/log
单个共享 Runner     → run_command 与 LSP 看不到 /data
Windows 本地沙箱    → 无 Docker 时的执行隔离替代
LSP 运行时管理器    → Windows 原生按需下载，不默认静默安装
```

**优先级重排**：

| 优先级 | 工作 | 理由 |
| --- | --- | --- |
| **P0 ✅** | SEC-04 OS 凭据库 + `api_key_ref` + 迁移 | 已落地：直接消除 config.yaml 明文 Key；与 Runner 正交 |
| **P0 ✅** | SEC-05 单个共享 Runner + LSP-in-Runner 硬化 | 已落地：健康状态、fail-closed 回归、LSP 空闲回收；不按任务多开 |
| **P1 ✅** | SEC-06 Windows 无 Docker 本地低权限沙箱 | **已实现（2026-12-13 MVP，2026-12-14 收尾，随 0.41.0 发布）**：AppContainer / localuser 低权限执行、WFP 三档网络、Job Object 进程树、看板配置与清理入口；无 Docker 场景不再缺失本地隔离 |
| **P2** | LSP 运行时按需下载管理器 | 体验项，依赖 SecretStore/Runner 基线；不支持静默安装全部运行时 |
| **P2/P3** | 短期 token / 远程凭据代理 | 进一步降低长期 Key 风险，但需服务端与策略支持 |

**执行顺序**：

1. ~~先做 SecretStore（P0）~~ ✅ 已完成，Runner 继续作为默认；
2. ~~再做 Runner/LSP 健康与回收验收（P0）~~ ✅ 已完成；
3. ~~Windows 无 Docker 沙箱（P1）只在明确支持该场景时启动~~ ✅ 已实现（2026-12-14 收尾，随 0.41.0 发布）；
4. LSP 运行时下载（P2）最后做，避免在凭据未收口前扩大安装面。

**明确不做**：

- 不把自研 AES 密钥与密文放同一目录；
- 不把 OS keychain 当执行沙箱；
- 不默认关闭 Runner；
- 不为每个任务启动独立 Runner；
- 不默认静默下载全部语言运行时。

**待决策**：headless SecretStore 降级方式（0600 文件/环境变量/外部 Secret 服务）；
Windows 无 Docker 是否正式支持；LSP 下载源与签名策略；是否引入短期 token/远程
凭据代理；迁移失败时拒绝启动还是明文告警运行（安全模式建议拒绝启动）。

### 8.7 新增需求（2026-12-09，P2）：批量添加与第三方 DevOps 任务源

> 设计稿：[`design-task-sources.md`](design-task-sources.md)（状态：**待评审**，
> 尚未开始编码，目标 0.46.2+）。本节只登记范围、优先级与边界；未决项取值以设计
> 文档 §11 的确认结果为准。

**背景与目标**：现有任务来源只有手写任务文件与单个仓库 Issues 导入。新增两类：

1. **批量添加（M1）**：对话框逐行填写标题 + 选择优先级（「+ 添加一行」追加），也可一次导入单个/多个 `.md` 文档（自动识别 frontmatter title 或首个一级标题为任务标题、其余为正文），一次创建多个任务，逐行返回 created/skipped/errors，部分成功不回滚；API 同时兼容纯文本列表/行首 `[P1]` 导入；
2. **外部任务源（Task Source）**：项目绑定多个第三方面板，按需/定时拉取指定面板或
   列表的未完成事项，生成标准 `tasks/*.md`。首批适配**禅道（REST API v1，仅 18.x+）**
   与 **Azure DevOps（Cloud / Server）**；Trello 因纯云无自托管已移出首批。

**优先级：P2，不阻塞 1.0**。理由：设计稿待评审，§11 尚有 6 项待确认决策（禅道实际
版本/子路径、是否回写状态、是否支持 CSV/Excel、凭据迁移、同步入口合并、插件化）；
外部正文直接进入 Agent 提示词，须按不可信输入处理，安全复核通过后再实施。

**2026-12-15 更新**：§11 六项已全部拍板（无禅道实例 → Azure DevOps 先行、禅道暂缓；
单向；不做 CSV/Excel；SecretStore + repo token 迁移；入口合并；M7 不纳入），设计稿
状态转为「M2–M6 设计定稿」，实施顺序 M2 → M4（ADO）→ M5 → M6，剩余约 10.5~12.5 人日。
M1（批量添加）已于 2026-12-12 随 0.40.0 发布。

**2026-12-16 更新**：M3 禅道适配器已用临时 Docker 禅道 23.0 开源版实例补做完成并验收
（无需用户提供禅道实例）；M1–M6 全部落地（M1 随 0.40.0 发布；M2、M4、M5、M6、M3 代码
尚在工作区未提交）。

**里程碑与工作量**（单人顺序开发，M1 可与 M2~M4 并行）：

| 阶段 | 内容 | 人日 |
| --- | --- | --- |
| M1 | 批量添加（API + 服务 + UI + 测试） | 2~3 |
| M2 | Task Source 抽象、配置/SecretStore/egress/调度改造、导入内核 | 3~4 |
| M3 | 禅道适配器 + 契约测试 + 真实实例验收（2026-12-16 完成） | 2~3 |
| M4 | Azure DevOps 适配器 + HTML→MD + 契约测试 | 2.5~3 |
| M5 | 前端来源管理（绑定/测试/选面板/预览勾选/同步）+ 三语 i18n | 2.5~3 |
| M6 | 文档、示例配置、回归与安全复核 | 2 |
| **合计** | 不含 M7（插件化任务源，视第三方需求再排期，8~12 人日） | **14~18 人日** |

**明确不做（一期）**：任务状态/评论回写外部面板（保持单向导入，与现有 Issues
语义一致）；附件下载、评论同步、字段全量镜像；禅道 18.x 以下旧接口；外部用户 →
Orcsy 角色的自动映射（仅可选手工映射表，二期）。

**安全边界**：凭据只进 SecretStore，`/api/state`、审计与错误信息一律脱敏；
`base_url` 只允许 http(s) 且拒绝带用户名的 URL，来源主机自动加入 egress 白名单；
导入正文沿用来源横幅 + 20k 截断，不执行正文指令，可选按来源写入
`requires_human_approval: true`；同步/绑定操作写审计（来源 ID、导入/跳过数量，
不记正文与凭据）。

**风险登记**：禅道版本差异与子路径（测试连接探测版本并明确提示 + 契约测试 +
临时 Docker 禅道 23.0 真实实例验收；其余版本待用户实例回归）；ADO 正文 HTML 转换保真度不足（保留原文链接 + 截断提示）；
轮询触发平台限流（间隔下限 60s、单次上限、429/Retry-After 退避）；删除导入任务
后被重新导入（与 Issues 行为一致并写入文档，二期可加已导入索引）。

### 8.8 纳入需求（2026-12-15，P2 尾/P3）：Agent 主循环对标评估的增量项

> 设计稿：[`design-agent-loop-assessment.md`](design-agent-loop-assessment.md)（状态：
> **设计定稿，未实现**；流程项的 checklist 条目已入库）。来源：Claude 官方文章
> 《Building agents: when to fold subagents into your main agent loop》（2026-12-15
> 评估）。编号已核：OBS-03/ECO-03 全仓无占用。

**背景与结论**：对标的文章主张「单 agent 循环 + skills 渐进披露 + 按意图分组工具 +
eval 先行」常在质量/成本/延迟上双胜多 subagent 编排，并给出保留 subagent 的三条硬条件
（可测上下文膨胀退化、用完即弃的并行上下文、工具选择困难/指令冲突）。逐条对标后 Orcsy
现有机制与之高度同构（技能索引 + `read_skill` 渐进披露、`delegate_explore` 即「subagent
作为主循环工具」的迁移基线且深度锁死 1、loop_guard/budget/只读熔断/沙箱的 harness 层
设限、/commit 人工治理、ECO-01/02 评测基建、默认激活 21 个工具未到 30~50 退化阈值），
架构方向无需调整；增量收敛为三项小需求，明细见 §8 表行。

**优先级与理由**：

- **ECO-03 → P2 尾（文档批次）**：零/低代码（`templates/eval.yaml` 起步样例 + 用户
  指南双语文案 + 看板评测页提示），独立无依赖，直接降低用户评测冷启动成本；
  **已随 2026-12-15 当日实现**（含 `/api/eval/template` 端点、复制按钮、自检与官网
  同步，见 §8 表行）；
- **OBS-03 → P3**：委派尚无遥测数据，先小成本补 v1 三指标，为后续委派指引调整提供
  基线；改动面 ~4 文件（tools_task/subagent/metrics/看板），任意维护窗口可插入，
  不与 P2 大件（任务源 M2~M6、LSP 运行时管理器）抢主线；
- **流程项 → 已生效**：零代码，checklist 条目已随本批写入
  [`release-checklist.md`](release-checklist.md)「Before tagging」，不占排期。

**明确不做（对标护栏）**：不把 PM/后端/前端/QA 折叠为单 agent——按文章三条保留判据
逐条验证均成立（每任务独立上下文用完即弃、并行波次需可丢弃上下文、审查轮依赖
fresh eyes 且 SEC-06 已做成员级互斥），多角色流水线 + 人工把关是产品形态而非
org-chart 复制病；不按更强模型整体删减角色提示词（文章 80% 删减是单一强模型前提，
Orcsy 定位任意模型接入）；不引入 tool search/工具延迟加载（默认激活 21 < 30~50
阈值，逼近时重估）。

**风险与依赖**：三项互不依赖可拆开单分支交付；ECO-03 触及双语用户指南时须同步
website 再生成流程；OBS-03 的 v2 路径级精化（`delegation_path_overlap`）视 v1
数据再定，未立项。
