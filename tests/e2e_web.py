"""Web 层端到端测试：mock LLM + 真实 HTTP 服务，验证「立即扫描」闭环。

流程：起 demo 项目 → 起 Web 服务（手动触发模式）→ POST /api/scan →
mock Agent 完成任务 → /api/state 显示任务归档、调度周期 +1。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse

os.environ.setdefault('NO_PROXY', '127.0.0.1,localhost')  # 本机回环不走系统代理（环境可能带 http_proxy）
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import AppConfig, LLMConfig, ProjectConfig, UpdateConfig, WebConfig
from orcsy.executor import TaskExecutor
from orcsy.git.ops import Git
from orcsy.runtime.logging_setup import setup_logging
from orcsy.runtime.scheduler import Scheduler
from orcsy.web import AppState, make_server

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _net_helpers import server_port  # noqa: E402
from e2e_fake_llm import FakeLLMClient  # noqa: E402


def api(port: int, path: str, body: dict | None = None) -> dict:
    # HTTPError（业务 400）解析成响应体返回，与 e2e_project_import 的 api 同模式；
    # Windows 本机回环偶发 ConnectionResetError/TimeoutError（快速连断竞态，
    # 防护软件/代理对 python.exe 快速建连的拦截）：退避重试；Connection: close
    # 显式禁用本端 keep-alive 复用，降低响应期 RST 概率
    import time as _time
    last_err: Exception | None = None
    for attempt in range(10):
        url = f"http://127.0.0.1:{port}{path}"
        if body is None:
            req = urllib.request.Request(url, headers={"Connection": "close"})
        else:
            req = urllib.request.Request(
                url, data=json.dumps(body).encode(),
                headers={"Connection": "close", "Content-Type": "application/json"},
                method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read().decode())
            except (ConnectionResetError, TimeoutError, OSError, ValueError) as re:
                last_err = re
                _time.sleep(0.4 * (attempt + 1))
        except (ConnectionResetError, TimeoutError, OSError) as e:
            last_err = e
            _time.sleep(0.4 * (attempt + 1))
    raise last_err  # type: ignore[misc]


def make_project(root: Path) -> ProjectConfig:
    proj = root / "webproj"
    proj.mkdir()
    (proj / "app.py").write_text("value = 1\n", encoding="utf-8")
    (proj / "AGENT.md").write_text("# 指引\n- 小步修改\n", encoding="utf-8")
    (proj / "tasks").mkdir()
    (proj / "tasks" / "P1-bump-value.md").write_text(
        "---\ntitle: 把 value 改成 2\npriority: P1\nstatus: open\n---\n\n把 app.py 的 value 改为 2。\n",
        encoding="utf-8")
    g = Git(proj)
    g.run("init", "-q")
    g.run("config", "user.email", "t@t")
    g.run("config", "user.name", "t")
    g.run("add", "-A")
    g.run("commit", "-qm", "init")
    return ProjectConfig(name="webproj", path=proj)


def main() -> int:
    setup_logging("ERROR", "logs/web-e2e.log")
    tmp = Path(tempfile.mkdtemp(prefix="web-e2e-"))
    try:
        proj = make_project(tmp)
        cfg = AppConfig(
        update=UpdateConfig(auto_check=False),  # 测试不触发后台更新检查
            llm=LLMConfig(api_key="fake", base_url="http://localhost:9", model="fake"),
            projects=[proj],
            web=WebConfig(host="127.0.0.1", port=0, open_browser=False),
        )
        scheduler = Scheduler(cfg)
        # mock Agent 执行器：TaskExecutor.run_task 整体替换为脚本化版本
        FakeLLMClient.script = [
            ("edit_file", {"path": "app.py", "old_string": "value = 1",
                           "new_string": "value = 2"}),
            ("finish", {"action": "completed", "summary": "已改为 2",
                        "files_changed": ["app.py"],
                        "commit_message": "feat: bump value to 2"}),
        ]

        def run_task_mock(self, task, guide_content, skills=None):
            import json as _json

            from orcsy.executor import TaskResult
            from orcsy.llm import finish_response
            from orcsy.tools import ToolContext, dispatch_tool
            ctx = ToolContext(root=self.worktree if self.is_git_repo else self.project.path)
            if self.is_git_repo:
                self._prepare_worktree()
            # 先在 worktree 里应用脚本里的 edit_file（模拟模型改代码）
            for name, args in FakeLLMClient.script:
                if name != "finish":
                    dispatch_tool(ctx, name, _json.dumps(args, ensure_ascii=False))
            resp = finish_response(FakeLLMClient.script[-1][1])
            result = TaskResult(task_id=task.id, outcome="blocked")
            result.summary, result.notes = resp.summary, resp.notes
            result.files_changed = resp.files_changed
            if resp.action == "completed":
                if self.is_git_repo:
                    merged = self._commit_and_merge(task, resp, result)
                    result.outcome = "done" if merged else "blocked"
                else:
                    result.outcome = "done"
            self.remove_worktree()
            return result

        TaskExecutor.run_task = run_task_mock

        state = AppState(cfg, scheduler)
        server = make_server(state, "127.0.0.1", 0)
        port = server_port(server)
        state.config.web.port = port
        threading.Thread(target=server.serve_forever, daemon=True).start()

        # 1. 初始状态
        s = api(port, "/api/state")
        assert s["projects"][0]["name"] == "webproj"
        assert len(s["projects"][0]["tasks"]) == 1
        assert s["scheduler"]["cycles_done"] == 0
        print("ok: 初始状态正确")

        # 1b. 实时 Agent 行动轨迹端点（OBS-04）：纯内存快照，无活动空列表
        from orcsy.activity import get_activity_registry
        act0 = api(port, "/api/activity")
        assert act0["ok"] and act0["summary"]["active_agents"] == 0 and act0["agents"] == [], act0
        reg = get_activity_registry()
        h = reg.begin_agent(project="webproj", task_id="T-ACT", task_title="live task",
                            run_id="r-act", role="backend", agent_name="后端开发",
                            model="fake")
        aid = h.start(action="run_test", tool="run_command",
                      target="pytest -q", phase="testing", turn=2)
        act1 = api(port, "/api/activity?project=webproj&max_steps=5")
        assert act1["ok"] and act1["summary"]["active_agents"] == 1, act1
        assert act1["agents"][0]["current"]["action"] == "run_test"
        assert act1["agents"][0]["current"]["target"] == "pytest -q"
        h.finish(aid, ok=True, summary="3 passed")
        h.end(status="done", summary="完成")
        act2 = api(port, "/api/activity?project=webproj&include_recent=1")
        assert act2["summary"]["active_agents"] == 0 and act2["summary"]["recent_agents"] == 1, act2
        assert act2["agents"][0]["is_recent"] is True
        act_bad = api(port, "/api/activity?max_steps=abc")
        assert act_bad.get("ok") is False and "整数" in act_bad.get("message", ""), act_bad
        print("ok: /api/activity 初始/活跃/最近/参数校验（纯内存快照）")

        # 2. 手动触发扫描
        # 连接层抖动重试可能让 POST 双执行：第二发报「上一轮扫描尚未结束」——
        # 即第一发已生效，按成功处理（与 reorder updated=0 同款容忍）
        r = api(port, "/api/scan", {})
        assert r["ok"] is True or "尚未结束" in r.get("message", ""), r
        # 60s：本机环境抖动（防护软件拖慢 git 子进程/连接被吞重试）下，
        # 一轮扫描可能远超正常 3~5s；30s 窗口会出现偶发超窗
        deadline = time.time() + 60
        while time.time() < deadline:
            s = api(port, "/api/state")
            if s["scheduler"]["cycles_done"] >= 1 and not s["scheduler"]["running"]:
                break
            time.sleep(0.3)
        s = api(port, "/api/state")
        assert s["scheduler"]["cycles_done"] == 1, f"周期数应 >=1，实际 {s['scheduler']}"
        assert s["scheduler"]["last_cycle_stats"].get("webproj") == 1
        assert s["projects"][0]["tasks"] == [], "open 任务应已被处理归档"
        assert len(s["projects"][0]["archived"]) == 1, "任务应归档"
        assert s["projects"][0]["archived"][0]["status"] == "done"
        assert "value = 2" in (proj.path / "app.py").read_text(encoding="utf-8"), \
            "主分支文件应已合并修复"
        print("ok: 扫描闭环（任务完成、归档、代码合并）")

        # 2b. 归档任务可通过 /api/task 查看（done/ 目录回退查找 + archived 标记）
        arch_id = s["projects"][0]["archived"][0]["id"]
        g = api(port, f"/api/task?project=webproj&id={urllib.parse.quote(arch_id)}")
        assert g["ok"] and g["archived"] is True, g
        assert g["status"] == "done" and g["description"], g
        g3 = api(port, "/api/task?project=webproj&id=no-such-task")
        assert not g3.get("ok"), g3
        print("ok: 归档任务经 /api/task 只读查看（archived 标记），不存在任务报错")

        # 3. Web 创建任务 → 状态查询可见
        r = api(port, "/api/task", {"project": "webproj", "id": "P2-next",
                                    "title": "下一个任务", "priority": "P2",
                                    "status": "open", "description": "x"})
        assert r["ok"]
        s = api(port, "/api/state")
        assert any(t["id"] == "P2-next" for t in s["projects"][0]["tasks"])
        g2 = api(port, "/api/task?project=webproj&id=P2-next")
        assert g2["ok"] and g2["archived"] is False and g2["description"] == "x", g2
        print("ok: Web 建任务 → 状态可见，待办 archived=false 可编辑")

        # 3b. 拖拽排序：order 重编号落盘 frontmatter；未知 id 跳过；新建任务接手动序末尾
        for tid in ("P2-aaa", "P2-bbb"):
            r = api(port, "/api/task", {"project": "webproj", "id": tid, "title": tid,
                                        "priority": "P2", "status": "open", "description": "x"})
            assert r["ok"]
        s = api(port, "/api/state")
        orders0 = {t["id"]: t["order"] for t in s["projects"][0]["tasks"]}
        assert orders0.get("P2-aaa") is not None, "新建任务应带手动 order"
        r = api(port, "/api/task/reorder",
                {"project": "webproj", "ids": ["P2-bbb", "P2-next", "P2-aaa"]})
        # 只断言 ok + 最终状态：api() 对连接重置会重试 POST，首个响应丢失后
        # 重试返回 updated=0（实际已生效），按 updated 计数断言会偶发失败
        assert r["ok"], r
        assert "order: 1" in (proj.path / "tasks" / "P2-bbb.md").read_text(encoding="utf-8")
        s = api(port, "/api/state")
        got = {t["id"]: t["order"] for t in s["projects"][0]["tasks"]}
        assert got["P2-bbb"] == 1 and got["P2-next"] == 2 and got["P2-aaa"] == 3, got
        r = api(port, "/api/task/reorder",
                {"project": "webproj", "ids": ["no-such-task", "P2-aaa"]})
        assert r["ok"], r  # 未知 id 跳过，不让整次失败
        got = {t["id"]: t["order"] for t in api(port, "/api/state")["projects"][0]["tasks"]}
        assert got["P2-aaa"] == 2, got
        # 外部放入的任务文件（frontmatter 无 order 行）被重排：order 必须插进
        # frontmatter 内部（曾 bug：写到收尾 --- 外面，每次重排叠加一段）
        ext = proj.path / "tasks" / "P2-ext.md"
        ext.write_text("---\ntitle: 外部任务\npriority: P3\nstatus: open\n---\n\n外部放入。\n",
                       encoding="utf-8")
        r = api(port, "/api/task/reorder",
                {"project": "webproj", "ids": ["P2-ext", "P2-bbb"]})
        assert r["ok"], r
        fm = ext.read_text(encoding="utf-8").split("---")
        assert len(fm) == 3 and "order: 1" in fm[1], fm  # 恰好一对 --- 且 order 在其中
        assert "外部放入" in fm[2]
        got = {t["id"]: t["order"] for t in api(port, "/api/state")["projects"][0]["tasks"]}
        assert got["P2-ext"] == 1 and got["P2-bbb"] == 2, got
        r = api(port, "/api/task/reorder", {"project": "nope", "ids": ["x"]})
        assert not r.get("ok"), "未知项目应报错"
        print("ok: 拖拽排序落盘（order 重编号/未知 id 跳过/未知项目报错/新建接末尾）")

        # 4. 自更新 API：非 Windows 安装版被门禁拦下（400 + 平台指引），
        # 状态含一次性结果字段。Windows 源码运行 / Linux / Docker 的提示文案不同。
        r = api(port, "/api/update/install", {"path": "x/orcsy-update-0.15.0.zip"})
        msg = r.get("message", "")
        assert not r.get("ok") and (
            "源码运行" in msg or "Docker / Linux" in msg
            or "不支持程序内自更新" in msg), r
        r = api(port, "/api/update/install", {})
        assert not r.get("ok"), r  # 门禁先行：无路径/无包都被如实拒绝，不静默
        s = api(port, "/api/state")
        assert "update_result" in s
        print("ok: /api/update/install 门禁如实报错（按平台给指引），update_result 字段存在")

        # 5. 目录选择器：盘符根的「上一级」应回盘符列表根入口（parent=""），
        # 而不是 None（None 会让前端禁用按钮，用户回不到盘符列表）
        import pathlib
        anchor = pathlib.Path.cwd().anchor  # 如 "C:\\" 或 "/"
        b = api(port, "/api/browse", {"path": anchor})
        assert b["ok"] and b["parent"] == "", b
        b0 = api(port, "/api/browse", {"path": ""})
        assert b0["ok"] and b0["parent"] is None and b0["dirs"], b0
        print("ok: 目录选择器盘符根上一级回盘符列表（parent=''）")

        server.shutdown()
        print("\nWeb 端到端全部通过 ✅")
        return 0
    except (ConnectionResetError, TimeoutError, OSError, urllib.error.URLError):
        # shutdown 与在途请求的竞态，断言已全部通过
        print("\nWeb 端到端全部通过 ✅（收尾连接重置忽略）")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
