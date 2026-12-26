# LSP 语义层（multilspy）设计（POC）

> 状态：**POC 已接入（默认关闭；Docker 下 LSP server 在 Runner 内）**｜2026-12-06
> 关联：`orcsy/runtime/lsp.py`、`orcsy/tools/codegraph.py`、`docs/design-code-graph.md`

## 1. 定位

现有 `code_graph` 用 AST/正则做快速文件、符号、导入索引；LSP 层是可选的语义增强：

- `definition`：符号定义位置
- `references`：引用位置
- `document_symbols`：单文件符号树
- `workspace_symbols`：全项目符号搜索

默认关闭。LSP 不可用、server 未安装、查询超时或语言未启用时，`code_map` 返回明确错误，Agent 可回退 `symbol/file/imports/dependents` 与 `grep/find_files`。

## 2. 实现

- 依赖：`multilspy>=0.1.1`（MIT）
- `orcsy/runtime/lsp.py`：全局 `LspConfig` + `LspSession`；按语言懒启动 `SyncLanguageServer`，一个任务内复用，任务结束 `ToolContext.close()` 关闭子进程。配置了 Runner 时，App 侧的 `LspSession` 只是代理，查询通过 `RunnerClient.lsp()` 发到 `orcsy-runner`。
- `code_map` 新增 `kind=definition|references|document_symbols|workspace_symbols`，并支持 `path/line/column/language`
- 行号/列号对 Agent 使用 1-based，传给 multilspy 前转 0-based
- 结果统一转成仓库相对路径，避免把绝对路径/URI 暴露给模型

## 3. 配置

```yaml
lsp:
  enabled: false
  timeout_seconds: 20
  max_results: 100
  languages: [python]
```

可选语言：python / typescript / javascript / go / rust / java / csharp / cpp / php / ruby / kotlin / dart / elixir。

multilspy 自带 Python 的 `jedi-language-server` 依赖；其他语言需要对应 server 和运行时（Node、Go、Rust、JDK、.NET、clangd、Ruby 等）。

## 4. 安全边界

LSP server 是子进程，会读取项目并可能执行项目相关逻辑。

- Docker Compose 部署：`orcsy` 的 `LspSession` 通过共享 socket 调用 `orcsy-runner`；server 只在 Runner 容器内启动，Runner 只挂 `/projects`，看不到 `/data/config.yaml` 与 API Key。
- 单容器/未配置 Runner 的本地模式：仍会在 App 进程内启动 server；这种模式默认关闭，只建议对可信项目启用。
- 默认 `lsp.enabled=false`；启用前确认 Runner 已启动，Runner 不可用时 LSP 查询 fail closed，不回退 App 本地启动。

## 5. 验收

`tests/test_lsp.py` 覆盖 Python：

- definition 返回 `a.py:1:5`
- references 返回定义与调用位置
- document symbols 返回 function/variable
- workspace symbols 返回 function
- `lsp.enabled=false` 返回明确提示，不崩溃

## 6. 运行时版本矩阵（SEC-05 收尾，2026-12-14）

`orcsy/runtime/lsp.py` 的 `LSP_RUNTIME_MATRIX` 声明每种语言的 server 二进制、运行时前置
条件、安装指引（server 名取自 multilspy 各 `language_servers` 实现实际启动的
二进制，非记忆值）：

| 语言 | server | 运行时前置 | 备注 |
| --- | --- | --- | --- |
| python | `jedi-language-server` | — | multilspy 自带依赖 |
| typescript / javascript | `typescript-language-server` | node、npm | 首次启动由 multilspy 用 npm 装进自身 node_modules |
| go | `gopls` | go | `go install golang.org/x/tools/gopls@latest` |
| rust | `rust-analyzer` | — | `rustup component add rust-analyzer` |
| java / kotlin | `java`（Eclipse JDT LS / kotlin-language-server） | java | 需 JDK |
| csharp | `dotnet`（OmniSharp） | dotnet | 需 .NET SDK |
| cpp | `clangd` | — | LLVM/Clang 工具链 |
| php | `intelephense` | node | `npm i -g intelephense` |
| ruby | `solargraph` | ruby | `gem install solargraph` |
| dart | `dart` | dart | Dart SDK |
| elixir | `elixir-ls` | — | 需可执行文件在 PATH |

- `lsp_runtime_matrix(languages=None)`：逐语言只读探测（`shutil.which` + 版本子
  命令，3s 超时），返回 `available / server / server_version / runtimes /
  missing / hint`。**不启动任何 server**。
- 版本探测只采信**退出码 0** 的输出，依次尝试 `--version` / `version` /
  `-version` / `-v`——否则会把 "unknown flag" 之类的报错当版本（`gopls`/`go`
  用不带横线的 `version`）。
- `format_runtime_matrix(rows)`：转可读文本（诊断/Agent 提示）。
- **启动失败报错接入矩阵**：`_server()` 失败时附「矩阵检测缺失：…（安装指引）」，
  不再只说「请确认已安装」。
- **只读端点** `GET /api/lsp/matrix`（按需；不塞进 `/api/state`，避免 5s 轮询反复
  探测 PATH/子进程）。看板「高级执行」展示未做，按需再补。
- **检测上下文的限制**：探测在 **App 进程所在环境**执行。配置了 Runner 时
  language server 实际在 Runner 容器内启动，App 侧结果可能与 Runner 实际环境
  不一致——响应带 `runner_configured` / `context` 字段，文本首行给出警示。
  要精确反映 Runner 环境，需在 Runner 协议上补一个探测方法（未做）。
- 验收：`tests/test_lsp.py::check_runtime_matrix`（矩阵覆盖全部后缀语言、缺失
  检测、不支持语言、server/runtime 同名不重复、版本探测只认退出码 0、文本渲染）。

## 7. 后续

- 已完成：Docker 部署下 LSP 进程在 Runner 内启动；运行时版本矩阵 + 检测 + 端点。
- 未做：镜像内各语言 server 预装（当前按需安装）、LSP 运行时按需下载管理器（P2）。
- LSP 结果缓存、文件监听、增量失效
- diagnostics / code actions（当前不做）
