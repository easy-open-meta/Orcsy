"""Optional deterministic verification on an isolated latest-main merge candidate."""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from threading import Event

from orcsy.git.ops import Git, GitError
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


class PremergeError(RuntimeError):
    """A test or isolation failure; never treat this as a merge conflict."""


class PremergeConflict(PremergeError):
    """Candidate merge conflict eligible for existing conflict healing."""


def stage_matches_main_workspace(repo: Git, main_branch: str,
                                 stage_branch: str) -> bool:
    """当前未提交主工作区内容恰等于 stage 相对主分支的已验收增量。"""
    if repo.current_branch() != main_branch:
        return False
    main_sha = repo.rev_parse(main_branch)
    if repo.run("merge-base", main_branch, stage_branch) != main_sha:
        return False
    if repo.run("ls-files", "--others", "--exclude-standard"):
        return False
    return (repo.run("diff", "--binary", "HEAD") ==
            repo.run("diff", "--binary", main_branch, stage_branch))


def _candidate_dir(repo: Git, use_runner: bool) -> contextlib.AbstractContextManager[Path]:
    """候选 worktree 路径：Runner 模式下必须落在 Runner 根目录（项目仓库）内。

    Runner 只挂载 /projects（项目仓库所在目录），系统临时目录不在其可见范围。
    候选放到项目内的 .worktree-arranger/（已加入 .git/info/exclude，不污染工作区）。
    """
    @contextlib.contextmanager
    def _cm():
        if not use_runner:
            with tempfile.TemporaryDirectory(prefix="orcsy-premerge-") as td:
                yield Path(td) / "candidate"
            return
        wt_parent = repo.repo / ".worktree-arranger"
        wt_parent.mkdir(parents=True, exist_ok=True)
        repo.ensure_local_exclude([f"{wt_parent.name}/"])
        holder = Path(tempfile.mkdtemp(prefix="_premerge-", dir=str(wt_parent)))
        try:
            yield holder / "candidate"
        finally:
            shutil.rmtree(holder, ignore_errors=True)
    return _cm()


def _run_candidate_local(command: list[str], candidate: Path,
                         stop_event: Event | None,
                         extra_env: dict[str, str] | None,
                         timeout_seconds: int = 600) -> tuple[int, str]:
    """在 App 进程内运行候选验收命令（未配置 Runner 时的原有路径）。"""
    env = _augmented_env()
    env.update(extra_env or {})
    command = _resolve_new_install(command)
    with tempfile.TemporaryFile() as log_file:
        try:
            proc = subprocess.Popen(
                command, cwd=candidate, env=env, shell=False,
                stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT,
                startupinfo=_windows_startupinfo(),
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise PremergeError(f"重测命令无法启动：{exc}") from exc
        register_child_proc(proc)
        started = time.monotonic()
        try:
            while proc.poll() is None:
                if stop_event is not None and stop_event.is_set():
                    raise PremergeError("任务已停止，合入前重测取消")
                if time.monotonic() - started >= timeout_seconds:
                    raise PremergeError("合入前重测超时（600 秒）")
                if os.fstat(log_file.fileno()).st_size > 16 * 1024 * 1024:
                    raise PremergeError("合入前重测输出超过 16 MiB，已停止")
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
        if size > 16 * 1024 * 1024:
            raise PremergeError("合入前重测输出超过 16 MiB")
        log_file.seek(max(0, size - 32_000))
        text = _decode_proc_output(log_file.read())[-16_000:]
    return int(proc.returncode if proc.returncode is not None else -1), text


def _run_candidate_via_runner(command: list[str], candidate: Path,
                              allowed: list[str] | None,
                              stop_event: Event | None,
                              extra_env: dict[str, str] | None,
                              timeout_seconds: int = 600) -> tuple[int, str]:
    """经 Runner 在候选 worktree 执行验收命令；不可用时 fail closed。"""
    from orcsy.runtime.runner import RunnerError, RunnerUnavailable, run_via_runner

    if stop_event is not None and stop_event.is_set():
        raise PremergeError("任务已停止，合入前重测取消")
    try:
        result = run_via_runner(
            command, cwd=candidate, timeout=timeout_seconds,
            env=dict(extra_env or {}), allowed_commands=allowed,
            stop_event=stop_event)
    except RunnerUnavailable as exc:
        raise PremergeError(
            f"Runner 不可用：{exc}。已配置 Runner，合入前重测不会退回 App 进程执行。"
        ) from exc
    except RunnerError as exc:
        raise PremergeError(f"合入前重测 Runner 执行失败：{exc}") from exc
    text = result.stdout + (("\n[stderr]\n" + result.stderr) if result.stderr else "")
    text = text[-16_000:]
    if result.cancelled or (stop_event is not None and stop_event.is_set()):
        raise PremergeError("任务已停止，合入前重测取消")
    if result.error:
        raise PremergeError(f"合入前重测执行失败：{result.error}")
    if result.timed_out:
        raise PremergeError("合入前重测超时（600 秒）")
    return result.code, text


def verify_candidate(repo: Git, base_branch: str, source_ref: str,
                     command: list[str], allowed: list[str] | None,
                     stop_event: Event | None = None,
                     extra_env: dict[str, str] | None = None,
                     allow_stage_workspace: bool = False) -> tuple[str, str]:
    """Verify WIP against a clean current main; return (main SHA, truncated output)."""
    ok, reason = check_command_allowed(command, allowed)
    if not ok:
        raise PremergeError(reason)
    from orcsy.runtime.runner import app_side_exec_allowed, get_runner
    # 配置了 Runner 且未显式放行时，候选命令在 Runner 内执行（fail closed）；
    # 显式放行/本地模式保持原有 App 内 subprocess 行为。
    use_runner = get_runner() is not None and not app_side_exec_allowed()
    if stop_event is not None and stop_event.is_set():
        raise PremergeError("任务已停止，合入前重测取消")
    if not repo.has_commits():
        raise PremergeError("空仓库尚无可重测的主分支基线")
    main_branch = repo.current_branch()
    if not allow_stage_workspace and main_branch != base_branch:
        raise PremergeError("主工作区不在项目允许的主分支，无法安全重测")
    main_before = repo.rev_parse(main_branch)
    if allow_stage_workspace:
        if not stage_matches_main_workspace(repo, main_branch, base_branch):
            raise PremergeError("主工作区改动与 stage 不一致，无法证明候选包含全部已落地改动")
        workspace_before = repo.run("diff", "--binary", "HEAD")
    elif repo.is_dirty():
        raise PremergeError("主工作区存在未提交改动，无法证明合入前重测覆盖全部变更")
    else:
        workspace_before = ""
    main_sha = repo.rev_parse(base_branch)
    source_sha = repo.rev_parse(source_ref)
    if not main_sha or not source_sha:
        raise PremergeError("主分支或任务提交不存在")

    with _candidate_dir(repo, use_runner) as candidate:
        repo.run("worktree", "add", "--detach", str(candidate), main_sha)
        try:
            wt = Git(candidate)
            try:
                wt.run("merge", "--no-commit", "--no-ff", source_sha)
            except GitError as exc:
                raise PremergeConflict(f"候选代码与最新主分支冲突：{exc}") from exc
            candidate_tree = wt.run("write-tree")
            if use_runner:
                returncode, text = _run_candidate_via_runner(
                    command, candidate, allowed, stop_event, extra_env)
            else:
                returncode, text = _run_candidate_local(
                    command, candidate, stop_event, extra_env)
            if stop_event is not None and stop_event.is_set():
                raise PremergeError("任务已停止，合入前重测取消")
            if returncode != 0:
                raise PremergeError(f"合入前重测失败（退出码 {returncode}）：{text[-2000:]}")
            if (wt.rev_parse("HEAD") != main_sha or wt.run("write-tree") != candidate_tree
                    or wt.run("diff")):
                raise PremergeError("重测命令修改了候选代码或 Git 索引，拒绝合入未经验证的变更")
            if repo.rev_parse(base_branch) != main_sha or repo.rev_parse(main_branch) != main_before:
                raise PremergeError("重测期间主分支发生变化，候选结果已过期")
            if allow_stage_workspace and (
                not stage_matches_main_workspace(repo, main_branch, base_branch)
                or repo.run("diff", "--binary", "HEAD") != workspace_before
            ):
                raise PremergeError("重测期间主工作区发生变化，候选结果已过期")
            if not allow_stage_workspace and repo.is_dirty():
                raise PremergeError("重测期间主工作区出现未提交改动，候选结果已过期")
            return main_sha, text
        finally:
            Git(candidate).run("merge", "--abort", check=False)
            repo.run("worktree", "remove", "--force", str(candidate), check=False)
