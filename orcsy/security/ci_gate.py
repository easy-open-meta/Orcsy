"""合入前 CI 门禁：在任务 worktree 的已提交成果上按序执行项目配置的命令。

设计见 docs/design-ci-gate.md。与 premerge 的分工：
- 本模块验证**任务分支自身**是否可 lint / 类型检查 / 构建 / 测试通过；
- premerge 在「与最新基线合并后的候选」上重测，负责组合回归。
两者都开时以 premerge 为最终门禁，本模块提供更早、更便宜的一轮拦截。

约束（与 tools_cmd.run_command 同一安全基线）：
- argv 直接执行、不经 shell；命令须在项目白名单内（加载期 + 运行期双校验）；
- 单步超时、输出上限、进程树终止、停止信号；
- 步骤执行后若受版本控制的文件被修改，该步骤按失败处理——保证
  「验证的代码 == 将要合入的 commit」。
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event

from orcsy.config import ProjectCIConfig
from orcsy.git.ops import Git
from orcsy.tools.cmd import (
    _augmented_env,
    _decode_proc_output,
    _kill_process_tree,
    _resolve_new_install,
    _windows_startupinfo,
    check_command_allowed,
    register_child_proc,
    unregister_child_proc,
)

MAX_OUTPUT_BYTES = 16 * 1024 * 1024   # 单步输出上限（超出立即判失败）
TAIL_CHARS = 16_000                  # 返回/落档保留的尾部字符数


@dataclass
class CIStepResult:
    """单个 CI 步骤的执行结果。verdict: pass / fail / warn / error。"""

    name: str
    command: list[str]
    verdict: str
    exit_code: int | None = None
    duration_ms: int = 0
    output: str = ""
    error: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "command": list(self.command),
            "verdict": self.verdict,
            "exit_code": self.exit_code,
            "duration_ms": self.duration_ms,
            "output": self.output,
            "error": self.error,
        }


@dataclass
class CIResult:
    """一次 CI 门禁的汇总。verdict: pass / warn / fail / error / skipped。"""

    verdict: str
    steps: list[CIStepResult] = field(default_factory=list)
    summary: str = ""
    error: str = ""

    @property
    def passed(self) -> bool:
        return self.verdict in ("pass", "warn")

    def failed_steps(self) -> list[CIStepResult]:
        return [s for s in self.steps if s.verdict == "fail"]

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "summary": self.summary,
            "error": self.error,
            "steps": [s.to_dict() for s in self.steps],
        }


def _tracked_changes(repo: Git | None) -> list[str]:
    """受版本控制的文件改动行（untracked ?? 不计）。"""
    if repo is None:
        return []
    try:
        lines = repo.status_porcelain()
    except Exception:  # noqa: BLE001 — 完整性检查失败按“无法证明”处理
        return ["<git status 失败>"]
    return [ln for ln in lines if not ln.startswith("??")]


def _runner_mode() -> bool:
    """配置了 Runner 且未显式放行 App 侧执行时，CI 步骤走 Runner。"""
    from orcsy.runtime.runner import app_side_exec_allowed, get_runner
    return get_runner() is not None and not app_side_exec_allowed()


def _run_step(step, *, cwd: Path, allowed: list[str] | None,
              stop_event: Event | None, extra_env: dict[str, str] | None,
              repo: Git | None) -> CIStepResult:
    name = step.name
    command = list(step.command)
    ok, reason = check_command_allowed(command, allowed)
    if not ok:
        return CIStepResult(name=name, command=command, verdict="error",
                            error=f"命令不在白名单：{reason}", duration_ms=0)
    if stop_event is not None and stop_event.is_set():
        return CIStepResult(name=name, command=command, verdict="error",
                            error="任务已停止，CI 门禁取消", duration_ms=0)
    if _runner_mode():
        return _run_step_via_runner(
            step, command, cwd=cwd, allowed=allowed, stop_event=stop_event,
            extra_env=extra_env, repo=repo)
    return _run_step_local(
        step, command, cwd=cwd, stop_event=stop_event,
        extra_env=extra_env, repo=repo)


def _run_step_via_runner(step, command: list[str], *, cwd: Path,
                         allowed: list[str] | None, stop_event: Event | None,
                         extra_env: dict[str, str] | None,
                         repo: Git | None) -> CIStepResult:
    """Runner 执行分支：命令在 Runner 内运行，不可用时 fail closed。"""
    from orcsy.runtime.runner import RunnerError, RunnerUnavailable, run_via_runner

    name = step.name
    started = time.monotonic()

    def _elapsed() -> int:
        return int((time.monotonic() - started) * 1000)

    try:
        result = run_via_runner(
            command, cwd=cwd, timeout=step.timeout_seconds,
            env=dict(extra_env or {}), allowed_commands=allowed,
            stop_event=stop_event)
    except RunnerUnavailable as exc:
        return CIStepResult(
            name=name, command=command, verdict="error", duration_ms=_elapsed(),
            error=f"Runner 不可用：{exc}。已配置 Runner，CI 门禁步骤不会退回 App 进程执行。")
    except RunnerError as exc:
        return CIStepResult(
            name=name, command=command, verdict="error", duration_ms=_elapsed(),
            error=f"Runner 执行失败：{exc}")

    output = result.stdout + (("\n[stderr]\n" + result.stderr) if result.stderr else "")
    text = output[-TAIL_CHARS:]
    if result.cancelled or (stop_event is not None and stop_event.is_set()):
        return CIStepResult(
            name=name, command=command, verdict="error", exit_code=result.code,
            duration_ms=_elapsed(), output=text, error="任务已停止，CI 门禁取消")
    if result.error:
        return CIStepResult(
            name=name, command=command, verdict="error", exit_code=result.code,
            duration_ms=_elapsed(), output=text, error=f"Runner 执行失败：{result.error}")
    if result.timed_out:
        return CIStepResult(
            name=name, command=command, verdict="fail" if step.required else "warn",
            exit_code=result.code, duration_ms=_elapsed(), output=text,
            error=f"步骤超时（{step.timeout_seconds} 秒）")
    if result.code != 0:
        return CIStepResult(
            name=name, command=command,
            verdict="fail" if step.required else "warn",
            exit_code=result.code, duration_ms=_elapsed(), output=text,
            error=f"退出码 {result.code}")
    dirty = _tracked_changes(repo)
    if dirty:
        preview = "；".join(dirty[:5])
        return CIStepResult(
            name=name, command=command,
            verdict="fail" if step.required else "warn",
            exit_code=0, duration_ms=_elapsed(), output=text,
            error=f"步骤修改了受版本控制的文件，验证对象与提交不一致：{preview}")
    return CIStepResult(name=name, command=command, verdict="pass",
                        exit_code=0, duration_ms=_elapsed(), output=text)


def _run_step_local(step, command: list[str], *, cwd: Path,
                    stop_event: Event | None,
                    extra_env: dict[str, str] | None,
                    repo: Git | None) -> CIStepResult:
    name = step.name
    started = time.monotonic()

    def _elapsed() -> int:
        return int((time.monotonic() - started) * 1000)

    env = _augmented_env()
    env.update(extra_env or {})
    command = _resolve_new_install(command)
    with tempfile.TemporaryFile() as log_file:
        try:
            proc = subprocess.Popen(
                command, cwd=cwd, env=env, shell=False,
                stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT,
                startupinfo=_windows_startupinfo(),
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            return CIStepResult(name=name, command=command, verdict="error",
                                error=f"命令无法启动：{exc}", duration_ms=_elapsed())

        register_child_proc(proc)
        failure = ""
        try:
            while proc.poll() is None:
                if stop_event is not None and stop_event.is_set():
                    failure = "任务已停止，CI 门禁取消"
                    break
                if time.monotonic() - started >= step.timeout_seconds:
                    failure = f"步骤超时（{step.timeout_seconds} 秒）"
                    break
                try:
                    if os.fstat(log_file.fileno()).st_size > MAX_OUTPUT_BYTES:
                        failure = "输出超过 16 MiB，已停止"
                        break
                except OSError:
                    pass
                try:
                    proc.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            try:
                if proc.poll() is None:
                    _kill_process_tree(proc)
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
            finally:
                unregister_child_proc(proc)

        log_file.seek(0, os.SEEK_END)
        size = log_file.tell()
        log_file.seek(max(0, size - TAIL_CHARS * 4))
        text = _decode_proc_output(log_file.read())[-TAIL_CHARS:]

    if failure:
        verdict = "error" if "已停止" in failure else "fail"
        return CIStepResult(name=name, command=command, verdict=verdict,
                            exit_code=proc.returncode, duration_ms=_elapsed(),
                            output=text, error=failure)

    if proc.returncode != 0:
        return CIStepResult(name=name, command=command,
                            verdict="fail" if step.required else "warn",
                            exit_code=proc.returncode, duration_ms=_elapsed(),
                            output=text,
                            error=f"退出码 {proc.returncode}")

    dirty = _tracked_changes(repo)
    if dirty:
        preview = "；".join(dirty[:5])
        return CIStepResult(
            name=name, command=command,
            verdict="fail" if step.required else "warn",
            exit_code=0, duration_ms=_elapsed(), output=text,
            error=f"步骤修改了受版本控制的文件，验证对象与提交不一致：{preview}")

    return CIStepResult(name=name, command=command, verdict="pass",
                        exit_code=0, duration_ms=_elapsed(), output=text)


def run_ci_gate(ci: ProjectCIConfig | None, *, work_root: Path,
                allowed_commands: list[str] | None,
                stop_event: Event | None = None,
                extra_env: dict[str, str] | None = None,
                repo: Git | None = None,
                on_step=None) -> CIResult:
    """按序执行 CI 步骤；不抛异常，所有失败都体现在结果里。

    repo 非 None 时启用「受版本控制文件未被修改」的完整性检查。
    on_step(CIStepResult) 为可选的逐步回调（台账事件用），异常被忽略。
    """
    if ci is None or not ci.enabled:
        return CIResult(verdict="skipped", summary="未启用 CI 门禁")
    if not ci.steps:
        return CIResult(verdict="skipped", summary="CI 门禁未配置步骤")

    results: list[CIStepResult] = []
    for step in ci.steps:
        result = _run_step(step, cwd=work_root, allowed=allowed_commands,
                           stop_event=stop_event, extra_env=extra_env, repo=repo)
        results.append(result)
        if on_step is not None:
            try:
                on_step(result)
            except Exception:  # noqa: BLE001 — 台账旁路
                pass
        if result.verdict == "error":
            # 停止/启动失败/白名单拒绝：不能证明通过，立即终止并走待审重试
            return CIResult(verdict="error", steps=results,
                            summary=f"CI 门禁中止：{step.name}",
                            error=result.error)
        if result.verdict == "fail":
            # 必需步骤失败：后续步骤不再执行（快速失败，省时省资源）
            failed = [r.name for r in results if r.verdict == "fail"]
            return CIResult(verdict="fail", steps=results,
                            summary=f"CI 门禁失败：{', '.join(failed)}",
                            error=result.error)

    warned = [r.name for r in results if r.verdict == "warn"]
    if warned:
        return CIResult(verdict="warn", steps=results,
                        summary=f"CI 门禁通过（可选步骤失败：{', '.join(warned)}）")
    return CIResult(verdict="pass", steps=results,
                    summary=f"CI 门禁通过（{len(results)} 个步骤）")
