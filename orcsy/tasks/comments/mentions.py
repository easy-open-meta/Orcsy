"""任务评论 @ 解析：成员候选、@ 匹配、待处理提及与每日运行计数（从 orcsy/task_comments.py 拆出）。"""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

from orcsy.tasks.comments.store import read_comments

# @Agent 严格只读工具集（同子代理：无写、无命令、无任务工具、无二次派生）
MENTION_TOOLS = frozenset({
    "list_dir", "find_files", "read_file", "grep", "read_skill", "finish",
})
# 单兵模式下唯一可 @ 的候选（项目 Agent 本身）
SINGLE_AGENT_ID = "agent"
SINGLE_AGENT_NAME = "项目 Agent"
# `@成员` 记号：@ 前面不能是字母/数字/下划线/@（避免把邮箱 a@b、foo@bar 当成提及），
# 但允许紧跟 CJK 文字——中文没有词间空格，「想听听@张三」是最自然的写法。
# 注意 Python 的 \w 在 Unicode 下含汉字，不能用它做「前面一个字符」的判断，
# 这里改用显式的 ASCII 字母数字类。必须与看板 TaskComments.vue 的补全正则保持一致
_MENTION_RE = re.compile(
    r"(?<![A-Za-z0-9_@])@([^\s@,.:;，。：；、（）()「」\"'`]+)")
# ASCII 字母数字/下划线（\w 的 ASCII 子集）
_ASCII_WORD_RE = re.compile(r"^[A-Za-z0-9_]$")
_CODE_SPAN_RE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
def mention_candidates(agent: object) -> list[dict]:
    """本项目可被 `@` 的成员列表（看板补全与后端解析共用同一份）。

    小组模式 = 已启用成员（ID 与名称都可 @）；单兵模式只有项目 Agent 一个候选。
    """
    members: dict = getattr(agent, "members", None) or {}
    meta: dict = getattr(agent, "team_roles_meta", None) or {}
    out = []
    for mid, m in members.items():
        info = meta.get(mid) or {}
        out.append({"id": mid, "name": str(m.get("name") or info.get("name") or mid),
                    "role": str(m.get("role") or info.get("role") or ""),
                    "icon": str(info.get("icon") or "")})
    if not out:
        out.append({"id": SINGLE_AGENT_ID, "name": SINGLE_AGENT_NAME,
                    "role": "", "icon": ""})
    return out
def parse_mentions(body: str, candidates: list[dict]) -> list[str]:
    """解析正文里的 `@成员`，返回去重保序的成员 ID。

    成员 ID 或成员名称均可；出现未知成员时抛 ValueError（整条拒绝并提示可用人选，
    不静默丢弃——避免「以为 @ 到了其实没有」）。代码块/行内代码里的 @ 不算。
    """
    by_key: dict[str, str] = {}
    for c in candidates:
        mid = str(c["id"])
        by_key[mid] = mid
        # 成员 ID 大小写不敏感（@Frontend == @frontend）：人类按角色英文名 @ 时
        # 常首字母大写，而成员 ID 多为小写角色名。精确匹配优先、小写兜底，
        # 同 ID 仅大小写不同的退化配置才可能歧义（以先注册者为准）。
        by_key.setdefault(mid.lower(), mid)
        name = str(c.get("name") or "").strip()
        # 成员名称可能含空格（「后端 工程师」），而 @ 后的记号不含空格：
        # 名称去空格后也可匹配
        for key in (name, name.replace(" ", "")):
            if key and key not in by_key:
                by_key[key] = mid
    text = _CODE_SPAN_RE.sub("", body or "")
    found: list[str] = []
    unknown: list[str] = []
    for m in _MENTION_RE.finditer(text):
        token = m.group(1).strip()
        mid = by_key.get(token)
        if mid is None:
            mid = by_key.get(token.lower())
        if mid is None:
            unknown.append(token)
            continue
        if mid not in found:
            found.append(mid)
    if unknown:
        avail = "、".join(f"@{c['id']}" for c in candidates) or "（本项目没有可 @ 的成员）"
        raise ValueError(
            f"未知的被 @ 成员：{'、'.join('@' + u for u in unknown)}；可用：{avail}")
    return found
def pending_mentions(tasks_dir: Path, task_id: str,
                     comments: list[dict] | None = None) -> list[dict]:
    """尚未回复的 (评论, 成员) 对：队列的持久化真值。"""
    comments = comments if comments is not None else read_comments(tasks_dir, task_id)
    answered: set[tuple[str, str]] = set()
    for c in comments:
        if c.get("reply_to") and c.get("mention_of"):
            answered.add((str(c["reply_to"]), str(c["mention_of"])))
    out = []
    for c in comments:
        if c.get("author", {}).get("type") != "human":
            continue
        for mid in c.get("mentions") or []:
            if (str(c["id"]), str(mid)) not in answered:
                out.append({"comment": c, "member_id": str(mid)})
    return out
def runs_today(tasks_dir: Path, task_id: str,
               comments: list[dict] | None = None) -> int:
    """今日该任务已发生的 @Agent 真实运行数。

    只数 agent 回复——系统说明（失败/上限/成员离组）不是运行本身，计入会挤占
    真实额度。"""
    today = _dt.date.today().isoformat()
    comments = comments if comments is not None else read_comments(tasks_dir, task_id)
    return sum(1 for c in comments
               if c.get("author", {}).get("type") == "agent"
               and str(c.get("created_at") or "").startswith(today))


__all__ = [
    "MENTION_TOOLS",
    "SINGLE_AGENT_ID",
    "SINGLE_AGENT_NAME",
    "_MENTION_RE",
    "_ASCII_WORD_RE",
    "_CODE_SPAN_RE",
    "mention_candidates",
    "parse_mentions",
    "pending_mentions",
    "runs_today",
]
