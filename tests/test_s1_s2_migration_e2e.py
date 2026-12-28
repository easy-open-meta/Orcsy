"""S1/S2 自动化演练：历史配置样本经真实 HTTP 服务完成迁移 → 保存 → 备份 → 恢复 → 重启。

对 tests/config_samples 下的 0.24 / 0.26 / 0.36 / 0.37 四代样本逐一在隔离临时目录演练：

1. 启动迁移：load_config 按世代注册表迁移到当前 CONFIG_VERSION；
2. GET /api/state 校验迁移后的项目/模型/调度状态；
3. POST /api/settings（设置往返保存：改调度间隔/日志保留天数），落盘盖章当前世代；
4. POST /api/backup 备份配置（归档含 config.yaml / sessions.json）；
5. 模拟损坏（写入超前世代版本，拒绝加载）；
6. 真实 CLI `orcsy restore-config <归档> --config <配置>` 恢复；
7. 重启校验：重新加载并再次启动 OrcsyHTTPServer，状态与备份前一致。

全程隔离临时目录，不触碰宿主真实凭据库或 %APPDATA%\\Orcsy。

运行：uv run python tests/test_s1_s2_migration_e2e.py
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
from pathlib import Path

os.environ.setdefault("ORCSY_SECRET_BACKEND", "file")
os.environ.setdefault("ORCSY_SKIP_UPDATE_CHECK", "1")
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

import _bootstrap  # noqa: F401
import yaml
from _net_helpers import server_port

from orcsy.config import CONFIG_VERSION, load_config
from orcsy.runtime.scheduler import Scheduler
from orcsy.web import AppState, make_server

ROOT = Path(__file__).resolve().parents[1]
SAMPLES_DIR = Path(__file__).resolve().parent / "config_samples"
SAMPLES = [
    ("0.24", SAMPLES_DIR / "config-0.24.yaml"),
    ("0.26", SAMPLES_DIR / "config-0.26.yaml"),
    ("0.36", SAMPLES_DIR / "config-0.36.yaml"),
    ("0.37", SAMPLES_DIR / "config-0.37.yaml"),
]
NEW_INTERVAL = 421
NEW_RETENTION_DAYS = 5


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http(port: int, path: str, body: dict | None = None) -> tuple[int, dict]:
    """本机回环 JSON 请求；对 Windows 回环瞬时 reset 做带退避重试。"""
    last_err: Exception | None = None
    for attempt in range(12):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Connection": "close", "Content-Type": "application/json"},
            method="POST" if body is not None else "GET")
        try:
            with _OPENER.open(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())
        except (ConnectionResetError, TimeoutError, OSError) as e:
            last_err = e
            time.sleep(0.2 * (attempt + 1))
    raise last_err  # type: ignore[misc]


def _prepare_sample(sample: Path, work: Path) -> tuple[Path, Path, dict]:
    """把样本配置拷进隔离数据目录并做最小环境适配（不改变 schema 世代）。"""
    raw = yaml.safe_load(sample.read_text(encoding="utf-8"))
    assert isinstance(raw, dict), sample
    data_dir = work / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    project = work / "sample-app"
    (project / "tasks").mkdir(parents=True, exist_ok=True)
    (project / "AGENT.md").write_text("# 演练项目指引\n", encoding="utf-8")
    # 历史样本里 web 可能绑定 0.0.0.0 或带旧密码散列：隔离测试改回本机免密
    web = raw.get("web")
    if not isinstance(web, dict):
        web = {}
    web.update({"host": "127.0.0.1", "auth_password": "", "open_browser": False})
    raw["web"] = web
    for item in raw.get("projects") or []:
        if isinstance(item, dict):
            item["path"] = str(project)
    cfg_path = data_dir / "config.yaml"
    cfg_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
                        encoding="utf-8")
    return data_dir, cfg_path, raw


def _start_server(cfg_path: Path, log_path: Path) -> tuple[object, int, object]:
    """加载配置、启动 AppState + OrcsyHTTPServer，返回 (server, port, state)。"""
    cfg = load_config(cfg_path, require_api_key=False)
    state = AppState(cfg, Scheduler(cfg), log_path=str(log_path))
    server = make_server(state, "127.0.0.1", 0)
    port = server_port(server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, port, state


def _http_state(port: int) -> dict:
    code, body = _http(port, "/api/state")
    assert code == 200 and "projects" in body, (code, body)
    return body


def _run_restore_cli(archive: Path, cfg_path: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.setdefault("ORCSY_SECRET_BACKEND", "file")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    return subprocess.run(
        [sys.executable, "-m", "orcsy", "restore-config", str(archive),
         "--config", str(cfg_path)],
        cwd=str(ROOT), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False)


def check_sample(version: str, sample: Path) -> None:
    tmp = Path(tempfile.mkdtemp(prefix=f"s1s2-{version}-"))
    server = None
    server2 = None
    try:
        data_dir, cfg_path, raw = _prepare_sample(sample, tmp)
        original_llm_model = str((raw.get("llm") or {}).get("model") or "")
        expected_projects = [str(p.get("name") or "")
                             for p in (raw.get("projects") or [])
                             if isinstance(p, dict)]

        # 1) 启动迁移（load_config 内存迁移，尚未写盘）
        migrated = load_config(cfg_path, require_api_key=False)
        assert migrated.llm.model == original_llm_model
        assert [p.name for p in migrated.projects] == expected_projects
        assert migrated.source_path == cfg_path.resolve()

        # 2) 真实 HTTP 服务：GET /api/state 校验迁移结果
        server, port, state = _start_server(cfg_path, data_dir / "logs" / "app.log")
        body = _http_state(port)
        assert [p["name"] for p in body["projects"]] == expected_projects, body["projects"]
        assert body["llm"]["model"] == original_llm_model, body["llm"]
        assert body["scheduler_cfg"]["interval_seconds"] == migrated.scheduler.interval_seconds

        # 3) POST /api/settings 往返保存：修改调度间隔 + 日志保留天数
        code, saved = _http(port, "/api/settings", {
            "scheduler": {"interval_seconds": NEW_INTERVAL,
                          "max_parallel_agents": migrated.scheduler.max_parallel_agents},
            "logging": {"retention_days": NEW_RETENTION_DAYS,
                        "max_total_mb": migrated.logging.max_total_mb},
        })
        assert code == 200 and saved.get("ok") is True, (version, code, saved)
        body = _http_state(port)
        assert body["scheduler_cfg"]["interval_seconds"] == NEW_INTERVAL, body["scheduler_cfg"]
        assert body["logging"]["retention_days"] == NEW_RETENTION_DAYS, body["logging"]
        assert body["llm"]["model"] == original_llm_model
        raw_disk = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        assert raw_disk["config_version"] == CONFIG_VERSION, raw_disk.get("config_version")
        assert raw_disk["scheduler"]["interval_seconds"] == NEW_INTERVAL
        assert raw_disk["logging"]["retention_days"] == NEW_RETENTION_DAYS
        # 往返：从磁盘重新加载后与内存生效配置一致
        roundtrip = load_config(cfg_path, require_api_key=False)
        assert roundtrip.scheduler.interval_seconds == NEW_INTERVAL
        assert roundtrip.logging.retention_days == NEW_RETENTION_DAYS
        assert [p.name for p in roundtrip.projects] == expected_projects
        saved_bytes = cfg_path.read_bytes()

        # 4) 备份配置（HTTP 手动备份，本地目标落在数据目录 backups/）
        code, backup = _http(port, "/api/backup", {})
        assert code == 200 and backup.get("ok") is True, (version, code, backup)
        archive = Path(str(backup.get("path") or backup.get("handle") or ""))
        assert archive.is_file(), (version, backup)
        assert str(archive.resolve()).startswith(str(data_dir.resolve())), archive

        # 5) 模拟损坏：写入超前世代版本（旧/当前应用应拒绝加载）
        damaged = "config_version: 999\nllm:\n  api_key: broken\n"
        cfg_path.write_text(damaged, encoding="utf-8")
        try:
            load_config(cfg_path, require_api_key=False)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{version}: 损坏配置（世代超前）应拒绝加载")

        # 6) restore-config 真实 CLI 恢复
        res = _run_restore_cli(archive, cfg_path)
        assert res.returncode == 0, (version, res.returncode, res.stdout, res.stderr)
        assert "已恢复" in res.stdout, res.stdout
        assert cfg_path.read_bytes() == saved_bytes, f"{version}: 恢复后应与备份前逐字节一致"
        pre_restore = cfg_path.with_name("config.yaml.pre-restore")
        assert pre_restore.is_file() and pre_restore.read_text(encoding="utf-8") == damaged

        # 7) 重启校验：关闭旧服务，重新加载配置并再次启动 OrcsyHTTPServer
        server.shutdown()
        server.server_close()
        server = None
        restarted_cfg = load_config(cfg_path, require_api_key=False)
        assert restarted_cfg.scheduler.interval_seconds == NEW_INTERVAL
        assert restarted_cfg.logging.retention_days == NEW_RETENTION_DAYS
        assert restarted_cfg.llm.model == original_llm_model
        assert [p.name for p in restarted_cfg.projects] == expected_projects
        assert yaml.safe_load(cfg_path.read_text(encoding="utf-8"))["config_version"] == CONFIG_VERSION
        server2, port2, state2 = _start_server(cfg_path, data_dir / "logs" / "app2.log")
        body2 = _http_state(port2)
        assert [p["name"] for p in body2["projects"]] == expected_projects
        assert body2["llm"]["model"] == original_llm_model
        assert body2["scheduler_cfg"]["interval_seconds"] == NEW_INTERVAL
        assert body2["logging"]["retention_days"] == NEW_RETENTION_DAYS
        assert state2.config.llm.model == original_llm_model
        print(f"ok: 样本 {version} 迁移 → /api/state → 保存往返 → 备份 → 损坏 → restore-config → 重启")
    finally:
        for srv in (server, server2):
            if srv is not None:
                try:
                    srv.shutdown()
                    srv.server_close()
                except Exception:  # noqa: BLE001 — 清理容错
                    pass
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    for version, sample in SAMPLES:
        assert sample.is_file(), f"缺少配置样本：{sample}"
        check_sample(version, sample)
    print("\nS1/S2 自动化迁移恢复演练全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
