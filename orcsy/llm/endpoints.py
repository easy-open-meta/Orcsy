"""LLM 模型规格、鉴权头、连通性探测与模型列表（从 orcsy/llm.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import re

import httpx

from orcsy import USER_AGENT
from orcsy.llm.runtime import LLMError
from orcsy.runtime.model_tiers import reasoning_tier_capability
from orcsy.security.egress import EgressDenied
from orcsy.security.egress import check as egress_check

DEFAULT_MAX_TURNS = 40
# 知名模型的（上下文窗口, 最大输出）兜底规格：OpenAI 兼容服务的 /models
# 列表通常不带窗口元数据，看板选模型时按 id 子串命中补全；顺序即优先级
# （先具体后泛化），数值取官方公开值，用户可在设置页手改。
MODEL_SPECS: list[tuple[str, int, int]] = [
    ("deepseek-reasoner", 65536, 65536),
    ("deepseek-chat", 65536, 8192),
    ("deepseek", 65536, 8192),
    ("kimi-k2", 131072, 8192),
    ("moonshot-v1-128k", 131072, 8192),
    ("moonshot-v1-32k", 32768, 8192),
    ("moonshot-v1-8k", 8192, 4096),
    ("moonshot", 131072, 8192),
    ("glm-4.6", 200000, 128000),
    ("glm-4.5", 131072, 96768),
    ("glm-4", 131072, 4096),
    ("glm", 131072, 8192),
    ("qwen3", 131072, 16384),
    ("qwen", 131072, 8192),
    ("gpt-4.1", 1048576, 32768),
    ("gpt-4o", 128000, 16384),
    ("gpt-4", 8192, 4096),
    ("gpt", 128000, 16384),
    ("gemini", 1048576, 65536),
    ("claude", 200000, 64000),
]
def model_spec(model_id: str) -> tuple[int, int] | None:
    """按 id 子串查内置规格表；未命中返回 None（不瞎猜）。"""
    mid = (model_id or "").lower()
    for key, ctx, out in MODEL_SPECS:
        if key in mid:
            return ctx, out
    return None
def _auth_headers(provider: str, api_key: str) -> dict[str, str]:
    """构造认证头；api_key 为空（Ollama/vLLM 等本地服务）时不带认证头，
    避免空 Bearer 值触发 httpx Illegal header value。"""
    if provider == "anthropic":
        headers = {"anthropic-version": "2023-06-01"}
        if api_key:
            headers["x-api-key"] = api_key
        return headers
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}
def _anthropic_base(base_url: str) -> str:
    """归一化 anthropic 兼容地址：自动补 /v1。

    官方（https://api.anthropic.com）与多数兼容服务（如 MiMo 的
    https://token-plan-cn.xiaomimimo.com/anthropic）公布的根地址都不含 /v1，
    而对话端点在其下 /v1/messages——用户照抄官方地址即可，这里统一补齐；
    已以 /v1 结尾的地址不重复补（兼容既有配置与自带 /v1 的代理服务）。
    """
    base = (base_url or "").rstrip("/")
    return base if base.endswith("/v1") else base + "/v1"
_NESTED_REPO_RE = re.compile(r'^###\s*nested repo:\s*(.+?)\s*$')
_NUMSTAT_RE = re.compile(r'^(\d+|-)\t(\d+|-)\t(.+)$')
def _is_gitlink_pointer_chunk(chunk: str) -> bool:
    """是否为父仓库的 gitlink 指针噪声块（Subproject commit 两行）。

    这类块没有文件内容；子仓库真实改动由 Executor 的指针摘要提供，
    留在 prompt 里只会让模型把子仓库目录名当成一个「改动文件」。
    只认「同一路径 + 改动行恰好是两条 Subproject commit」的标准形态，
    避免误伤正文里恰好提到 Subproject 的真实小改动。
    """
    lines = [ln for ln in chunk.splitlines() if ln.strip()]
    if not lines or len(lines) > 10:
        return False
    m = re.match(r'diff --git a/(\S+) b/(\S+)\s*$', lines[0])
    if not (m and m.group(1) == m.group(2)):
        return False
    changed = [ln for ln in lines[1:]
               if ln[0] in "+-" and not ln.startswith(("+++", "---"))]
    return (len(changed) == 2
            and all("Subproject commit" in ln for ln in changed))
def _commit_diff_brief(diff_text: str, total_budget: int = 48000,
                       min_per_file: int = 400) -> str:
    """把工作区改动整理为「改动文件全清单 + 按预算截断的逐文件 diff」。

    输入既可能是纯 git diff（单仓库），也可能是 Executor._workspace_diff 的
    多仓库拼接：主仓库 + `### nested repo: <rel>` 段落（status / 未跟踪文件
    预览 / 子仓库提交摘要 / 逐文件 diff）。多仓库时必须保留段落归属与仓库
    前缀，否则模型看到的只是同名相对路径加两行 Subproject commit，容易整段
    漏掉某个仓库（如后端）的改动。
    组织方式：先给带仓库前缀的完整文件清单（含未跟踪新文件与子仓库已提交
    的文件），再按剩余预算均匀分配每文件截断长度（下限 min_per_file）。
    """
    diff = (diff_text or "").strip()
    if not diff:
        return ""

    # 1) 按嵌套仓库标记分节；标记前的部分属于主仓库（或纯单仓库 diff）
    sections: list[tuple[str, str]] = []
    label, lines = "", []
    for line in diff.splitlines(keepends=True):
        m = _NESTED_REPO_RE.match(line.strip())
        if m:
            sections.append((label, "".join(lines)))
            label, lines = m.group(1).strip(), []
        else:
            lines.append(line)
    sections.append((label, "".join(lines)))

    # 2) 每节拆成前导信息（status / 未跟踪预览 / 指针摘要）与逐文件 diff
    units: list[tuple[str, str]] = []
    listing: list[str] = []

    def add_listed(path: str, repo_label: str) -> None:
        entry = f"{repo_label}/{path}" if repo_label else path
        if entry and entry not in listing:
            listing.append(entry)

    for repo_label, body in sections:
        body = body.strip()
        if not body:
            continue
        parts = re.split(r'(?m)^(?=diff --git )', body)
        preamble = "".join(p for p in parts if not p.startswith("diff --git "))
        chunks = [p for p in parts if p.startswith("diff --git ")]
        if preamble.strip():
            units.append((f"{repo_label}: change status" if repo_label else "change status",
                          preamble.strip()))
            for ln in preamble.splitlines():
                s = ln.strip()
                if s.startswith("?? "):
                    add_listed(s[3:].strip().rstrip("/"), repo_label)
                m = _NUMSTAT_RE.match(ln)
                if m:
                    add_listed(m.group(3).strip(), repo_label)
        for c in chunks:
            if _is_gitlink_pointer_chunk(c):
                continue  # 指针噪声：真实信息在指针摘要里
            first = c.splitlines()[0]
            m = re.match(r'diff --git a/(.+?) b/(.+)', first)
            name = m.group(2) if m else "(unknown file)"
            add_listed(name, repo_label)
            units.append((f"{repo_label}/{name}" if repo_label else name,
                          c.rstrip()))

    if not units:
        # 只剩指针噪声等不可解析内容：保持整体截断的兜底语义
        if len(diff) <= total_budget:
            return diff
        return diff[:total_budget] + "\n... (diff truncated)"
    if not listing:
        # 非标准格式（如纯文本证据）：整体截断即可
        text = "\n\n".join(u[1] for u in units)
        if len(text) <= total_budget:
            return text
        return text[:total_budget] + "\n... (diff truncated)"

    # 3) 文件清单 + 预算分配：总预算扣除清单后按块均摊，每块保底 min_per_file
    if len(listing) > 300:
        listing_text = (f"Changed files ({len(listing)}):\n"
                        + "\n".join(f"- {n}" for n in listing[:300])
                        + f"\n... ({len(listing) - 300} more files omitted)")
    else:
        listing_text = (f"Changed files ({len(listing)}):\n"
                        + "\n".join(f"- {n}" for n in listing))
    out = [listing_text, "", "Per-file diffs:"]
    available = max(total_budget - len(listing_text), min_per_file)
    per = max(available // len(units), min_per_file)
    used = 0
    shown = 0
    for title, text in units:
        block = f"\n### {title}\n{text}"
        if len(block) > per:
            block = block[:per] + "\n... (diff for this file truncated)"
        out.append(block)
        used += len(block)
        shown += 1
        if used >= total_budget:
            break
    if shown < len(units):
        out.append(f"\n... ({len(units) - shown} more files/sections omitted due to budget;"
                   " rely on the changed-files list)")
    return "\n".join(out)[:total_budget + 2000]
def list_models(provider: str, base_url: str, api_key: str,
                timeout_seconds: int = 30) -> list[dict]:
    """拉取大模型服务的模型列表，尽量带上每个模型的上下文/输出上限。

    openai 兼容与 anthropic 都是 GET {base_url}/models；anthropic 响应自带
    context_window / max_output_tokens，openai 兼容服务通常没有（置 None，
    由看板用 model_spec 补全）。
    """
    if provider == "anthropic":
        url = _anthropic_base(base_url) + "/models"
    else:
        url = base_url.rstrip("/") + "/models"
    headers = {"User-Agent": USER_AGENT, **_auth_headers(provider, api_key)}
    # -1（不超时）对拉取列表没有意义：按 30s 兜底
    list_timeout = (30 if int(timeout_seconds) <= 0
                    else min(max(timeout_seconds, 5), 30))
    try:
        egress_check(url, purpose="model_list")
    except EgressDenied as e:
        raise LLMError(str(e)) from e
    try:
        resp = httpx.get(url, headers=headers, timeout=list_timeout)
    except httpx.HTTPError as e:
        raise LLMError(f"获取模型列表失败：{e}") from e
    if resp.status_code == 404:
        # 404 ≠ 密钥/网络问题，是该 base_url 下没有 /models 端点——按协议给
        # 可行动的提示（如 MiMo 等 anthropic 兼容面只有 /messages，无列表端点）
        if provider == "anthropic":
            raise LLMError(
                "获取模型列表失败：HTTP 404 —— 该服务的 anthropic 兼容面通常不提供"
                "模型列表端点（仅 /messages 对话）。可直接手填模型名，"
                "或改用其 openai 兼容地址拉取列表。")
        raise LLMError(
            "获取模型列表失败：HTTP 404 —— 该地址下没有 /models 端点，"
            "请检查 base_url（OpenAI 兼容地址通常以 /v1 结尾）。")
    if resp.status_code != 200:
        raise LLMError(f"获取模型列表失败：HTTP {resp.status_code} {resp.text[:200]}")
    try:
        data = resp.json().get("data") or []
    except ValueError as e:
        raise LLMError("获取模型列表失败：响应不是 JSON") from e
    models = []
    for m in data:
        mid = str(m.get("id") or "").strip()
        if not mid:
            continue
        models.append({
            "id": mid,
            "context_window": m.get("context_window"),
            "max_output_tokens": m.get("max_output_tokens"),
            "tier": reasoning_tier_capability(provider, mid, m),
        })
    models.sort(key=lambda x: x["id"])
    return models


__all__ = [
    "DEFAULT_MAX_TURNS",
    "MODEL_SPECS",
    "model_spec",
    "_auth_headers",
    "_anthropic_base",
    "_NESTED_REPO_RE",
    "_NUMSTAT_RE",
    "_is_gitlink_pointer_chunk",
    "_commit_diff_brief",
    "list_models",
]
