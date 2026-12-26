"""通用 Harness M0 契约自检：假 CLI、JSONL 协议、停止/超时、输出上限与脱敏。

运行：uv run python tests/test_harness.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)  # GBK 控制台打不出 ✅ 等字符
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import load_config, resolve_project_team_members, save_config
from orcsy.integrations.harness import HarnessError, HarnessSpec, preflight_harness, run_harness, validate_harness_spec

FAKE = r'''
import json, os, sys, time

mode = sys.argv[1] if len(sys.argv) > 1 else "ok"
prompt = sys.stdin.read() if "--stdin" not in mode else ""
if mode == "prompt_file":
    prompt = open(sys.argv[2], encoding="utf-8").read()

def emit(payload):
    print(json.dumps(payload, ensure_ascii=False), flush=True)

emit({"type": "progress", "message": "start", "prompt_len": len(prompt)})
if mode == "ok":
    emit({"type": "result", "status": "completed", "summary": "done",
          "usage": {"prompt_tokens": 10, "completion_tokens": 2}})
elif mode == "blocked":
    emit({"type": "result", "status": "blocked", "summary": "需要人工"})
elif mode == "none":
    pass
elif mode == "dup":
    emit({"type": "result", "status": "completed", "summary": "a"})
    emit({"type": "result", "status": "completed", "summary": "b"})
elif mode == "nonzero":
    emit({"type": "result", "status": "completed", "summary": "假成功"})
    sys.exit(3)
elif mode == "sleep":
    time.sleep(8)
elif mode == "secret_event":
    emit({"type": "progress", "message": "token=" + "sk" + "-" + "c" * 24})
    emit({"type": "result", "status": "completed", "summary": "done"})
elif mode == "secret":
    sys.stderr.write("token=" + "sk" + "-" + "a" * 24 + "\n")
    sys.stderr.flush()
    emit({"type": "result", "status": "completed", "summary": "done"})
elif mode == "huge":
    print("x" * 70000, flush=True)
    emit({"type": "result", "status": "completed", "summary": "done"})
elif mode == "prompt_file":
    emit({"type": "result", "status": "completed",
          "summary": "prompt:" + str(len(prompt))})
elif mode == "env":
    names = [k for k in ("ORCSY_M3_SECRET_KEY", "OPENAI_API_KEY",
                          "CLAUDE_CONFIG_DIR") if k in os.environ]
    emit({"type": "result", "status": "completed",
          "summary": "env:" + ",".join(names)})
elif mode == "tree":
    import subprocess
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    open("grandchild.pid", "w", encoding="utf-8").write(str(child.pid))
    emit({"type": "progress", "message": "spawned"})
    time.sleep(30)
'''


def _setup(tmp: Path) -> tuple[Path, Path]:
    work = tmp / "work"
    work.mkdir()
    script = tmp / "fake.py"
    script.write_text(FAKE, encoding="utf-8")
    return work, script


def _spec(script: Path, mode: str, **kwargs) -> HarnessSpec:
    args = [str(script), mode]
    if mode == "prompt_file":
        args.append("--stdin")  # 占位，真实提示词文件由 run_harness 追加
    return HarnessSpec(executable=sys.executable, args=args[:2], **kwargs)


def check_validation() -> None:
    spec = validate_harness_spec({
        "executable": sys.executable, "args": ["-c", "print(1)"],
        "input": "stdin", "output": "jsonl", "timeout_seconds": 30})
    assert spec.timeout_seconds == 30 and spec.output == "jsonl"
    for raw, needle in [
        ({"executable": "relative/cli"}, "绝对路径"),
        ({"executable": sys.executable, "args": "x"}, "字符串数组"),
        ({"executable": sys.executable, "input": "tty"}, "stdin"),
        ({"executable": sys.executable, "output": "xml"}, "jsonl"),
        ({"executable": sys.executable, "timeout_seconds": 0}, "1~86400"),
        ({"executable": sys.executable, "reports_usage": "yes"}, "reports_usage"),
    ]:
        try:
            validate_harness_spec(raw, context="h")
        except HarnessError as e:
            assert needle in str(e), (needle, str(e))
        else:
            raise AssertionError(f"应报错：{raw}")
    assert preflight_harness(isolated_worktree=True, review_required=False,
                             review_identity_known=False, budget_enabled=False,
                             usage_reporting=False) == []
    reasons = preflight_harness(isolated_worktree=False, review_required=True,
                                review_identity_known=False, budget_enabled=True,
                                usage_reporting=False)
    assert len(reasons) == 3 and any("worktree" in r for r in reasons)
    same_model = preflight_harness(
        isolated_worktree=True, review_required=True, review_identity_known=True,
        budget_enabled=False, usage_reporting=False,
        harness_model="Claude-X", review_model="claude-x")
    assert same_model and "独立审查" in same_model[0]
    print("① 配置校验 + fail-closed 预检：隔离/预算/审查身份 ✅")


def check_config_wiring() -> None:
    import copy

    import yaml

    def write_cfg(path: Path, raw: dict) -> None:
        path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
                        encoding="utf-8")

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        proj_dir = tmp / "proj"
        proj_dir.mkdir()
        cfg_path = tmp / "config.yaml"
        raw = {
            "config_version": 3,
            "llm": {"api_key": "k", "base_url": "http://localhost:9", "model": "m"},
            "harnesses": {"fake": {
                "executable": sys.executable,
                "args": ["-c", "print(1)"],
                "reports_usage": True,
            }},
            "projects": [{
                "name": "demo", "path": str(proj_dir),
                "runner": "external", "harness": "fake",
                "team": {"enabled": True, "members": [
                    {"id": "pm"},
                    {"id": "backend", "runner": "external", "harness": "fake"},
                ]},
            }],
        }
        write_cfg(cfg_path, raw)
        cfg = load_config(cfg_path, require_api_key=False)
        assert cfg.harnesses["fake"].reports_usage is True
        proj = cfg.projects[0]
        assert proj.runner == "external" and proj.harness == "fake"
        members = resolve_project_team_members(
            proj, cfg.agent_profiles, cfg.llm, cfg.tools)
        assert members["backend"]["runner"] == "external"
        assert members["backend"]["harness"] == "fake"
        # PM 只读：即使项目/成员继承 external，也强制回 builtin
        assert members["pm"]["runner"] == "builtin"
        assert members["pm"]["harness"] == ""

        save_config(cfg)
        again = load_config(cfg_path, require_api_key=False)
        assert again.harnesses["fake"].to_dict() == cfg.harnesses["fake"].to_dict()
        assert again.projects[0].runner == "external"
        assert again.projects[0].harness == "fake"
        assert again.projects[0].team.members[1].runner == "external"

        bad_project = copy.deepcopy(raw)
        bad_project["projects"][0].pop("harness")
        bad_harness = copy.deepcopy(raw)
        bad_harness["harnesses"]["fake"]["executable"] = "relative-cli"
        for bad in (bad_project, bad_harness):
            bad_path = tmp / "bad.yaml"
            write_cfg(bad_path, bad)
            try:
                load_config(bad_path, require_api_key=False)
            except ValueError:
                pass
            else:
                raise AssertionError(f"应拒绝：{bad}")
    print("② 配置接线：注册表 / 项目与成员 runner / 保存往返 / 非法引用拒绝 ✅")


def check_success_and_protocol() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        work, script = _setup(tmp)
        ok = run_harness(_spec(script, "ok"), work_root=work, prompt="任务正文")
        assert ok.status == "completed" and ok.summary == "done", ok.to_dict()
        assert ok.usage == {"prompt_tokens": 10, "completion_tokens": 2}
        assert ok.exit_code == 0 and ok.protocol_error == ""

        blocked = run_harness(_spec(script, "blocked"), work_root=work, prompt="x")
        assert blocked.status == "blocked" and blocked.summary == "需要人工"

        missing = run_harness(_spec(script, "none"), work_root=work, prompt="x")
        assert missing.status == "error" and "恰好一个" in missing.protocol_error

        dup = run_harness(_spec(script, "dup"), work_root=work, prompt="x")
        assert dup.status == "error" and "实际 2 个" in dup.protocol_error

        nonzero = run_harness(_spec(script, "nonzero"), work_root=work, prompt="x")
        assert nonzero.status == "error" and "退出码" in nonzero.summary
        assert nonzero.exit_code == 3

        huge = run_harness(_spec(script, "huge"), work_root=work, prompt="x")
        assert huge.status == "error" and "丢弃" in huge.protocol_error

        text = run_harness(_spec(script, "ok", output="text"),
                           work_root=work, prompt="x")
        assert text.status == "error" and "仅用于诊断" in text.summary
    print("③ 假 CLI：成功/受阻/缺终结/重复终结/非零退出/超长行/text ✅")


def check_stop_and_timeout() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        work, script = _setup(tmp)
        started = time.monotonic()
        timed = run_harness(_spec(script, "sleep", timeout_seconds=1),
                            work_root=work, prompt="x")
        elapsed = time.monotonic() - started
        assert timed.status == "timeout" and elapsed < 6, (timed.status, elapsed)

        stop = threading.Event()
        stop.set()
        cancelled = run_harness(_spec(script, "sleep"), work_root=work,
                                prompt="x", stop_event=stop)
        assert cancelled.status == "cancelled"
    print("④ 超时/强制停止：进程树终止并收敛状态 ✅")


def check_secret_redaction_and_prompt_file() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        work, script = _setup(tmp)
        leaked = "sk" + "-" + "b" * 24
        res = run_harness(_spec(script, "secret"), work_root=work, prompt="x")
        assert res.status == "completed"
        assert leaked not in res.diagnostics, "诊断信息不得包含完整密钥"
        assert "REDACTED" in res.diagnostics or "sk-b" not in res.diagnostics

        leaked_event = "sk" + "-" + "c" * 24
        ev = run_harness(_spec(script, "secret_event"), work_root=work, prompt="x")
        assert ev.status == "completed"
        assert leaked_event not in json.dumps(ev.events, ensure_ascii=False)

        pf = run_harness(_spec(script, "prompt_file", input="prompt_file"),
                         work_root=work, prompt="长度测试")
        assert pf.status == "completed" and pf.summary == "prompt:4", pf.to_dict()
    print("⑤ 凭据脱敏 + prompt_file 输入 ✅")


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", check=False).stdout
        return str(pid) in out
    # Linux 容器/PID 1 未及时 reap 时，已被 SIGKILL 的孙进程可能短暂停在 Z 僵尸态；
    # os.kill(pid, 0) 对僵尸仍返回成功，这里按 /proc 状态视为已退出。
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
        state = stat.rsplit(")", 1)[1].strip()
        if state.startswith("Z"):
            return False
    except (OSError, IndexError):
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def check_env_strip_and_process_tree() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        work, script = _setup(tmp)
        names = ("ORCSY_M3_SECRET_KEY", "OPENAI_API_KEY", "CLAUDE_CONFIG_DIR")
        saved = {name: os.environ.get(name) for name in names}
        os.environ["ORCSY_M3_SECRET_KEY"] = "should-not-leak"
        os.environ["OPENAI_API_KEY"] = "sk-should-not-leak"
        os.environ["CLAUDE_CONFIG_DIR"] = str(tmp / "cfg")
        try:
            plain = run_harness(_spec(script, "env"), work_root=work, prompt="x")
            assert plain.summary == "env:", plain.summary
            allowed = run_harness(_spec(script, "env"), work_root=work, prompt="x",
                                  extra_env_allow=["CLAUDE_CONFIG_DIR"])
            assert allowed.summary == "env:CLAUDE_CONFIG_DIR", allowed.summary
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

        stop = threading.Event()
        box: dict = {}

        def _run() -> None:
            box["result"] = run_harness(_spec(script, "tree"), work_root=work,
                                        prompt="x", stop_event=stop)

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        pid_file = work / "grandchild.pid"
        deadline = time.monotonic() + 10
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pid_file.exists(), "假 CLI 未启动孙进程"
        grandchild = int(pid_file.read_text(encoding="utf-8"))
        stop.set()
        thread.join(timeout=20)
        assert box.get("result") and box["result"].status == "cancelled"
        deadline = time.monotonic() + 10
        while _pid_alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not _pid_alive(grandchild), f"停止后孙进程仍存活：{grandchild}"
    print("⑥ 敏感环境变量不继承 + 停止终止整个进程树 ✅")


def main() -> int:
    check_validation()
    check_config_wiring()
    check_success_and_protocol()
    check_stop_and_timeout()
    check_secret_redaction_and_prompt_file()
    check_env_strip_and_process_tree()
    print("\n通用 Harness M0 契约自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
