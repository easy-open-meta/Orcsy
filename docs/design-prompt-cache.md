# 稳定前缀与 KV Cache 友好提示词（CTX-02）设计（v1）

> 状态：**已实现（提示词顺序 + 跨项目共享前缀 + 缓存计量 + 看板命中率 + 固定基准）**｜2026-12-06
> 关联：[`roadmap.md`](roadmap.md) §8（P1 上下文成本）、[`prompts.py`](../orcsy/agent/prompts.py)、
> [`llm.py`](../orcsy/llm/__init__.py)、[`usage.py`](../orcsy/runtime/usage.py)

## 1. 定位

多轮 Agent 每轮都会重发系统提示词与历史消息。Provider 的 KV/前缀缓存按**精确前缀**
命中；若动态内容（项目架构黑板报、经验记忆）夹在稳定内容之前，记忆一变就整段失效。
CTX-02 v1 做两件事：

1. **动态内容后置**：系统提示词保持「角色 → 项目指引 → 技能 → 工作环境 → 工具/协议」，
   把随任务变化的 `ARCHITECTURE.md` / `PROJECT_NOTES.md` 移到最尾部；
2. **缓存计量**：从 Provider usage 读取缓存命中/写入 token，记入 RunLog、用量台账
   与 `model_call` 事件，为后续命中率优化提供基线。

## 2. 提示词顺序

```
# 角色（项目名）
# Development Guide (AGENT.md)
技能索引
## 工作环境 / 嵌套仓库
## 本机工具
## 并发子代理
## 访问权限
# 输出协议
# 项目架构黑板报   ← 动态尾部
# 项目经验记忆     ← 动态尾部
```

稳定前缀指纹 `prompt_cache_info()`：

- 版本号 `PROMPT_CACHE_VERSION`（模板结构性变更时递增）；
- 以「# 项目架构黑板报」「# 项目经验记忆」为界，取之前部分计算 SHA-256 前 16 位；
- 记录 `prefix_chars` / `system_chars` / `prefix_hash`，RunLog 事件 `prompt_cache`。

同一项目、同一工具集下，记忆更新只改变尾部，前缀哈希保持不变；项目名/指南/工具集
变化会改变哈希，属预期。

## 3. 缓存计量

`LLMClient._acc_usage` 统一解析：

| Provider | 命中字段 | 写入字段 |
| --- | --- | --- |
| OpenAI 兼容 | `prompt_tokens_details.cached_tokens` / `prompt_cache_hit_tokens` | `cache_creation_input_tokens`（若提供） |
| Anthropic | `cache_read_input_tokens` | `cache_creation_input_tokens` |

累计到 `LLMClient.usage`（`cached_tokens` / `cache_write_tokens`），并在每条
`model_call` 事件带 `cached_tokens` / `cache_write_tokens`。

用量台账 `UsageStore.record(..., cached_tokens, cache_write_tokens)`：

- 旧记录无字段按 0 兼容；
- `summary()` 的 total / projects / roles / members / days 聚合新增两字段；
- `role_entries()` 明细同步返回，便于看板后续展示命中率。

## 4. 验收

1. 系统提示词中架构/经验记忆位于工作环境与输出协议之后；仅改记忆时稳定前缀哈希不变。
2. 改项目名/指南/工具集时前缀哈希变化。
3. OpenAI 与 Anthropic 的缓存命中/写入字段均能解析并累计。
4. `model_call` 事件带缓存字段；用量台账写入并可重载。
5. 旧用量记录（无缓存字段）正常加载，聚合不报错。

## 5. 指标与后续

- 参考目标：团队基准场景缓存命中率 95%+（以实测为准）；v1 只提供计量与顺序优化，
  未内置基准脚本。可在 OBS-01 中用 `cached_tokens / prompt_tokens` 计算命中率。
- 后续：稳定前缀跨项目复用（把项目名/指南进一步后置）、看板用量页展示命中率与
  读写比、提示词模板导出与版本记录、按角色缓存前缀。
- 已知边界：不同 Provider 缓存行为不一致，不假设命中；缓存写入可能额外计费，
  由预算台账按实际 usage 记录。

## 6. v2 增补（2026-12-06）：跨项目共享前缀 + 固定基准

- **共享前缀**：通用输出协议（工具使用/结束协议）移到提示词最前，`# 角色` 之后的项目名、AGENT.md、工作环境、技能/工具/权限仍是项目专属内容。不同项目只要工具集相同，`# 角色` 之前的字节完全一致，Provider 可跨项目复用这一段前缀。
- **指纹**：`prompt_cache_info()` 新增 `shared_prefix_chars` / `shared_prefix_hash`；原 `prefix_chars` / `prefix_hash` 仍以动态记忆之前为界。
- **固定基准**：`tests/test_prompt_cache_benchmark.py` 用 500 行固定指南 + 变化架构/经验记忆，验证单项目稳定前缀占比 ≥95%（当前实测 96.68%），并验证两个项目共享前缀哈希一致。该基准不调用真实 Provider；真实命中率仍以 usage 的 cached_tokens/prompt_tokens 为准。
- **说明**：95% 是固定基准的参考目标，不保证所有项目/指南长度下都达到；项目指南越短、动态记忆越多，占比越低。
