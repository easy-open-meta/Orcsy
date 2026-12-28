"""配置场景预设（Profiles，T-04）自检。

覆盖：
- 3 档预设展开：开关矩阵、预算默认值、quality_gate 项目模板默认开启；
- 不覆盖已有 llm 凭据引用与 projects 列表（深拷贝、不改入参）；
- 非法预设名拒绝（CLI / 展开函数 / Web API）；
- CLI `orcsy init --dir <dir> --profile <name>` 生成标准 config.yaml，通过
  `orcsy validate` 与字节往返（load→save 字节稳定）；
- Web `GET /api/settings/profiles` 与 `POST /api/settings/apply-profile`：
  应用预设、保留已填 API Key/项目列表、写审计日志 audit.jsonl。

运行：uv run python tests/test_config_profiles.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import asdict
from pathlib import Path

os.environ.setdefault("ORCSY_SECRET_BACKEND", "file")
os.environ.setdefault("ORCSY_SKIP_UPDATE_CHECK", "1")

import _bootstrap  # noqa: F401
import yaml
from _net_helpers import server_port

from orcsy.cli.defaults import CONFIG_EXAMPLE
from orcsy.config import (
    AppConfig,
    LLMConfig,
    ProjectConfig,
    ProjectQualityConfig,
    UpdateConfig,
    WebConfig,
    apply_profile,
    describe_profile,
    load_config,
    profiles_payload,
    save_config,
)
from orcsy.runtime.scheduler import Scheduler
from orcsy.web import AppState, make_server

ROOT = Path(__file__).resolve().parents[1]


def _base_cfg() -> AppConfig:
    return AppConfig(
        llm=LLMConfig(api_key="sk-original", base_url="http://localhost:9", model="base-model"),
        projects=[
            ProjectConfig(name="alpha", path=Path("/tmp/alpha"), llm={"model": "proj-model"}),
            ProjectConfig(name="beta", path=Path("/tmp/beta"),
                          quality_gate=ProjectQualityConfig(enabled=False)),
        ],
    )


def check_expand_all_profiles() -> None:
    cfg = _base_cfg()
    before = asdict(cfg)

    fast = apply_profile(cfg, "personal_fast")
    trusted = apply_profile(cfg, "intranet_trusted")
    strict = apply_profile(cfg, "strict_team")

    # personal_fast
    assert fast.runlog.enabled and fast.masking.enabled
    assert fast.resilience.enabled and fast.code_graph.enabled
    assert not fast.task_approval.enabled
    assert not fast.transactional_sandbox.enabled
    assert not fast.alerts.enabled
    assert not fast.budget.enabled
    assert not fast.operation_policy.enabled and not fast.exec_sandbox.enabled
    assert not fast.review.security_enabled and not fast.replan.enabled
    assert not fast.risk_approval.enabled
    assert fast.projects[0].quality_gate is None

    # intranet_trusted（推荐）：在 personal_fast 基础上叠加
    assert trusted.runlog.enabled and trusted.masking.enabled
    assert trusted.resilience.enabled and trusted.code_graph.enabled
    assert trusted.budget.enabled
    assert trusted.budget.max_tokens_per_task == 1_000_000
    assert trusted.budget.max_tokens_per_project_per_day == 10_000_000
    assert trusted.operation_policy.enabled and trusted.exec_sandbox.enabled
    assert trusted.review.security_enabled
    assert trusted.projects[0].quality_gate is not None
    assert trusted.projects[0].quality_gate.enabled is True
    assert trusted.projects[1].quality_gate is not None
    assert trusted.projects[1].quality_gate.enabled is False, "显式配置的项目 quality_gate 不得覆盖"
    assert not trusted.task_approval.enabled
    assert not trusted.transactional_sandbox.enabled
    assert not trusted.alerts.enabled

    # strict_team：在 intranet_trusted 基础上叠加
    assert strict.task_approval.enabled
    assert strict.transactional_sandbox.enabled
    assert strict.replan.enabled
    assert strict.risk_approval.enabled
    assert strict.alerts.enabled
    assert strict.budget.enabled and strict.operation_policy.enabled
    assert strict.exec_sandbox.enabled and strict.review.security_enabled
    assert strict.projects[0].quality_gate is not None
    assert strict.projects[0].quality_gate.enabled is True

    # 所有档位都保留 llm 凭据与 projects 列表，且不修改入参
    for out in (fast, trusted, strict):
        assert out.llm.api_key == "sk-original"
        assert out.llm.model == "base-model"
        assert [p.name for p in out.projects] == ["alpha", "beta"]
        assert [p.path for p in out.projects] == [Path("/tmp/alpha"), Path("/tmp/beta")]
        assert out.projects[0].llm == {"model": "proj-model"}
    assert asdict(cfg) == before, "apply_profile 不得修改入参"

    # api_key_ref 凭据引用原样保留
    ref_cfg = AppConfig(llm=LLMConfig(api_key="", api_key_ref="secret://orcsy/llm/default",
                                      base_url="http://localhost:9", model="m"))
    ref_out = apply_profile(ref_cfg, "intranet_trusted")
    assert ref_out.llm.api_key_ref == "secret://orcsy/llm/default"
    assert ref_out.llm.api_key == ""

    # 非法预设名拒绝
    for bad in ("", "nope", "fast", None):
        try:
            apply_profile(cfg, bad)  # type: ignore[arg-type]
        except ValueError:
            pass
        else:
            raise AssertionError(f"非法预设名应拒绝：{bad!r}")
    print("ok: 3 档预设展开 / 预算默认值 / quality_gate 模板 / 凭据与项目保留 / 非法名拒绝")


def check_profile_metadata() -> None:
    payload = profiles_payload()
    assert payload["recommended"] == "intranet_trusted"
    names = [p["name"] for p in payload["profiles"]]
    assert names == ["personal_fast", "intranet_trusted", "strict_team"], names
    meta = describe_profile("intranet_trusted")
    assert meta["recommended"] is True
    assert meta["toggles"]["budget.enabled"] is True
    assert "budget.enabled" in meta["enabled"]
    assert "task_approval.enabled" in meta["disabled"]
    assert meta["budget_defaults"]["max_tokens_per_task"] == 1_000_000
    assert meta["project_defaults"] == {"quality_gate": {"enabled": True}}
    print("ok: 预设元信息（开关差异 / 推荐档 / 预算与项目默认值）")


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("ORCSY_SECRET_BACKEND", "file")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    return subprocess.run(
        [sys.executable, "-m", "orcsy", *args],
        cwd=str(ROOT), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False)


def check_cli_init_profile() -> None:
    with tempfile.TemporaryDirectory(prefix="profiles-cli-") as td:
        root = Path(td)
        # 省略 --profile：保持旧行为，config.yaml 与 CONFIG_EXAMPLE 逐字一致
        legacy_dir = root / "legacy"
        res = _run_cli("init", "--dir", str(legacy_dir))
        assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
        assert (legacy_dir / "config.yaml").read_text(encoding="utf-8") == CONFIG_EXAMPLE

        # 非法预设名：argparse 拒绝（非 0）
        bad = _run_cli("init", "--dir", str(root / "bad"), "--profile", "no_such")
        assert bad.returncode != 0, bad.stdout

        expected = {
            "personal_fast": {"budget.enabled": False, "alerts.enabled": False,
                              "task_approval.enabled": False},
            "intranet_trusted": {"budget.enabled": True, "operation_policy.enabled": True,
                                 "exec_sandbox.enabled": True, "review.security_enabled": True,
                                 "task_approval.enabled": False, "alerts.enabled": False},
            "strict_team": {"task_approval.enabled": True,
                            "transactional_sandbox.enabled": True,
                            "replan.enabled": True, "risk_approval.enabled": True,
                            "alerts.enabled": True},
        }
        for profile, want in expected.items():
            target = root / profile
            res = _run_cli("init", "--dir", str(target), "--profile", profile)
            assert res.returncode == 0, (profile, res.returncode, res.stdout, res.stderr)
            path = target / "config.yaml"
            assert path.is_file()
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            assert raw["config_version"] == 3, raw.get("config_version")
            assert "profile" not in raw, "落盘不得写私有预设段"
            assert raw["llm"]["api_key"] == "sk-xxxx"
            cfg = load_config(path, require_api_key=False)
            assert cfg.runlog.enabled and cfg.masking.enabled and cfg.resilience.enabled
            assert cfg.code_graph.enabled
            for key, value in want.items():
                section, attr = key.split(".")
                got = getattr(getattr(cfg, section), attr)
                assert got is value, (profile, key, got, value)

            # orcsy validate 通过
            val = _run_cli("validate", "--config", str(path))
            assert val.returncode == 0, (profile, val.stdout, val.stderr)
            assert "配置有效" in val.stdout

            # 字节往返：load→save 两次存盘字节一致，且二次加载深等
            first = path.read_bytes()
            again = load_config(path, require_api_key=False)
            save_config(again)
            assert path.read_bytes() == first, f"{profile}: load→save 字节不稳定"
            round_cfg = load_config(path, require_api_key=False)
            a, b = asdict(again), asdict(round_cfg)
            del a["source_path"], b["source_path"]
            assert a == b, f"{profile}: 往返丢字段"
    print("ok: CLI init --profile（3 档生成 / validate 通过 / 字节往返 / 非法名拒绝 / 旧行为兼容）")


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http(port: int, path: str, body: dict | None = None) -> tuple[int, dict]:
    last_err: Exception | None = None
    for attempt in range(10):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Connection": "close", "Content-Type": "application/json"},
            method="POST" if body is not None else "GET")
        try:
            with _OPENER.open(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())
        except (ConnectionResetError, TimeoutError, OSError) as e:
            last_err = e
            time.sleep(0.25 * (attempt + 1))
    raise last_err  # type: ignore[misc]


def check_web_profiles_api() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="profiles-web-"))
    server = None
    try:
        proj_dir = tmp / "demo"
        (proj_dir / "tasks").mkdir(parents=True)
        (proj_dir / "AGENT.md").write_text("# guide\n", encoding="utf-8")
        cfg_path = tmp / "config.yaml"
        cfg = AppConfig(
            llm=LLMConfig(api_key="sk-keep-me", base_url="http://localhost:9", model="m"),
            projects=[ProjectConfig(name="demo", path=proj_dir)],
            update=UpdateConfig(auto_check=False),
            web=WebConfig(host="127.0.0.1", port=0, open_browser=False),
            source_path=cfg_path,
        )
        cfg_path.write_text("llm: {}\n", encoding="utf-8")
        save_config(cfg)
        state = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "app.log"))
        server = make_server(state, "127.0.0.1", 0)
        port = server_port(server)
        state.config.web.port = port
        threading.Thread(target=server.serve_forever, daemon=True).start()

        # GET /api/settings/profiles
        code, body = _http(port, "/api/settings/profiles")
        assert code == 200 and body["ok"] is True, (code, body)
        assert body["recommended"] == "intranet_trusted"
        assert [p["name"] for p in body["profiles"]] == [
            "personal_fast", "intranet_trusted", "strict_team"]
        assert any(p["recommended"] for p in body["profiles"])

        # POST /api/settings/apply-profile：strict_team
        code, body = _http(port, "/api/settings/apply-profile", {"profile": "strict_team"})
        assert code == 200 and body["ok"] is True, (code, body)
        assert body["profile"] == "strict_team"
        assert state.config.task_approval.enabled
        assert state.config.transactional_sandbox.enabled
        assert state.config.replan.enabled and state.config.risk_approval.enabled
        assert state.config.alerts.enabled and state.config.budget.enabled
        assert state.config.llm.api_key == "sk-keep-me", "已有 API Key 不得被预设覆盖"
        assert state.config.llm.model == "m"
        assert [p.name for p in state.config.projects] == ["demo"]
        assert state.config.projects[0].path == proj_dir
        assert state.config.projects[0].quality_gate is not None
        assert state.config.projects[0].quality_gate.enabled is True

        disk = load_config(cfg_path, require_api_key=False)
        assert disk.task_approval.enabled and disk.alerts.enabled
        assert disk.budget.max_tokens_per_task == 1_000_000
        assert disk.llm.api_key == "sk-keep-me", "磁盘配置也应保留已有 API Key"
        assert [p.name for p in disk.projects] == ["demo"]

        # 非法预设名 → 400
        code, body = _http(port, "/api/settings/apply-profile", {"profile": "no_such"})
        assert code == 400 and body.get("ok") is False, (code, body)
        assert "未知配置预设" in body.get("message", ""), body

        # 切换回 intranet_trusted：开关回落、预算默认值仍生效
        code, body = _http(port, "/api/settings/apply-profile", {"profile": "intranet_trusted"})
        assert code == 200 and body["ok"] is True, (code, body)
        assert state.config.task_approval.enabled is False
        assert state.config.alerts.enabled is False
        assert state.config.budget.enabled and state.config.operation_policy.enabled
        assert state.config.exec_sandbox.enabled
        assert state.config.review.security_enabled is True
        assert state.config.llm.api_key == "sk-keep-me"

        # 审计日志 audit.jsonl 留痕
        audit_path = tmp / "logs" / "audit.jsonl"
        assert audit_path.is_file(), f"缺少审计日志：{audit_path}"
        entries = [json.loads(line) for line in
                   audit_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        applied = [e for e in entries if e.get("action") == "settings.apply_profile"]
        assert applied, "缺少 settings.apply_profile 审计记录"
        assert applied[0].get("target") == "strict_team", applied
        assert applied[-1].get("target") == "intranet_trusted", applied
        assert "strict_team" in applied[0]["detail"]
        print("ok: Web GET /api/settings/profiles + POST apply-profile（保留 Key/项目 + 审计）")
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    check_expand_all_profiles()
    check_profile_metadata()
    check_cli_init_profile()
    check_web_profiles_api()
    print("\n配置场景预设自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
