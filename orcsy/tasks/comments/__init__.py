"""任务评论区（roadmap #11）：任务级持久化评论线程 + `@` 成员触发只读 Agent 意见。

设计见 docs/design-task-comments-approval.md §3.1 / §5。要点：

- 存储：每个任务一个 append-only JSONL sidecar（`tasks/.comments/<id>.jsonl`，
  归档后随任务移到 `.comments/done/`）。评论文件是 @Agent 队列的唯一真值——
  「评论带 mention 且没有对应回复」即待跑，进程重启后据此续跑，天然幂等。
- @Agent：独立只读工具循环（不建 worktree、不占任务执行锁、不响应强制停止），
  回复写回评论流；并发/每日上限由 task_comments 配置约束。
- 留痕：每次运行一个独立 run（role = 成员 ID）进运行台账；用量以
  kind=comment 入用量台账并计入项目当日预算。审计由 Web 层记录（只记元数据）。
- 脱敏：沿用 LLM 出口统一脱敏；评论文件与任务文件一样保留作者原文。
"""

from __future__ import annotations

import datetime as _dt  # noqa: F401 - tests monkeypatch the facade's clock

from orcsy.tasks.comments.mentions import _ASCII_WORD_RE as _ASCII_WORD_RE
from orcsy.tasks.comments.mentions import _CODE_SPAN_RE as _CODE_SPAN_RE
from orcsy.tasks.comments.mentions import _MENTION_RE as _MENTION_RE
from orcsy.tasks.comments.mentions import MENTION_TOOLS as MENTION_TOOLS
from orcsy.tasks.comments.mentions import SINGLE_AGENT_ID as SINGLE_AGENT_ID
from orcsy.tasks.comments.mentions import SINGLE_AGENT_NAME as SINGLE_AGENT_NAME
from orcsy.tasks.comments.mentions import mention_candidates as mention_candidates
from orcsy.tasks.comments.mentions import parse_mentions as parse_mentions
from orcsy.tasks.comments.mentions import pending_mentions as pending_mentions
from orcsy.tasks.comments.mentions import runs_today as runs_today
from orcsy.tasks.comments.runner import _RUNNER as _RUNNER
from orcsy.tasks.comments.runner import _RUNNER_LOCK as _RUNNER_LOCK
from orcsy.tasks.comments.runner import MentionRunner as MentionRunner
from orcsy.tasks.comments.runner import configure_mention_runner as configure_mention_runner
from orcsy.tasks.comments.runner import get_mention_runner as get_mention_runner
from orcsy.tasks.comments.store import _APPEND_LOCK as _APPEND_LOCK
from orcsy.tasks.comments.store import _LAST_AT_RE as _LAST_AT_RE
from orcsy.tasks.comments.store import COMMENTS_DIRNAME as COMMENTS_DIRNAME
from orcsy.tasks.comments.store import MAX_AGENT_BODY_CHARS as MAX_AGENT_BODY_CHARS
from orcsy.tasks.comments.store import MAX_BODY_CHARS as MAX_BODY_CHARS
from orcsy.tasks.comments.store import MAX_DIFF_CHARS as MAX_DIFF_CHARS
from orcsy.tasks.comments.store import RECENT_COMMENT_CHARS as RECENT_COMMENT_CHARS
from orcsy.tasks.comments.store import RECENT_COMMENTS as RECENT_COMMENTS
from orcsy.tasks.comments.store import _now_iso as _now_iso
from orcsy.tasks.comments.store import append_comment as append_comment
from orcsy.tasks.comments.store import comment_file as comment_file
from orcsy.tasks.comments.store import comment_summary as comment_summary
from orcsy.tasks.comments.store import comments_root as comments_root
from orcsy.tasks.comments.store import delete_comments as delete_comments
from orcsy.tasks.comments.store import log as log
from orcsy.tasks.comments.store import move_comments as move_comments
from orcsy.tasks.comments.store import read_comments as read_comments

__all__ = [
    "log",
    "COMMENTS_DIRNAME",
    "MAX_BODY_CHARS",
    "MAX_AGENT_BODY_CHARS",
    "RECENT_COMMENTS",
    "RECENT_COMMENT_CHARS",
    "MAX_DIFF_CHARS",
    "comments_root",
    "comment_file",
    "move_comments",
    "delete_comments",
    "read_comments",
    "append_comment",
    "comment_summary",
    "MENTION_TOOLS",
    "SINGLE_AGENT_ID",
    "SINGLE_AGENT_NAME",
    "mention_candidates",
    "parse_mentions",
    "pending_mentions",
    "runs_today",
    "MentionRunner",
    "configure_mention_runner",
    "get_mention_runner",
]
