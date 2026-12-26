# 代码图谱索引（CTX-01）设计（v1）

> 状态：**v2 已实现（多语言符号 + 作用域 + 导入图 + 增量缓存 + 项目级覆盖）**｜2026-12-06
> 关联：[`roadmap.md`](roadmap.md) §8（P1 上下文成本）、[`code_graph.py`](../orcsy/code_graph/__init__.py)、
> [`tools_codegraph.py`](../orcsy/tools/codegraph.py)

## 1. 定位

Agent 的传统探索是「全仓 grep → 逐个 read_file」，Token 与轮次浪费大。CTX-01
建立一个低成本代码图谱：文件、符号（类/函数/方法）与导入关系；Agent 先用
`code_map` 查询锁定候选文件，再只读命中文件。

非目标：完整 LSP/调用图、类型推导、跨语言语义分析。v1 只做「找得到、范围小」。

## 2. 索引内容

| 维度 | 首版 |
| --- | --- |
| 文件索引 | 全部文本/代码文件（受后缀、大小、数量上限约束） |
| 符号索引 | Python（AST：类/函数/方法/导入）、JS/TS/Vue（正则：class/function/箭头函数/导入） |
| 其他语言 | 只进路径索引（Go/Rust/C#/Java 等符号后续接入） |
| 跳过 | `.git`、`node_modules`、`dist/build/out/bin/obj/target/vendor`、虚拟环境、缓存目录、二进制文件 |

上限：单次 5000 文件（可配 100~20000）、单文件 512 KB（可配 16~4096）、
单文件最多 400 符号；超出截断并在概览里标注。索引按任务上下文惰性构建一次，
失败自动降级为提示（不阻断任务）。

## 3. 工具 `code_map`

| 参数 | 说明 |
| --- | --- |
| `query` | 符号名/类名/函数名或文件路径片段；留空返回顶层目录概览 |
| `kind` | `auto`（默认）/ `symbol` / `file` |
| `limit` | 最多返回 1~50 条，默认 20 |

输出：命中文件 + 行号 + 符号类型，附「只读取下列文件，不要全仓展开」提示。
每次带 query 的查询写 RunLog `code_search`（query/kind/hits/files/graph_files），
便于评估搜索范围与命中率。工具仅在 `code_graph.enabled=true` 时对 Agent/审查
Agent 开放；关闭时从工具集移除。

## 4. 配置

```yaml
code_graph:
  enabled: false
  max_files: 5000
  max_file_kb: 512
```

全局配置；设置页「高级执行」可开关并调整上限，项目级覆盖后续补。索引不落盘（按任务重建），项目文件
不产生额外缓存目录。

## 5. 验收

1. 临时仓库中正确索引 Python/JS 符号与导入，跳过 node_modules/二进制。
2. `code_map` 按符号精确/子串、路径片段返回文件与行号；空查询返回目录概览。
3. 文件数/大小上限生效并标记 truncated；超限不崩溃。
4. 工具未启用时返回明确提示，且不进入 Agent 工具集。
5. 查询写 `code_search` 事件；配置加载/保存往返。

## 6. 指标与后续

- 目标：固定基准任务上 Token/输入 Token 可量化下降（参考 ~20%，以实测为准）、
  探索轮次不上升、缓存命中不低于基线（参考 90%+）。
- v1 未内置基准测量脚本；`code_search` 事件已记录 query/hits/files，可在 OBS-01
  闭环指标中聚合「平均查询命中文件数」与 Token 对比。
- 后续：Go/Rust/C# 符号、类方法作用域、导入依赖图、增量索引与磁盘缓存。
- 已知边界：大 monorepo 首轮索引有一次性成本；路径别名/动态导入可能漏检，
  保留 `find_files`/`grep` 兜底。

## 7. v2 增补（2026-12-06）：多语言、依赖图、增量缓存、项目级覆盖

- **符号**：Python（AST）之外新增 Go、Rust、C#、Java/Kotlin，以及 C/C++/Objective-C、PHP、Ruby、Swift、Scala、Dart、Lua、Perl、Elixir、F#、R、Groovy 的基础正则抽取；`CodeSymbol.scope` 记录类/结构体/impl 作用域，`code_map` 结果同时返回 `scope` 与 `qualified`（如 `Server.Start`）。Kotlin 支持 `fun` 方法与顶层函数。
- **导入依赖图**：`CodeGraph.edges` 保存本地可解析导入（Python 相对/绝对模块、JS/TS 相对路径、Go 包目录、Rust `mod`/`use`、C# namespace、Java/Kotlin 类路径、C/C++ `#include`、PHP use/require、Ruby require_relative、Dart/Lua/R 相对路径、Scala/F#/Elixir/Groovy 模块路径）。`code_map` 新增 `kind=imports|dependents`：前者查文件导入了谁，后者查谁依赖该文件；外部包不建边。
- **增量索引/磁盘缓存**：`build_code_graph(..., cache_dir=...)` 将每个文件的 mtime/size 写入 `<state>/code_graph/<hash>.json`；下次只重解析变化文件，命中数写入 graph.stats。缓存失败静默降级为全量重建，不阻断任务。
- **项目级覆盖**：项目配置新增 `code_graph: {enabled, max_files, max_file_kb}`（部分覆盖全局，其余继承）；调度器与看板 Agent 都用 `resolve_code_graph()`。设置页全局开关保持不变，项目弹窗可配置 CVE/质量门；代码图谱项目级目前通过 config.yaml/API 覆盖。
- **验收**：`tests/test_code_graph.py` 覆盖多语言符号、类方法作用域、Go/Rust 导入边、增量缓存与项目级 resolve。
