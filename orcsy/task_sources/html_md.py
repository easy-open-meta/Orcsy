"""HTML → Markdown（任务源外部正文转换，Azure DevOps 描述/验收标准等）。

零依赖内置实现（标准库 ``html.parser``）：覆盖 ADO 富文本编辑器等常见结构——
段落/换行/标题/粗体/斜体/删除线/行内代码/代码块/链接/列表（含嵌套）/引用/
分隔线/简单表格/图片；``script``/``style`` 等不安全或无关标签**连同内容整体丢弃**；
未知标签按内联文本处理（保留正文）。HTML 实体由解析器解码（``convert_charrefs``）。

设计稿 §5.3 曾推荐引入 markdownify；本实现改用标准库以避免新增依赖与离线构建
依赖（pyproject/uv.lock/Docker 构建均不变），保真度覆盖 ADO 常见结构即可。
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import urlparse

# 连同内容整体丢弃的标签
_SKIP_TAGS = {
    "script", "style", "head", "title", "noscript", "iframe", "object", "embed",
    "template", "meta", "link", "svg", "canvas", "video", "audio",
}

_BLOCK_TAGS = {
    "p", "div", "section", "article", "header", "footer", "main", "aside",
    "figure", "figcaption", "details", "summary", "center", "address",
    "dl", "dt", "dd",
}

_SAFE_LINK_SCHEMES = {"http", "https", "mailto"}


def _safe_href(raw: str) -> str:
    """只保留 http(s)/mailto 链接；javascript: 等危险协议丢弃。"""
    href = html.unescape(str(raw or "")).strip()
    if not href:
        return ""
    try:
        scheme = urlparse(href).scheme.lower()
    except ValueError:
        return ""
    return href if scheme in _SAFE_LINK_SCHEMES else ""


class _HtmlToMd(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip: list[str] = []          # 跳过标签的嵌套栈
        self._lists: list[dict] = []        # 列表栈：{ordered, counter}
        self._pre_depth = 0
        self._pre_buf: list[str] = []
        self._tables: list[dict] = []
        self._stack: list[tuple[str, int, str]] = []   # (tag, start_idx, extra)
        self._hrefs: list[tuple[int, str]] = []

    # ---- 文本出口 ----

    def _push(self, s: str) -> None:
        if s:
            self.parts.append(s)

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if self._skip:
            if tag in _SKIP_TAGS:
                self._skip.append(tag)
            return
        if tag in _SKIP_TAGS:
            self._skip.append(tag)
            return
        # 在表格单元格里：只收文本（见 handle_data），忽略其余标签
        if self._tables and self._tables[-1].get("cell_buf") is not None:
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "br":
            self._push("\n")
            return
        if tag == "hr":
            self._push("\n\n---\n\n")
            return
        if tag == "img":
            alt = a.get("alt", "").strip()
            if alt:
                self._push(f"[{alt}]")
            return
        if tag in ("ul", "ol"):
            self._push("\n" if not self._lists else "")
            self._lists.append({"ordered": tag == "ol", "counter": 0})
            return
        if tag == "li":
            if not self._lists:
                self._lists.append({"ordered": False, "counter": 0})
            cur = self._lists[-1]
            cur["counter"] += 1
            indent = "  " * max(0, len(self._lists) - 1)
            marker = f"{cur['counter']}. " if cur["ordered"] else "- "
            self._push("\n" + indent + marker)
            return
        if tag in ("strong", "b"):
            self._stack.append(("bold", len(self.parts), ""))
            return
        if tag in ("em", "i"):
            self._stack.append(("italic", len(self.parts), ""))
            return
        if tag in ("del", "s", "strike"):
            self._stack.append(("strike", len(self.parts), ""))
            return
        if tag == "code":
            self._stack.append(("code", len(self.parts), ""))
            return
        if tag == "pre":
            self._pre_depth += 1
            if self._pre_depth == 1:
                self._pre_buf = []
                self._pre_start = len(self.parts)
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._stack.append(("heading", len(self.parts), tag[1]))
            self._push("\n\n")
            return
        if tag == "a":
            href = _safe_href(a.get("href", ""))
            self._hrefs.append((len(self.parts), href))
            return
        if tag == "blockquote":
            self._stack.append(("quote", len(self.parts), ""))
            self._push("\n\n")
            return
        if tag == "table":
            self._tables.append({"rows": [], "cells": None, "cell_buf": None})
            return
        if tag == "tr" and self._tables:
            self._tables[-1]["cells"] = []
            return
        if tag in ("td", "th") and self._tables:
            self._tables[-1]["cell_buf"] = []
            return
        if tag in _BLOCK_TAGS:
            self._push("\n\n")

    def handle_startendtag(self, tag: str, attrs) -> None:
        # <br/> <img .../> <hr/> 等在 HTMLParser 里走这个回调（未调 handle_starttag）
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._skip:
            if tag in self._skip:
                # 弹到对应的最近一个跳过标签
                while self._skip:
                    if self._skip.pop() == tag:
                        break
            return
        if self._tables and self._tables[-1].get("cell_buf") is not None and tag in ("td", "th"):
            t = self._tables[-1]
            text = re.sub(r"\s+", " ", "".join(t["cell_buf"])).strip()
            text = text.replace("|", "\\|")
            if t.get("cells") is not None:
                t["cells"].append(text)
            t["cell_buf"] = None
            return
        if tag == "tr" and self._tables:
            t = self._tables[-1]
            if t.get("cells") is not None:
                t["rows"].append(t["cells"])
                t["cells"] = None
            return
        if tag == "table" and self._tables:
            t = self._tables.pop()
            self._render_table(t)
            return
        if self._tables and self._tables[-1].get("cell_buf") is not None:
            return  # 单元格内的其它结束标签忽略
        if tag in ("ul", "ol"):
            if self._lists:
                self._lists.pop()
            self._push("\n")
            return
        if tag in ("strong", "b", "em", "i", "del", "s", "strike", "code",
                   "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"):
            kind = {"strong": "bold", "b": "bold", "em": "italic", "i": "italic",
                    "del": "strike", "s": "strike", "strike": "strike",
                    "code": "code", "blockquote": "quote"}.get(tag, "heading")
            # 找最近的同类未闭合标记
            idx = None
            for i in range(len(self._stack) - 1, -1, -1):
                if self._stack[i][0] == kind:
                    idx = i
                    break
            if idx is None:
                return
            _, start, extra = self._stack[idx]
            del self._stack[idx:]
            self._wrap(kind, start, extra)
            return
        if tag == "pre":
            if self._pre_depth > 0:
                self._pre_depth -= 1
                if self._pre_depth == 0:
                    self._render_pre()
            return
        if tag == "a":
            if self._hrefs:
                start, href = self._hrefs.pop()
                content = "".join(self.parts[start:]).strip()
                del self.parts[start:]
                if content and href:
                    self._push(f"[{content}]({href})")
                else:
                    self._push(content)
            return
        if tag in _BLOCK_TAGS:
            self._push("\n\n")

    def _wrap(self, kind: str, start: int, extra: str) -> None:
        content = "".join(self.parts[start:])
        del self.parts[start:]
        if kind == "heading":
            level = int(extra or 1)
            text = content.strip()
            self._push(f"\n\n{'#' * level} {text}\n\n" if text else "")
            return
        if kind == "quote":
            text = content.strip()
            if text:
                quoted = "\n".join(("> " + ln if ln.strip() else ">")
                                   for ln in text.split("\n"))
                self._push("\n\n" + quoted + "\n\n")
            return
        if not content.strip():
            return
        if kind == "bold":
            self._push(f"**{content.strip()}**")
        elif kind == "italic":
            self._push(f"*{content.strip()}*")
        elif kind == "strike":
            self._push(f"~~{content.strip()}~~")
        elif kind == "code":
            text = content.strip()
            fence = "``" if "`" in text else "`"
            self._push(f"{fence}{text}{fence}")

    def _render_pre(self) -> None:
        text = "".join(self._pre_buf).strip("\n")
        start = getattr(self, "_pre_start", len(self.parts))
        del self.parts[start:]
        if not text.strip():
            return
        fence = "````" if "```" in text else "```"
        self._push(f"\n\n{fence}\n{text}\n{fence}\n\n")

    def _render_table(self, t: dict) -> None:
        rows = [r for r in (t.get("rows") or []) if r]
        if not rows:
            return
        ncols = max(len(r) for r in rows)
        rows = [r + [""] * (ncols - len(r)) for r in rows]
        lines = ["| " + " | ".join(rows[0]) + " |",
                 "| " + " | ".join(["---"] * ncols) + " |"]
        for r in rows[1:]:
            lines.append("| " + " | ".join(r) + " |")
        self._push("\n\n" + "\n".join(lines) + "\n\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._pre_depth > 0:
            self._pre_buf.append(data)
            return
        if self._tables and self._tables[-1].get("cell_buf") is not None:
            self._tables[-1]["cell_buf"].append(data)
            return
        text = data.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
        text = re.sub(r"\s+", " ", text)
        if not text:
            return
        # 行首空白（块边界后）去掉，避免行首多一个空格
        if not self.parts or self.parts[-1].endswith("\n"):
            text = text.lstrip(" ")
        self._push(text)

    def handle_comment(self, data: str) -> None:  # 注释丢弃
        pass

    def handle_decl(self, decl: str) -> None:     # <!DOCTYPE ...> 丢弃
        pass

    def handle_pi(self, data: str) -> None:
        pass


def _normalize(text: str) -> str:
    lines = text.split("\n")
    out: list[str] = []
    in_fence = False
    fence_len = 0
    for ln in lines:
        stripped = ln.strip()
        if stripped.startswith("```"):
            ticks = len(stripped) - len(stripped.lstrip("`"))
            if not in_fence:
                in_fence, fence_len = True, ticks
                out.append(stripped)
                continue
            if ticks >= fence_len:
                in_fence = False
                out.append(stripped)
                continue
        if in_fence:
            out.append(ln.rstrip())
        elif re.match(r"^\s*(?:[-*+] |\d+\. |> )", ln):
            out.append(ln.rstrip())      # 列表/引用保留缩进
        else:
            out.append(stripped)
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def html_to_markdown(value: str | None) -> str:
    """HTML → Markdown；空值返回空串。解析异常时退化为「剥标签 + 解实体」。"""
    if value is None:
        return ""
    raw = str(value)
    if not raw.strip():
        return ""
    if "<" not in raw and "&" not in raw:
        return raw.strip()
    parser = _HtmlToMd()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:  # noqa: BLE001 — 转换失败绝不能拖垮导入：退化为纯文本
        plain = re.sub(r"<[^>]+>", " ", raw)
        return _normalize(html.unescape(plain))
    # 未闭合的 pre 兜底
    if parser._pre_depth > 0:
        parser._render_pre()
    return _normalize("".join(parser.parts))


__all__ = ["html_to_markdown"]
