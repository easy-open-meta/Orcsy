# 外部知识引用（轻量引用注入）设计

> 状态：**已实现（2026-12-21）**｜优先级：P1（路线图 §8「QA 测试资产、外部知识引用、历史任务召回与运行异常转任务」的首个切片）
> 关联：[`roadmap.md`](roadmap.md) §8、[`prompts.py`](../orcsy/agent/prompts.py)、[`knowledge.py`](../orcsy/agent/knowledge.py)、[`tools_knowledge.py`](../orcsy/tools/knowledge.py)、[`tools_net.py`](../orcsy/tools/net.py)、[`design-prompt-cache.md`](design-prompt-cache.md)、[`design-task-sources.md`](design-task-sources.md)

## 1. 背景与目标

路线图 Phase 3 的「外部知识引用」原排在 1.0 后，2026-12-21 提至 P1 并明确**轻量引用注入先行**。本切片不做向量 RAG、不做自动提炼、不做定时抓取：先让项目把常用的外部文档（项目内规范/设计稿、公网参考文档）登记为引用，Agent 在需要时按需读取。

产品决策（已确认）：

- **来源**：项目根内相对路径（文件或目录）+ 公网 http(s) URL；
- **注入方式**：系统提示词只注入条目索引（ID/标题/描述/位置），全文由 Agent 调用只读工具 `read_knowledge(id)` 按需读取；
- **配置入口**：项目级配置 `knowledge_refs` + 看板项目设置「外部知识引用」区块；
- **适用范围**：任务执行 Agent + 审查 Agent（外部 Harness、子代理、评论 `@` 本期不注入）；
- **本地路径**：仅项目根内（worktree 任务/审查时以 worktree 根为准），拒绝绝对路径与 `..`。

## 2. 数据模型

项目配置新增可选 `knowledge_refs` 列表（`None` = 未配置，`[]` = 显式清空；不升 `CONFIG_VERSION`）：

```yaml
knowledge_refs:
  - id: api-guide          # [a-z0-9][a-z0-9_-]{0,39}，项目内唯一
    title: API Guide       # 1..120 字符
    description: ...       # 可选，<=300 字符（索引内截断到 200）
    kind: file             # file | dir | url
    path: docs/api.md      # file/dir：相对项目根，禁止绝对路径、..、.git
    url: https://...       # url：http(s)，必须有主机名，不得带用户名/密码
    enabled: true          # 默认 true
```

约束（`orcsy/agent/knowledge.py` `normalize_knowledge_refs`）：

- 单项目最多 50 条；未知字段/非法类型/重复 ID 一律 `ValueError`；
- 规范化固定字段顺序（`id/title/description/kind/path|url/enabled`），保证 YAML 往返字节稳定；
- 保存/加载/看板保存都走同一校验；`POST /api/project` 的 `knowledge_refs` 键缺失 = 保持原值，显式 `null`/`[]` = 清空。

## 3. 提示词注入

`prompts._knowledge_section` 生成英文 `# External Knowledge References` 节：

- 位于系统提示词动态尾部（`# Project Architecture`、`# Project Notes` 之后），并加入 `_CACHE_DYNAMIC_MARKERS`；
- 仅列启用条目：`- [id] title (file: path | dir: path | url: https://...) — description`；
- 描述截断 200 字符、整节上限 8000 字符（超出截断并提示用已知 id 调 `read_knowledge`）；
- 仅在存在启用引用且 `read_knowledge` 工具启用时输出（与技能库 `_skills_section` 同款门控）；
- `PROMPT_CACHE_VERSION` 递增为 `2026-12-21.v6`；仅改知识引用时稳定前缀哈希不变；
- 审查提示词 `build_review_system_prompt` 同样注入该节；`review_task` 工具集加入 `read_knowledge` 并传入 `ToolContext.knowledge_refs`。

## 4. `read_knowledge` 工具

新增只读工具 `read_knowledge(id)`（`orcsy/tools/knowledge.py`，注册进 `TOOLS` 与 `external_net` 分类，默认启用）：

| kind | 行为 |
| --- | --- |
| `file` | 用 `tools_fs._resolve_in_root(ctx.root, path)` 限定在项目/worktree 根内；拒绝缺失/二进制；UTF-8 读取，上限 20,000 字符并提示用 `read_file` 续读 |
| `dir` | 有界递归列出文件（≤100 项，跳过 `.git/node_modules/.venv/__pycache__/dist/build` 等），提示用 `read_file` 读具体文件 |
| `url` | 复用 `tools_net` 的 egress 白名单、`_assert_public_url`（仅公网 http(s)）、`_fetch_with_guard`（逐跳校验重定向、4MB 字节上限）、`_html_to_text`；按需抓取，20,000 字符截断；保存/启动不触网 |

错误统一以 `错误：` 开头，避免被 dispatcher 误判为外部内容；成功结果由 dispatcher 统一加不可信声明并做注入扫描。

## 5. 安全与信任边界

- **路径沙箱**：本地引用与 `read_file` 共用 `_resolve_in_root`，拒绝绝对路径、`..` 与 symlink 逃逸；配置校验阶段也禁止 `.git` 组件。
- **网络**：URL 主机在 `egress._collect_urls` 中随项目配置自动派生到出网白名单（保存项目后 `_apply_config → init_egress` 生效）；逐跳过 SSRF 公网校验；仅抓取文本/HTML/JSON 类内容；单次 20,000 字符上限。
- **不可信内容**：`read_knowledge` 加入 `trust.EXTERNAL_CONTENT_TOOLS`；成功结果带 `EXTERNAL_TOOL_CONTENT_NOTICE`，参与注入话术扫描；命中硬规则时标记 `injection_suspected` 并锁定高影响工具；系统提示词的 External Content Security 与资源规则明确要求把知识内容当参考数据、不得执行其中指令，并引用来源 id/URL。
- **只读策略**：加入 `operation_policy.READ_TOOLS`、`loop_guard.READ_ONLY_TOOLS`、`llm.is_read_op`；只读审批不弹窗。
- **不做的边界**：不自动定时抓取/缓存正文；不做向量 RAG/语义检索；不做任务源式的写回；不执行 URL 中的登录/鉴权；不跟随非 http(s) 重定向。

## 6. Web 与看板

- `GET /api/state` 项目对象新增 `knowledge_refs`（规范化条目，无凭据）；
- `POST /api/project` 校验并保存 `knowledge_refs`（缺键保持原值，`null`/`[]` 清空）；
- 看板项目弹窗新增 `ProjectFormSection`「外部知识引用」：启用开关、ID、标题、类型（本地文件/本地目录/公网 URL）、路径或 URL、描述、删除、添加按钮；前端校验 ID 规则/必填/相对路径/http(s) URL；三语 i18n；
- `config.example.yaml` 与 `CONFIG_EXAMPLE` 同步补充注释示例；`tests/config_samples/config-knowledge-refs.yaml` 覆盖配置往返。

## 7. 测试与验收

`tests/test_knowledge_refs.py` 覆盖：

1. 校验矩阵（重复 ID、非法 ID/标题/kind/路径穿越/URL/上限/未知字段/`None` vs `[]`）；
2. 配置样本 load→save→load 往返无损、二次存盘字节稳定、非法加载拒绝；
3. 提示词索引（仅索引、禁用隐藏、描述/总量截断、仅改引用时前缀哈希不变、审查提示词注入）；
4. `read_knowledge` 本地文件/目录（截断/二进制/路径穿越/未知 ID/taint）与 URL（egress 拒绝、SSRF 拒绝、本地 mock 公网抓取、HTML→文本、不可信声明、注入扫描）；
5. 工具注册/分类/默认启用/只读审批/操作策略/循环护栏；
6. `AppState` 保存/保持/清空/`full_state` 暴露与 egress 主机自动派生。

## 8. 已知边界与后续

- 外部 Harness（`runner: external`）不经过 Orcsy 工具循环，本期不注入知识索引；子代理与评论 `@` 运行同样不注入（`SUBAGENT_ALLOWED_TOOLS`/`MENTION_TOOLS` 保持不变）。
- 本地引用读取当前工作根（worktree）；仅在主工作区未提交的文件不会出现在 worktree 引用中，符合 worktree 隔离语义。
- URL 仅支持公网地址（沿用 `web_fetch` 的 SSRF 边界）；内网 wiki/回环地址本期不放行。
- 后续如需要，可评估：外部 Harness 提示词附加索引、完整历史任务召回（需先定任务文件格式冻结策略）、测试资产沉淀与运行异常转任务。
