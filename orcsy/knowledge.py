"""项目外部知识引用：配置校验、归一化与读取辅助。

轻量引用注入：系统提示词只注入条目索引，Agent 通过 ``read_knowledge`` 工具按需
读取本地文件/目录或公网 URL。本模块不联网、不缓存正文；URL 抓取在工具层复用
``tools_net`` 的 egress/SSRF 安全链路。
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

KNOWLEDGE_KINDS = ("file", "dir", "url")
KNOWLEDGE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")

MAX_KNOWLEDGE_REFS = 50
MAX_KNOWLEDGE_TITLE_CHARS = 120
MAX_KNOWLEDGE_DESC_CHARS = 300
MAX_KNOWLEDGE_PATH_CHARS = 300
MAX_KNOWLEDGE_URL_CHARS = 1000

# 工具读取与提示词索引上限（保持轻量；正文读取按需）。
MAX_KNOWLEDGE_CHARS = 20000
MAX_KNOWLEDGE_DIR_ENTRIES = 100
MAX_KNOWLEDGE_INDEX_CHARS = 8000
KNOWLEDGE_INDEX_DESC_CHARS = 200

_ALLOWED_KEYS = frozenset({"id", "title", "description", "kind", "path", "url", "enabled"})
_FORBIDDEN_PATH_PARTS = frozenset({".git"})


def _normalize_rel_path(raw: Any, *, context: str) -> str:
    """项目内相对路径：禁止绝对路径、盘符、.. 与 .git 组件。"""
    if not isinstance(raw, str):
        raise ValueError(f"{context} 必须是字符串")
    text = raw.strip().replace("\\", "/")
    if not text:
        raise ValueError(f"{context} 不能为空")
    if "\x00" in text:
        raise ValueError(f"{context} 不能包含空字符")
    if len(text) > MAX_KNOWLEDGE_PATH_CHARS:
        raise ValueError(f"{context} 过长（最多 {MAX_KNOWLEDGE_PATH_CHARS} 字符）")
    if text.startswith(("/", "//")) or re.match(r"^[A-Za-z]:", text):
        raise ValueError(f"{context} 必须是项目内相对路径（不能是绝对路径）")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts:
        raise ValueError(f"{context} 必须是项目内相对路径")
    if any(part == ".." for part in parts):
        raise ValueError(f"{context} 不能包含 ..（禁止越出项目根）")
    if any(part in _FORBIDDEN_PATH_PARTS for part in parts):
        raise ValueError(f"{context} 不能指向 .git 目录")
    return "/".join(parts)


def _normalize_url(raw: Any, *, context: str) -> str:
    """外部知识 URL：仅 http(s)，必须有主机名且不得携带用户名/密码。"""
    if not isinstance(raw, str):
        raise ValueError(f"{context} 必须是字符串")
    text = raw.strip()
    if not text:
        raise ValueError(f"{context} 不能为空")
    if len(text) > MAX_KNOWLEDGE_URL_CHARS:
        raise ValueError(f"{context} 过长（最多 {MAX_KNOWLEDGE_URL_CHARS} 字符）")
    if any(ch.isspace() for ch in text) or any(ord(ch) < 0x20 for ch in text):
        raise ValueError(f"{context} 不能包含空白或控制字符")
    try:
        parsed = urlparse(text)
    except ValueError as e:
        raise ValueError(f"{context} 不是合法 URL：{e}") from e
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"{context} 只支持 http/https")
    if not parsed.hostname:
        raise ValueError(f"{context} 缺少主机名")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{context} 不能包含用户名或密码")
    return text


def normalize_knowledge_refs(raw: Any, *, context: str = "knowledge_refs") -> list[dict[str, Any]] | None:
    """校验并归一化项目 ``knowledge_refs``；None 表示未配置，[] 表示显式清空。"""
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ValueError(f"{context} 必须是数组")
    if len(raw) > MAX_KNOWLEDGE_REFS:
        raise ValueError(f"{context} 最多 {MAX_KNOWLEDGE_REFS} 条")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw, 1):
        ctx = f"{context}[{idx}]"
        if not isinstance(item, dict):
            raise ValueError(f"{ctx} 必须是字典")
        unknown = sorted(set(item) - _ALLOWED_KEYS)
        if unknown:
            raise ValueError(f"{ctx} 包含未知字段：{', '.join(unknown)}")
        rid_raw = item.get("id")
        if not isinstance(rid_raw, str) or not KNOWLEDGE_ID_RE.match(rid_raw.strip()):
            raise ValueError(
                f"{ctx}.id 必须匹配 [a-z0-9][a-z0-9_-]{{0,39}}（小写字母/数字/_/-）")
        rid = rid_raw.strip()
        if rid in seen:
            raise ValueError(f"{context} 存在重复 id：{rid}")
        seen.add(rid)
        title_raw = item.get("title")
        if not isinstance(title_raw, str) or not title_raw.strip():
            raise ValueError(f"{ctx}.title 不能为空")
        title = title_raw.strip()
        if "\x00" in title:
            raise ValueError(f"{ctx}.title 不能包含空字符")
        if len(title) > MAX_KNOWLEDGE_TITLE_CHARS:
            raise ValueError(f"{ctx}.title 过长（最多 {MAX_KNOWLEDGE_TITLE_CHARS} 字符）")
        desc_raw = item.get("description", "")
        if desc_raw is None:
            desc_raw = ""
        if not isinstance(desc_raw, str):
            raise ValueError(f"{ctx}.description 必须是字符串")
        description = desc_raw.strip()
        if len(description) > MAX_KNOWLEDGE_DESC_CHARS:
            raise ValueError(f"{ctx}.description 过长（最多 {MAX_KNOWLEDGE_DESC_CHARS} 字符）")
        kind = item.get("kind")
        if kind not in KNOWLEDGE_KINDS:
            raise ValueError(f"{ctx}.kind 必须是 file / dir / url")
        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError(f"{ctx}.enabled 必须是布尔值")
        entry: dict[str, Any] = {
            "id": rid,
            "title": title,
            "description": description,
            "kind": kind,
        }
        if kind in ("file", "dir"):
            if item.get("url") not in (None, ""):
                raise ValueError(f"{ctx}.url 仅在 kind=url 时可用")
            entry["path"] = _normalize_rel_path(item.get("path"), context=f"{ctx}.path")
        else:
            if item.get("path") not in (None, ""):
                raise ValueError(f"{ctx}.path 仅在 kind=file/dir 时可用")
            entry["url"] = _normalize_url(item.get("url"), context=f"{ctx}.url")
        entry["enabled"] = enabled
        out.append(entry)
    return out


def enabled_knowledge_refs(refs: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """过滤出启用中的知识引用（返回浅拷贝，避免调用方误改配置）。"""
    return [dict(ref) for ref in (refs or [])
            if isinstance(ref, dict) and ref.get("enabled", True)]


def knowledge_location(ref: dict[str, Any]) -> str:
    """索引/日志展示用的位置描述。"""
    if str(ref.get("kind") or "") == "url":
        return f"url: {ref.get('url') or ''}"
    return f"{ref.get('kind') or 'file'}: {ref.get('path') or ''}"


__all__ = [
    "KNOWLEDGE_KINDS",
    "KNOWLEDGE_ID_RE",
    "MAX_KNOWLEDGE_REFS",
    "MAX_KNOWLEDGE_TITLE_CHARS",
    "MAX_KNOWLEDGE_DESC_CHARS",
    "MAX_KNOWLEDGE_PATH_CHARS",
    "MAX_KNOWLEDGE_URL_CHARS",
    "MAX_KNOWLEDGE_CHARS",
    "MAX_KNOWLEDGE_DIR_ENTRIES",
    "MAX_KNOWLEDGE_INDEX_CHARS",
    "KNOWLEDGE_INDEX_DESC_CHARS",
    "normalize_knowledge_refs",
    "enabled_knowledge_refs",
    "knowledge_location",
]
