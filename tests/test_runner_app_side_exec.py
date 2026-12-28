"""App 侧执行策略自检：已迁入 Runner 的路径走 Runner，未迁移路径必须 fail closed。

覆盖 dev_server_start、外部 Harness 预检、CI 门禁、合入前重测、评测验收，以及 App 自身
git 操作不执行仓库钩子；CI 门禁 / 合入前重测 / 评测验收在 Runner 模式下经 mock Runner
完成（App 侧不启动项目子进程），Runner 不可用时 fail closed（RunnerUnavailable）；
ORCSY_RUNNER_ALLOW_APP_SIDE_EXEC=1 显式放行后恢复旧行为；未配置 Runner 的本地模式完全
不受影响。

运行：uv run python tests/test_runner_app_side_exec.py
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import CIStepConfig, LLMConfig, ProjectCIConfig, ProjectConfig, ReviewConfig  # noqa: E402
from orcsy.executor import TaskExecutor  # noqa: E402
from orcsy.git.ops import Git  # noqa: E402
from orcsy.integrations.harness import HarnessSpec  # noqa: E402
from orcsy.runtime.devserver import DevServerManager  # noqa: E402
from orcsy.runtime.evaluation import _run_acceptance  # noqa: E402
from orcsy.runtime.runner import (  # noqa: E402
    AppSideExecRefused,
    RunnerClient,
    RunnerUnavailable,
    app_side_exec_allowed,
    app_side_exec_refusal,
    runner_health,
    set_runner_for_tests,
)
from orcsy.security.ci_gate import run_ci_gate  # noqa: E402
from orcsy.security.premerge import PremergeError, verify_candidate  # noqa: E402
from orcsy.tasks.model import parse_task_file  # noqa: E402
from orcsy.tools import ToolContext  # noqa: E402
from orcsy.tools.debug import tool_dev_server_start  # noqa: E402

OPT_IN = "ORCSY_RUNNER_ALLOW_APP_SIDE_EXEC"
# 策略会改写这几个环境变量来禁用 git 钩子；每段用例结束后原样恢复
_GIT_ENV = ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0",
            "GIT_CONFIG_KEY_1", "GIT_CONFIG_VALUE_1")
HOOK_MARKER_ENV = "ORCSY_TEST_HOOK_MARKER"


@contextlib.contextmanager
def runner_mode(*, allow: bool = False) -> Iterator[None]:
    """进入「已配置 Runner」模式；allow=True 模拟部署方显式放行。"""
    saved = {key: os.environ.get(key) for key in (OPT_IN, *_GIT_ENV)}
    try:
        if allow:
            os.environ[OPT_IN] = "1"
        else:
            os.environ.pop(OPT_IN, None)
        set_runner_for_tests(RunnerClient(tcp=("127.0.0.1", 1), timeout=0.1))
        yield
    finally:
        set_runner_for_tests(None)
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@contextlib.contextmanager
def scratch_dir(prefix: str) -> Iterator[Path]:
    root = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True,
                                   encoding="utf-8", errors="replace").strip()


def _ci(marker: Path) -> ProjectCIConfig:
    # 步骤一旦真的执行，就会落下 marker 文件
    step = CIStepConfig("unit", [sys.executable, "-c", f"open(r'{marker}','w').write('x')"])
    return ProjectCIConfig(enabled=True, steps=[step])


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def event(self, kind: str, **data) -> None:
        self.events.append((kind, data))


def _session(mgr: DevServerManager) -> SimpleNamespace:
    return SimpleNamespace(services=mgr)


# ---- 本地模式：未配置 Runner 时一切照旧 ----

def check_local_mode_untouched() -> None:
    git_env_before = {key: os.environ.get(key) for key in _GIT_ENV}
    assert app_side_exec_refusal("X") == "", "本地模式不应拒绝任何路径"
    assert runner_health(refresh=True)["app_side_exec"] == ""

    with scratch_dir("orcsy-appside-local-") as root:
        marker = root / "ci-ran"
        res = run_ci_gate(_ci(marker), work_root=root, allowed_commands=["python"])
        assert res.verdict == "pass" and marker.exists(), (res.verdict, res.error)
        acc = _run_acceptance([sys.executable, "-c", "print('ok')"], root, ["python*"])
        assert acc["passed"] is True, acc

        mgr = DevServerManager(root=root, allowed_commands=["python*"])
        try:
            started = mgr.start("web", [sys.executable, "-c", "import time; time.sleep(30)"])
            assert started["pid"] and mgr.active_snapshot(), started
        finally:
            mgr.close()
    assert git_env_before == {key: os.environ.get(key) for key in _GIT_ENV}, "本地模式不得改写 git 环境"
    print("ok: 本地模式不受影响（CI 门禁 / 评测验收 / dev_server 照常执行）")


# ---- dev_server_start ----

def check_dev_server_refused() -> None:
    with scratch_dir("orcsy-appside-dev-") as root, runner_mode():
        mgr = DevServerManager(root=root, allowed_commands=["python*"])
        recorder = _Recorder()
        ctx = ToolContext(root=root, allowed_commands=["python*"], run_recorder=recorder,
                          session=_session(mgr))
        try:
            try:
                mgr.start("web", [sys.executable, "-c", "import time; time.sleep(30)"])
                raise AssertionError("配置了 Runner 时不应在 App 内启动后台服务")
            except AppSideExecRefused as exc:
                assert OPT_IN in str(exc), exc
            assert mgr.active_snapshot() == [], "不得留下任何进程"

            out = tool_dev_server_start(ctx, {"name": "web",
                                              "command": [sys.executable, "-c", "import time"]})
            assert out.startswith("错误：已配置 Runner"), out
            assert "run_command" in out and OPT_IN in out, out
            assert mgr.active_snapshot() == []
            kinds = [(kind, data.get("action")) for kind, data in recorder.events]
            assert ("security_event", "app_side_exec_refused") in kinds, kinds
        finally:
            mgr.close()
    print("ok: dev_server_start 在 Runner 模式下被拒绝且留审计事件")


def check_dev_server_allowed_by_opt_in() -> None:
    with scratch_dir("orcsy-appside-dev-allow-") as root, runner_mode(allow=True):
        assert app_side_exec_allowed() is True
        mgr = DevServerManager(root=root, allowed_commands=["python*"])
        ctx = ToolContext(root=root, allowed_commands=["python*"], run_recorder=_Recorder(),
                          session=_session(mgr))
        try:
            out = tool_dev_server_start(ctx, {"name": "web",
                                              "command": [sys.executable, "-c", "import time; time.sleep(30)"]})
            assert out.startswith("服务 'web' 已成功"), out
            assert mgr.active_snapshot(), "显式放行后应恢复旧行为"
        finally:
            mgr.close()
    print("ok: ORCSY_RUNNER_ALLOW_APP_SIDE_EXEC=1 时 dev_server_start 恢复可用")


# ---- CI 门禁 / 合入前重测 / 评测验收 ----

def check_gates_refused() -> None:
    """Runner 不可用（已配置但连不上）：三条已迁移路径均 fail closed 且不在 App 执行。"""
    with scratch_dir("orcsy-appside-gates-") as root, runner_mode():
        marker = root / "ci-ran"
        res = run_ci_gate(_ci(marker), work_root=root, allowed_commands=["python"])
        assert res.verdict == "error", (res.verdict, res.error)
        assert res.steps and "Runner 不可用" in res.steps[0].error, res.steps
        assert "Runner 不可用" in (res.error or ""), res.error
        assert not marker.exists(), "Runner 不可用时 CI 步骤不得在 App 侧执行"

        acc = _run_acceptance([sys.executable, "-c", "print('ok')"], root, ["python*"])
        assert acc["passed"] is False and acc["exit_code"] is None, acc
        assert "Runner 不可用" in acc["output"], acc

        _git(root, "init", "-b", "main")
        _git(root, "config", "user.name", "Test")
        _git(root, "config", "user.email", "test@example.org")
        (root / "base.txt").write_text("base", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "commit", "-m", "base")
        _git(root, "checkout", "-b", "task")
        (root / "feature.txt").write_text("feature", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "commit", "-m", "feature")
        _git(root, "checkout", "-q", "main")
        try:
            verify_candidate(Git(root), "main", "task",
                             [sys.executable, "-c", "print('ran')"], ["python*"])
            raise AssertionError("合入前重测不应在 App 内执行")
        except PremergeError as exc:
            assert "Runner 不可用" in str(exc), exc
        worktrees = [ln for ln in _git(root, "worktree", "list", "--porcelain").splitlines()
                     if ln.startswith("worktree ")]
        assert len(worktrees) == 1, "Runner 不可用时应清理候选 worktree，不遗留"
    print("ok: Runner 不可用时 CI 门禁 / 合入前重测 / 评测验收均 fail closed 且不在 App 执行")


class _CountingClient(RunnerClient):
    """记录经 RunnerClient.run 发出的请求，验证各门禁确实走了 Runner。"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.jobs: list[tuple[list[str], dict]] = []

    def run(self, command, **kwargs):  # noqa: ANN001, ANN003
        # 回环偶发 RST：失败不计数，成功后只记录一次
        last: Exception | None = None
        for attempt in range(10):
            try:
                result = super().run(command, **kwargs)
                self.jobs.append((list(command), kwargs))
                return result
            except RunnerUnavailable as exc:
                last = exc
                if attempt == 9:
                    raise
                time.sleep(0.25 * (attempt + 1))
        raise last  # type: ignore[misc]


def check_gates_via_mock_runner() -> None:
    """未设置 OPT_IN 时，CI 门禁 / 合入前重测 / 评测验收经 Runner 完成。"""
    from orcsy.runtime import evaluation as eval_mod
    from orcsy.runtime.runner import RunnerServer
    from orcsy.security import ci_gate, premerge

    with scratch_dir("orcsy-appside-mockrunner-") as root:
        server = RunnerServer(root=root, tcp=("127.0.0.1", 0))
        server.start_background()
        client = _CountingClient(tcp=server.address)  # type: ignore[arg-type]
        saved_env = {key: os.environ.get(key) for key in (OPT_IN, *_GIT_ENV)}
        orig_local = (ci_gate._run_step_local, premerge._run_candidate_local,
                      eval_mod._run_acceptance_local)

        def _local_boom(*args, **kwargs):  # noqa: ANN002, ANN003
            raise AssertionError("Runner 模式下不得在 App 侧启动项目子进程")

        try:
            os.environ.pop(OPT_IN, None)
            set_runner_for_tests(client)
            ci_gate._run_step_local = _local_boom
            premerge._run_candidate_local = _local_boom
            eval_mod._run_acceptance_local = _local_boom

            # 1) CI 门禁：步骤命令在 Runner 内执行并写出 marker
            marker = root / "ci-ran"
            res = run_ci_gate(_ci(marker), work_root=root, allowed_commands=["python"])
            assert res.verdict == "pass" and marker.exists(), (res.verdict, res.error)
            assert len(client.jobs) == 1 and client.jobs[0][1]["cwd"] == root, client.jobs

            # 2) 评测验收：经 Runner 执行并回传输出
            acc = _run_acceptance(
                [sys.executable, "-c", "print('EVAL_OK')"], root, ["python*"])
            assert acc["passed"] is True and acc["exit_code"] == 0, acc
            assert "EVAL_OK" in acc["output"], acc
            assert len(client.jobs) == 2 and client.jobs[1][1]["cwd"] == root, client.jobs

            # 3) 合入前重测：候选 worktree 落在 Runner 根目录内并在 Runner 内执行
            repo = root / "repo"
            repo.mkdir()
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "user.name", "Test")
            _git(repo, "config", "user.email", "test@example.org")
            (repo / "base.txt").write_text("base", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "base")
            _git(repo, "checkout", "-b", "task")
            (repo / "feature.txt").write_text("feature", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "feature")
            _git(repo, "checkout", "-q", "main")
            tested_sha, output = verify_candidate(
                Git(repo), "main", "task",
                [sys.executable, "-c", "print('PREMRGE_OK')"], ["python*"])
            assert tested_sha == _git(repo, "rev-parse", "main")
            assert "PREMRGE_OK" in output, output
            assert len(client.jobs) == 3, client.jobs
            cand_cwd = Path(client.jobs[2][1]["cwd"])
            assert repo.resolve() in cand_cwd.resolve().parents, cand_cwd
            assert _git(repo, "status", "--porcelain") == "", "候选清理后主工作区应干净"
            assert len([ln for ln in _git(repo, "worktree", "list", "--porcelain").splitlines()
                        if ln.startswith("worktree ")]) == 1
        finally:
            ci_gate._run_step_local, premerge._run_candidate_local,                 eval_mod._run_acceptance_local = orig_local
            set_runner_for_tests(None)
            server.shutdown()
            for key, value in saved_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    print("ok: CI 门禁 / 合入前重测 / 评测验收在 Runner 模式下经 Runner 完成（App 侧不执行）")


def check_gates_allowed_by_opt_in() -> None:
    with scratch_dir("orcsy-appside-gates-allow-") as root, runner_mode(allow=True):
        marker = root / "ci-ran"
        res = run_ci_gate(_ci(marker), work_root=root, allowed_commands=["python"])
        assert res.verdict == "pass" and marker.exists(), (res.verdict, res.error)
        acc = _run_acceptance([sys.executable, "-c", "print('ok')"], root, ["python*"])
        assert acc["passed"] is True, acc
    print("ok: 显式放行后 CI 门禁与评测验收恢复可用")


# ---- 外部 Harness：走预检拒绝，CLI 不会被启动 ----

FAKE_HARNESS = r'''
from pathlib import Path
Path("app.py").write_text("HARNESS_RAN\n", encoding="utf-8")
'''


def check_external_harness_refused() -> None:
    with scratch_dir("orcsy-appside-harness-") as tmp, runner_mode():
        proj_root = tmp / "app"
        proj_root.mkdir()
        (proj_root / "app.py").write_text("def greet(name):\n    return 'Hi ' + name\n",
                                           encoding="utf-8")
        (proj_root / "tasks").mkdir()
        (proj_root / "AGENT.md").write_text("## 项目指引\n", encoding="utf-8")
        git = Git(proj_root)
        git.init()
        git.run("add", ".")
        git.run("commit", "-m", "init")
        task_path = proj_root / "tasks" / "P1-harness.md"
        task_path.write_text("---\ntitle: 修复 greet\npriority: P1\nstatus: open\n---\n\n"
                             "## 验收标准\n- [ ] 名字为空时返回问候语\n", encoding="utf-8")
        script = tmp / "fake_harness.py"
        script.write_text(FAKE_HARNESS, encoding="utf-8")
        proj = ProjectConfig(name="app", path=proj_root, tasks_dir="tasks",
                             guide_file="AGENT.md", runner="external", harness="fake")
        ex = TaskExecutor(
            proj, LLMConfig(api_key="f", base_url="http://localhost:9", model="fake"),
            review_cfg=ReviewConfig(enabled=False), review_llm=None,
            worktree_isolation=True, per_task_worktree=True,
            runner="external",
            harness_spec=HarnessSpec(executable=sys.executable, args=[str(script)],
                                     reports_usage=True, model_identity="fake-model"),
            harness_id="fake")
        result = ex.run_task(parse_task_file(task_path), guide_content="## 项目指引\n")
        assert result.outcome == "blocked", (result.outcome, result.notes)
        assert result.summary == "外部 Harness 预检未通过", result.summary
        assert OPT_IN in result.notes and "builtin" in result.notes, result.notes
        body = (proj_root / "app.py").read_text(encoding="utf-8")
        assert "HARNESS_RAN" not in body, "Harness 进程不应被启动"
    print("ok: 外部 Harness 在 Runner 模式下被预检拒绝，CLI 未启动")


# ---- App 自身的 git 操作不执行仓库钩子 ----

def check_git_hooks_disabled() -> None:
    with scratch_dir("orcsy-appside-hooks-") as root:
        marker = root / "hook-ran"
        os.environ[HOOK_MARKER_ENV] = str(marker)
        hooks = root / ".githooks"
        hooks.mkdir()
        # 模拟 husky / pre-commit 框架：仓库级 core.hooksPath 指向项目自带脚本
        hook = hooks / "pre-commit"
        hook.write_text('#!/bin/sh\nprintf ran > "$ORCSY_TEST_HOOK_MARKER"\n',
                        encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        _git(root, "init", "-b", "main")
        _git(root, "config", "user.name", "Test")
        _git(root, "config", "user.email", "test@example.org")
        _git(root, "config", "core.hooksPath", ".githooks")
        repo = Git(root)
        try:
            (root / "a.txt").write_text("a", encoding="utf-8")
            repo.commit("local", author=("Test", "test@example.org"))
            assert marker.exists(), "本地模式下仓库钩子照常执行（前置条件）"
            marker.unlink()

            with runner_mode():
                (root / "b.txt").write_text("b", encoding="utf-8")
                repo.commit("runner", author=("Test", "test@example.org"))
                assert not marker.exists(), "Runner 模式下 App 侧 git 不得执行仓库钩子"
            with runner_mode(allow=True):
                (root / "c.txt").write_text("c", encoding="utf-8")
                repo.commit("allowed", author=("Test", "test@example.org"))
                assert marker.exists(), "显式放行后恢复旧行为"
        finally:
            os.environ.pop(HOOK_MARKER_ENV, None)
    print("ok: Runner 模式下 App 侧 git 操作不执行仓库钩子（显式放行后恢复）")


def check_health_exposes_policy() -> None:
    with runner_mode():
        assert runner_health(refresh=True)["app_side_exec"] == "denied"
        assert app_side_exec_refusal("X").startswith("已配置 Runner")
    with runner_mode(allow=True):
        assert runner_health(refresh=True)["app_side_exec"] == "allowed"
        assert app_side_exec_refusal("X") == ""
    assert runner_health(refresh=True)["app_side_exec"] == ""
    print("ok: /api/state 的 runner_health 暴露 App 侧执行策略")


def main() -> int:
    check_local_mode_untouched()
    check_dev_server_refused()
    check_dev_server_allowed_by_opt_in()
    check_gates_refused()
    check_gates_via_mock_runner()
    check_gates_allowed_by_opt_in()
    check_external_harness_refused()
    check_git_hooks_disabled()
    check_health_exposes_policy()
    print("\nApp 侧执行策略自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
