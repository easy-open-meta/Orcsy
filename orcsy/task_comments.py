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

import datetime as _dt
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from .logging_setup import get_logger
from .task_model import parse_task_file

log = get_logger("task_comments")

COMMENTS_DIRNAME = ".comments"
# 人类评论正文上限；@Agent 回复允许更长（要容纳结构化意见）
MAX_BODY_CHARS = 4000
MAX_AGENT_BODY_CHARS = 8000
# 注入 @Agent 上下文的最近评论条数与单条截断
RECENT_COMMENTS = 12
RECENT_COMMENT_CHARS = 1500
# 注入 @Agent 上下文的 diff 上限
MAX_DIFF_CHARS = 20000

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

_APPEND_LOCK = threading.Lock()


def _now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


# ---- 路径与归档迁移 ----

def comments_root(tasks_dir: Path) -> Path:
    return Path(tasks_dir) / COMMENTS_DIRNAME


def comment_file(tasks_dir: Path, task_id: str) -> Path | None:
    """评论 sidecar 路径：活跃任务在 .comments/，已归档在 .comments/done/。"""
    root = comments_root(tasks_dir)
    for cand in (root / f"{task_id}.jsonl", root / "done" / f"{task_id}.jsonl"):
        if cand.is_file():
            return cand
    return None


def move_comments(tasks_dir: Path, task_id: str, *, archived: bool) -> None:
    """任务归档/回迁时同步移动评论 sidecar；无评论文件时静默。"""
    try:
        root = comments_root(tasks_dir)
        # archived=True：活跃 → 归档目录；False：归档 → 活跃（重新入队回迁）
        src = ((root / f"{task_id}.jsonl") if archived
               else (root / "done" / f"{task_id}.jsonl"))
        dst_dir = (root / "done") if archived else root
        dst = dst_dir / f"{task_id}.jsonl"
        if src == dst or not src.is_file():
            return
        dst_dir.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            # 目标已存在（同名任务重建过）：把旧评论接在后面，不丢历史
            with open(dst, "a", encoding="utf-8") as out, open(src, encoding="utf-8") as inp:
                for line in inp:
                    if line.strip():
                        out.write(line if line.endswith("\n") else line + "\n")
            src.unlink()
            return
        src.replace(dst)
    except OSError as e:
        log.warning("移动任务 %s 的评论文件失败（忽略）：%s", task_id, e)


def delete_comments(tasks_dir: Path, task_id: str) -> None:
    """删除任务时一并删除其评论（两处都清）。"""
    root = comments_root(tasks_dir)
    for cand in (root / f"{task_id}.jsonl", root / "done" / f"{task_id}.jsonl"):
        try:
            cand.unlink(missing_ok=True)
        except OSError:
            pass


# ---- 读写 ----

def read_comments(tasks_dir: Path, task_id: str) -> list[dict]:
    """按写入顺序返回全部评论；损坏行跳过（append-only 文件不因一行坏掉整体不可读）。"""
    path = comment_file(tasks_dir, task_id)
    if path is None:
        return []
    import json

    out: list[dict] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("id"):
            out.append(rec)
    return out


def append_comment(tasks_dir: Path, task_id: str, *, author: dict, body: str,
                   mentions: list[str] | None = None, reply_to: str = "",
                   kind: str = "comment", run_id: str = "",
                   mention_of: str = "", **extra: Any) -> dict:
    """追加一条评论并返回记录。写入失败抛 OSError（调用方决定是否吞掉）。

    extra：审批等系统记录的附加字段（source / decision / by），不得覆盖保留键。
    """
    import json
    import secrets

    rec = {
        "id": "c-" + secrets.token_hex(5),
        "task_id": task_id,
        "author": {"type": str(author.get("type") or "system"),
                   "id": str(author.get("id") or ""),
                   "name": str(author.get("name") or "")},
        "body": body,
        "mentions": list(mentions or []),
        "reply_to": str(reply_to or ""),
        # mention_of：本条是对哪个成员的 @ 的回复（@Agent 队列据此判定已消费）
        "mention_of": str(mention_of or ""),
        "run_id": str(run_id or ""),
        "kind": str(kind or "comment"),
        "created_at": _now_iso(),
    }
    for k, v in extra.items():
        if k not in rec and v not in (None, ""):
            rec[k] = v
    path = comments_root(tasks_dir) / f"{task_id}.jsonl"
    with _APPEND_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def comment_summary(tasks_dir: Path, task_id: str) -> dict:
    """看板任务卡片用的轻量摘要：评论数与最近一条时间。"""
    path = comment_file(tasks_dir, task_id)
    if path is None:
        return {"count": 0, "last_at": ""}
    count = 0
    last_at = ""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                # 只数像条记录的行（每条评论必有 created_at）——坏行不虚增计数
                m = _LAST_AT_RE.search(line)
                if not m:
                    continue
                count += 1
                last_at = m.group(1)
    except OSError:
        return {"count": 0, "last_at": ""}
    return {"count": count, "last_at": last_at}


_LAST_AT_RE = re.compile(r'"created_at":\s*"([^"]+)"')


# ---- @ 解析 ----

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


# ---- @Agent 运行器 ----

class MentionRunner:
    """后台驱动 @Agent 只读意见运行。

    并发约束：全局在途 ≤ task_comments.max_concurrent，单任务在途 ≤ max_per_task，
    单任务每日 ≤ max_per_task_daily。并发超限的 mention 留在「未回复」状态由下一轮
    拾取；每日超限回一条说明后同样留在「未回复」状态——说明**不消费** mention
    （不带 mention_of），明日计数归零自动续跑。终态说明（成员离组/预算耗尽/运行
    失败，不重试）才带 mention_of 消费掉这次 @。
    """

    def __init__(self, agents_resolver: Callable[[], dict],
                 config_resolver: Callable[[], Any]) -> None:
        self._agents = agents_resolver
        self._config = config_resolver
        self._lock = threading.Lock()
        # 在途集合：(project, task_id, comment_id, member_id) -> 停止事件。
        # stop() 置位全部事件，运行在工具/轮次边界协作退出（不硬杀线程）
        self._inflight: dict[tuple[str, str, str, str], threading.Event] = {}
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="mention")
        self._stopped = False

    # -- 对外 --

    def cfg(self) -> Any:
        try:
            conf = self._config()
            return getattr(conf, "task_comments")
        except Exception:  # noqa: BLE001 — 取不到配置按默认值
            from .config import TaskCommentsConfig
            return TaskCommentsConfig()

    @staticmethod
    def _as_agent_map(agents) -> dict:
        """接受 {项目名: Agent} 映射或 Agent 列表（调度器内部用列表），统一成映射。"""
        if agents is None:
            return {}
        if isinstance(agents, dict):
            return agents
        return {str(a.project.name): a for a in agents}

    def scan_pending(self, agents=None) -> int:
        """扫描全部项目的评论文件，把未回复的 mention 入队。返回本次拾取数。

        agents 可传映射或列表；缺省取注入的解析器。
        """
        agents = self._as_agent_map(agents) if agents is not None else self._safe_agents()
        picked = 0
        for project, agent in list(agents.items()):
            tasks_dir = getattr(agent, "tasks_dir", None)
            if tasks_dir is None or not Path(tasks_dir).is_dir():
                continue
            for task_id in self._task_ids_with_comments(tasks_dir):
                try:
                    picked += self._enqueue(project, task_id)
                except Exception:  # noqa: BLE001 — 单任务扫描失败不影响其它任务
                    log.warning("扫描任务 %s/%s 的待回复 @ 失败（忽略）", project, task_id,
                                exc_info=True)
        return picked

    def submit(self, project: str, task_id: str) -> int:
        """某任务的评论有更新：把未回复的 mention 入队。"""
        try:
            return self._enqueue(project, task_id)
        except Exception:  # noqa: BLE001
            log.warning("入队任务 %s/%s 的 @ 失败（忽略）", project, task_id, exc_info=True)
            return 0

    def inflight_for(self, project: str, task_id: str) -> list[dict]:
        with self._lock:
            return ([{"comment_id": c, "member_id": m}
                     for p, t, c, m in self._inflight if p == project and t == task_id])

    def stop(self) -> None:
        """停机：不再拾取新 @、取消尚未开始的排队项，并置位全部在途 stop_event，
        让运行在工具/轮次边界协作退出（llm 检查点抛 TaskStopped，不硬杀线程）。

        被中断的运行不回帖 → mention 留在待回复队列，下次启动 scan_pending
        自动续跑；进程退出等待以「一次在途模型调用」为上界。"""
        self._stopped = True
        with self._lock:
            events = list(self._inflight.values())
        for ev in events:
            ev.set()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def resume(self) -> None:
        """恢复服役（configure_mention_runner 重新注入解析器时调用）：shutdown
        过的线程池不可复用，重建；清掉停机时被取消的排队项所占名额。"""
        self._stopped = False
        with self._lock:
            self._inflight.clear()
        self._pool.shutdown(wait=False)
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="mention")

    # -- 内部 --

    def _safe_agents(self) -> dict:
        """注入的 Agent 名单解析器：映射或列表都统一成 {项目名: Agent}。"""
        try:
            return self._as_agent_map(self._agents())
        except Exception:  # noqa: BLE001
            return {}

    @staticmethod
    def _task_ids_with_comments(tasks_dir: Path) -> list[str]:
        root = comments_root(tasks_dir)
        ids = [p.stem for p in root.glob("*.jsonl")]
        done = root / "done"
        if done.is_dir():
            ids += [p.stem for p in done.glob("*.jsonl")]
        return sorted(set(ids))

    def _enqueue(self, project: str, task_id: str) -> int:
        agents = self._safe_agents()
        agent = agents.get(project)
        if agent is None:
            return 0
        conf = self.cfg()
        if not conf.enabled:
            return 0
        tasks_dir = Path(agent.tasks_dir)
        comments = read_comments(tasks_dir, task_id)
        started = 0
        for item in pending_mentions(tasks_dir, task_id, comments):
            c = item["comment"]
            key = (project, task_id, str(c["id"]), item["member_id"])
            with self._lock:
                if key in self._inflight or self._stopped:
                    continue
                if len(self._inflight) >= max(1, conf.max_concurrent):
                    continue
                if sum(1 for k in self._inflight if k[0] == project and k[1] == task_id) \
                        >= max(1, conf.max_per_task):
                    continue
                ev = threading.Event()
                self._inflight[key] = ev
            started += 1
            self._pool.submit(self._run, project, task_id, c, item["member_id"], ev)
        return started

    def _release(self, key: tuple[str, str, str, str]) -> None:
        with self._lock:
            self._inflight.pop(key, None)
        # 腾出名额后立刻补位（不入池会一直等到下一轮扫描）
        try:
            self.scan_pending()
        except Exception:  # noqa: BLE001
            pass

    def _member(self, agent: object, member_id: str) -> dict | None:
        members: dict = getattr(agent, "members", None) or {}
        if member_id in members:
            m = members[member_id]
            meta = (getattr(agent, "team_roles_meta", None) or {}).get(member_id) or {}
            return {"id": member_id, "name": str(m.get("name") or meta.get("name") or member_id),
                    "role": str(m.get("role") or meta.get("role") or ""),
                    "llm": m.get("llm"), "extra_prompt": str(m.get("extra_prompt") or ""),
                    "allow_test_scripts": bool(m.get("allow_test_scripts"))}
        if not members and member_id == SINGLE_AGENT_ID:
            # 单兵模式：项目 Agent 即执行器。TaskExecutor.llm 是 LLMConfig 本身
            # （执行器内部 LLMClient(self.llm) 直接拿它当配置），兼容替身的 .cfg 形态
            ex = getattr(agent, "executor", None)
            llm_obj = getattr(ex, "llm", None)
            llm_cfg = getattr(llm_obj, "cfg", None) or llm_obj
            if not getattr(llm_cfg, "model", ""):
                return None
            return {"id": SINGLE_AGENT_ID, "name": SINGLE_AGENT_NAME, "role": "",
                    "llm": llm_cfg, "extra_prompt": "", "allow_test_scripts": False}
        return None

    def _task_path(self, agent: object, task_id: str) -> Path | None:
        tasks_dir = Path(agent.tasks_dir)
        for cand in (tasks_dir / f"{task_id}.md", tasks_dir / "done" / f"{task_id}.md"):
            if cand.is_file():
                return cand
        return None

    def _diff_context(self, agent: object, task_id: str) -> str:
        """当前 diff：优先最近一次 run 的 diff.patch，否则主工作区 diff。"""
        try:
            from .runlog import get_run_store
            store = get_run_store()
            for run in store.list_runs(agent.project.name, task_id, 5):
                try:
                    data, _mime = store.read_artifact(
                        agent.project.name, str(run["run_id"]), "diff.patch")
                except (ValueError, OSError):
                    continue
                text = data.decode("utf-8", "replace")
                if text.strip():
                    return text[:MAX_DIFF_CHARS]
        except Exception:  # noqa: BLE001 — 台账是旁路
            pass
        try:
            ex = getattr(agent, "executor", None)
            if ex is not None and getattr(ex, "is_git_repo", False):
                text = str(ex._workspace_diff() or "")
                return text[:MAX_DIFF_CHARS]
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _thread_context(self, comments: list[dict], comment: dict,
                        max_items: int = RECENT_COMMENTS) -> str:
        """被 @ 那条评论所在的线程（reply_to 链）+ 其后的讨论，截断后拼成文本。"""
        by_id = {str(c["id"]): c for c in comments}
        chain: list[dict] = []
        cur = comment
        guard = 0
        while cur is not None and guard < 20:
            chain.append(cur)
            parent = str(cur.get("reply_to") or "")
            cur = by_id.get(parent) if parent else None
            guard += 1
        chain.reverse()
        seen = {str(c["id"]) for c in chain}
        try:
            idx = next(i for i, c in enumerate(comments) if str(c["id"]) == str(comment["id"]))
        except StopIteration:
            idx = len(comments) - 1
        after = [c for c in comments[idx + 1:] if str(c["id"]) not in seen][:max_items]
        lines: list[str] = []
        for c in (chain + after)[-max_items:]:
            a = c.get("author") or {}
            who = a.get("name") or a.get("id") or "?"
            body = str(c.get("body") or "").strip()
            if len(body) > RECENT_COMMENT_CHARS:
                body = body[:RECENT_COMMENT_CHARS] + "... (truncated)"
            lines.append(f"[{a.get('type', '')}] {who}: {body}")
        return "\n\n".join(lines)

    def _run(self, project: str, task_id: str, comment: dict, member_id: str,
             stop_event: threading.Event) -> None:
        key = (project, task_id, str(comment["id"]), member_id)
        agents = self._safe_agents()
        agent = agents.get(project)
        try:
            if self._stopped or agent is None:
                return
            member = self._member(agent, member_id)
            if member is None:
                self._post_status(agent, task_id, comment, member_id,
                                  f"成员 @{member_id} 已不在本项目小组中，无法征求其意见。")
                return
            # 归档任务（征求意见期间被归档）：终态说明并消费这次 @——不调模型，
            # 也不受每日上限约束（说明本身免费）。说明固定落在活跃 sidecar
            # （append_comment 的唯一写入点），随后并回归档文件保持线程完整
            tp = self._task_path(agent, task_id)
            if tp is not None and tp.parent.name == "done":
                self._post_status(agent, task_id, comment, member_id,
                                  "任务已归档，进入只读回看，不再征求意见。")
                move_comments(Path(agent.tasks_dir), task_id, archived=True)
                return
            conf = self.cfg()
            if runs_today(Path(agent.tasks_dir), task_id) >= max(1, conf.max_per_task_daily):
                # 每日上限：不调模型，回一条说明。说明不消费 mention（留在待回复
                # 队列，明日计数归零自动续跑，与文案承诺一致）；守卫保证同一天
                # 每对 (评论, 成员) 只说明一次，不因每轮扫描重复刷屏
                if not self._limit_notified(Path(agent.tasks_dir), task_id,
                                            str(comment["id"]), member_id):
                    self._post_status(
                        agent, task_id, comment, member_id,
                        f"已达本任务今日 @Agent 运行上限（{conf.max_per_task_daily} 次），"
                        "未征求 " + member["name"] + " 的意见；明日自动恢复或调高 "
                        "task_comments.max_per_task_daily。", consume=False)
                return
            self._execute(agent, task_id, comment, member, conf, stop_event)
        except Exception as e:  # noqa: BLE001 — 单次运行异常不能拖垮运行器
            log.warning("@Agent 运行异常 %s/%s：%s", project, task_id, e, exc_info=True)
            try:
                self._post_status(agent, task_id, comment, member_id,
                                  f"征求意见时出现异常：{e}")
            except Exception:  # noqa: BLE001
                pass
        finally:
            self._release(key)

    def _post_status(self, agent: object, task_id: str, comment: dict,
                     member_id: str, text: str, *, consume: bool = True) -> None:
        """系统状态说明。consume=True（终态：成员离组/预算耗尽/运行失败）带
        mention_of 消费这次 @；consume=False（可恢复：每日上限）不带——mention
        留在待回复队列，条件消失后由下一次扫描自动续跑。"""
        append_comment(
            Path(agent.tasks_dir), task_id,
            author={"type": "system", "id": "system", "name": "系统"},
            body=text, reply_to=str(comment["id"]), kind="mention_status",
            mention_of=member_id if consume else "",
            **({} if consume else {"member": member_id}))

    @staticmethod
    def _limit_notified(tasks_dir: Path, task_id: str,
                        comment_id: str, member_id: str) -> bool:
        """今天是否已给这对 (评论, 成员) 发过上限说明。

        文件真值（进程重启也不重复刷屏）；与「每日」对齐按本地日期判定。"""
        today = _dt.date.today().isoformat()
        return any(c.get("kind") == "mention_status"
                   and str(c.get("reply_to") or "") == comment_id
                   and str(c.get("member") or "") == member_id
                   and str(c.get("created_at") or "").startswith(today)
                   for c in read_comments(tasks_dir, task_id))

    def _execute(self, agent: object, task_id: str, comment: dict,
                 member: dict, conf: Any, stop_event: threading.Event) -> None:
        from .budget import BudgetTracker, get_budget_config, project_budget_exhausted
        from .llm import BudgetExceeded, FinishSignal, LLMClient, TaskStopped, finish_response
        from .prompts import build_role_prompt_extra
        from .skills import skill_bodies
        from .tools import ToolContext

        tasks_dir = Path(agent.tasks_dir)
        task_path = self._task_path(agent, task_id)
        task = parse_task_file(task_path) if task_path is not None else None
        if task is None or task.error:
            self._post_status(agent, task_id, comment, member["id"],
                              "任务文件不存在或无法解析，未征求意见。")
            return

        # 项目当日预算已耗尽：不调模型，直接回帖说明
        try:
            exhausted, _day = project_budget_exhausted(agent.project.name)
        except Exception:  # noqa: BLE001
            exhausted = False
        if exhausted:
            self._post_status(agent, task_id, comment, member["id"],
                              "项目今日 token 预算已用尽，未调用模型征求意见；"
                              "预算恢复后重新 @ 即可。")
            return

        comments = read_comments(tasks_dir, task_id)
        # 运行台账：一次 @ 运行 = 一个独立 run（role = 成员 ID）
        recorder = None
        try:
            from .runlog import get_run_store
            recorder = get_run_store().new_run(
                agent.project.name, task_id, role=member["id"],
                agent_name=member["name"], model=getattr(member["llm"], "model", ""))
        except Exception:  # noqa: BLE001 — 台账绝不能阻断
            recorder = None

        role = str(member.get("role") or "")
        extra = build_role_prompt_extra(
            role or "custom", member["name"], getattr(agent, "team_roles_meta", None),
            allow_test_scripts=False, extra_prompt=member.get("extra_prompt") or "")
        system_prompt = (
            f"You are member {member['name']} of project \"{agent.project.name}\""
            + (f" (role: {role})" if role else "") + ".\n"
            "A human mentioned you in a task comment thread and wants your professional opinion based on your role.\n\n"
            "## Rules\n"
            "1. This run is **read-only**: you may only use list_dir / find_files / read_file / grep / read_skill to inspect code;"
            " you cannot modify any file or run commands.\n"
            "2. Your opinion is **advice only** and will not change task state automatically; be direct and concise.\n"
            "3. Do 2-5 rounds of inspection when code verification is needed; stop once you have enough information.\n"
            "4. Conclude by calling the `finish` tool: action \"completed\", `summary` one sentence, and `notes` the full"
            " human-readable opinion in Markdown (prefer <=300 chars, list risks, suggested approach, and file paths).\n\n"
            + extra
        )
        ctx = ToolContext(
            root=agent.project.path,
            skills=skill_bodies(getattr(agent, "_load_skills", lambda: [])() or []),
            enabled_tools=MENTION_TOOLS,
            # 停机协作取消用：stop() 置位后，llm 在工具/轮次边界抛 TaskStopped
            stop_event=stop_event,
            current_task=task,
            run_recorder=recorder,
            produces_code=False,
        )
        client = LLMClient(member["llm"])
        if recorder is not None:
            client.event_sink = recorder.event
        try:
            bcfg = get_budget_config()
            if bcfg.enabled:
                client.budget = BudgetTracker(agent.project.name, task_id, config=bcfg)
        except Exception:  # noqa: BLE001 — 计量器失败不阻断
            client.budget = None
        client.reset(system_prompt)

        diff = self._diff_context(agent, task_id)
        body = (f"Task body (truncated to 6000 chars):\n{task.description[:6000]}" if task.description else "")
        prompt = (
            f"## Task: {task.title} (ID: {task.id}, priority {task.priority})\n\n"
            f"{body}\n\n"
            f"## Comment Thread (the @ in the last comment is asking you)\n\n"
            f"{self._thread_context(comments, comment)}\n\n"
            + (f"## Current Changes (diff, may be truncated)\n```diff\n{diff}\n```\n\n" if diff else "")
            + "Please give your opinion (call finish with the conclusion)."
        )

        def _finish(outcome: str, reason: str, **extra_meta: Any) -> None:
            if recorder is not None:
                try:
                    recorder.finish(outcome, reason, **extra_meta)
                except Exception:  # noqa: BLE001
                    pass

        try:
            try:
                resp = client.run_task_loop(prompt, ctx, max_turns=max(1, int(conf.max_turns)))
            except FinishSignal as sig:
                resp = finish_response(sig.payload)
            text = (resp.notes or resp.summary or "").strip()
            if resp.action != "completed":
                text = (text + "\n\n" if text else "") + \
                    f"（成员未能给出完整结论：{resp.summary or resp.action}）"
            append_comment(
                tasks_dir, task_id,
                author={"type": "agent", "id": member["id"], "name": member["name"]},
                body=text[:MAX_AGENT_BODY_CHARS] or "（无意见）",
                reply_to=str(comment["id"]), kind="comment",
                run_id=getattr(recorder, "run_id", ""), mention_of=member["id"])
            _finish("done" if resp.action == "completed" else "blocked",
                    "mention_opinion", tokens=dict(client.usage))
        except BudgetExceeded as e:
            self._post_status(agent, task_id, comment, member["id"],
                              f"征求意见时触发预算硬闸（{e}），已停止。")
            _finish("blocked", "budget_exceeded", tokens=dict(client.usage))
        except TaskStopped:
            _finish("cancelled", "stopped", tokens=dict(client.usage))
        except Exception as e:  # noqa: BLE001 — LLMError 等：回帖说明，不无限重试
            self._post_status(agent, task_id, comment, member["id"],
                              f"成员 {member['name']} 征求意见失败：{e}")
            _finish("error", "mention_failed", tokens=dict(client.usage))
        finally:
            try:
                from .usage import get_usage_store
                u = client.usage
                get_usage_store().record(
                    agent.project.name, task_id, "comment", int(u.get("turns", 0)),
                    int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0)),
                    getattr(member["llm"], "model", ""), kind="comment",
                    role=member["id"], agent_name=member["name"])
            except Exception:  # noqa: BLE001 — 台账是旁路
                pass


_RUNNER: MentionRunner | None = None
_RUNNER_LOCK = threading.Lock()


def configure_mention_runner(agents_resolver: Callable[[], dict],
                             config_resolver: Callable[[], Any]) -> MentionRunner:
    """注入 agents/配置解析器（由 Scheduler 启动时调用一次；看板/Web 复用同一
    单例，不重复注入）。对已停机的运行器重新注入 = 恢复服役（重建线程池）。"""
    global _RUNNER
    with _RUNNER_LOCK:
        if _RUNNER is None:
            _RUNNER = MentionRunner(agents_resolver, config_resolver)
        else:
            _RUNNER._agents = agents_resolver
            _RUNNER._config = config_resolver
            _RUNNER.resume()
        return _RUNNER


def get_mention_runner() -> MentionRunner | None:
    return _RUNNER


__all__ = [
    "COMMENTS_DIRNAME",
    "MAX_BODY_CHARS",
    "MENTION_TOOLS",
    "MentionRunner",
    "append_comment",
    "comment_file",
    "comment_summary",
    "comments_root",
    "configure_mention_runner",
    "delete_comments",
    "get_mention_runner",
    "mention_candidates",
    "move_comments",
    "parse_mentions",
    "pending_mentions",
    "read_comments",
    "runs_today",
]
