"""任务评论 @Agent 运行器：MentionRunner 与单例注入（从 orcsy/task_comments.py 拆出）。"""

from __future__ import annotations

import datetime as _dt
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from orcsy.tasks.comments.mentions import (
    MENTION_TOOLS,
    SINGLE_AGENT_ID,
    SINGLE_AGENT_NAME,
    pending_mentions,
    runs_today,
)
from orcsy.tasks.comments.store import (
    MAX_AGENT_BODY_CHARS,
    MAX_DIFF_CHARS,
    RECENT_COMMENT_CHARS,
    RECENT_COMMENTS,
    append_comment,
    comments_root,
    log,
    move_comments,
    read_comments,
)
from orcsy.tasks.model import parse_task_file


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
            return conf.task_comments
        except Exception:  # noqa: BLE001 — 取不到配置按默认值
            from orcsy.config import TaskCommentsConfig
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

    def _member(self, agent: Any, member_id: str) -> dict | None:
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

    def _task_path(self, agent: Any, task_id: str) -> Path | None:
        tasks_dir = Path(agent.tasks_dir)
        for cand in (tasks_dir / f"{task_id}.md", tasks_dir / "done" / f"{task_id}.md"):
            if cand.is_file():
                return cand
        return None

    def _diff_context(self, agent: Any, task_id: str) -> str:
        """当前 diff：优先最近一次 run 的 diff.patch，否则主工作区 diff。"""
        try:
            from orcsy.runlog import get_run_store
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

    def _post_status(self, agent: Any, task_id: str, comment: dict,
                     member_id: str, text: str, *, consume: bool = True) -> None:
        """系统状态说明。consume=True（终态：成员离组/预算耗尽/运行失败）带
        mention_of 消费这次 @；consume=False（可恢复：每日上限）不带——mention
        留在待回复队列，条件消失后由下一次扫描自动续跑。"""
        extra_kwargs: dict[str, Any] = {} if consume else {"member": member_id}
        append_comment(
            Path(agent.tasks_dir), task_id,
            author={"type": "system", "id": "system", "name": "系统"},
            body=text, reply_to=str(comment["id"]), kind="mention_status",
            mention_of=member_id if consume else "",
            **extra_kwargs)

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

    def _execute(self, agent: Any, task_id: str, comment: dict,
                 member: dict, conf: Any, stop_event: threading.Event) -> None:
        from orcsy.llm import BudgetExceeded, FinishSignal, LLMClient, TaskStopped, finish_response
        from orcsy.runtime.budget import BudgetTracker, get_budget_config, project_budget_exhausted
        from orcsy.runtime.prompts import build_role_prompt_extra
        from orcsy.runtime.skills import skill_bodies
        from orcsy.tools import ToolContext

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
            from orcsy.runlog import get_run_store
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
                from orcsy.runtime.usage import get_usage_store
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
    "MentionRunner",
    "_RUNNER",
    "_RUNNER_LOCK",
    "configure_mention_runner",
    "get_mention_runner",
]
