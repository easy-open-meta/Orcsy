"""自更新状态：安装日志、结果面包屑与安装尝试 intent 文件（从 orcsy/updater.py 拆出）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from orcsy.updater.release import UpdateError


def install_log_path(config: Any = None) -> Path:
    """安装日志路径：<配置目录>/logs/install.log（与 orcsy.log 同目录，便于查找）。

    无配置时退回 %TEMP%\\orcsy-setup-install.log（自检/测试用兜底）。
    """
    src = getattr(config, "source_path", None) if config is not None else None
    if src:
        return Path(src).parent / "logs" / "install.log"
    return Path(tempfile.gettempdir()) / "orcsy-setup-install.log"
def append_install_log(log: Path, text: str) -> None:
    """往安装日志追加一行（带时间戳）。日志写失败不掩盖主错误——调用方仍会弹窗。

    编码约定：整份日志统一 UTF-8（新建时带 BOM，Notepad/VS Code 据此识别）。
    bat 脚本只写纯 ASCII 行（时间戳用 powershell 的 ASCII 格式，不用 %date%——
    中文系统下它带「周一」字样、按控制台 GBK 码页落盘，与 UTF-8 行混编后
    任何编辑器都只能正确显示一半）。历史混编码旧日志由 _heal_install_log
    改名归档后重开新文件。
    """
    try:
        log = Path(log)
        log.parent.mkdir(parents=True, exist_ok=True)
        _heal_install_log(log)
        fresh = not log.exists() or log.stat().st_size == 0
        with open(log, "a", encoding="utf-8-sig" if fresh else "utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except OSError:
        pass
# 每个路径每进程只体检一次，避免每次追加都读全文件
_HEALED_LOGS: set[str] = set()
def _heal_install_log(log: Path) -> None:
    """旧日志若是混编码（GBK 的 bat 行 + UTF-8 的 Python 行），改名归档重开。

    混编码文件不存在「正确打开方式」：Notepad 按 ANSI 读则 UTF-8 行乱码，
    按 UTF-8 读则 GBK 行乱码。归档名保留 .legacy-gbk 后缀供人工翻查。
    """
    key = str(log)
    if key in _HEALED_LOGS:
        return
    _HEALED_LOGS.add(key)
    try:
        if not log.exists() or log.stat().st_size == 0:
            return
        raw = log.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            log.replace(log.with_name(log.name + ".legacy-gbk"))
        except OSError:
            pass
    except OSError:
        pass
def read_install_log(log: Path | None = None, max_chars: int = 4000) -> str:
    """读取安装日志的尾部（诊断静默安装失败用）。utf-8-sig 兼容带 BOM 的新日志。"""
    log = Path(log) if log else install_log_path()
    try:
        return log.read_text(encoding="utf-8-sig", errors="replace")[-max_chars:]
    except OSError:
        return ""
def open_install_log(log: Path) -> None:
    """自动打开安装日志文档——仅供错误路径调用（成功升级不打开、不打扰用户）。"""
    log = Path(log)
    if not log.exists():
        return
    try:
        if sys.platform == "win32":
            os.startfile(log)  # noqa: S606 — 本机用户查看自己的安装日志
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, str(log)])
    except OSError:
        pass
# 结果标记的时效：看护脚本写完到新进程启动只隔秒~分钟（含提权复制也以分钟计）。
# 隔了几小时/几天才被读到的只可能是历史残留（如手动安装包升级后的首次启动）。
_RESULT_MAX_AGE_SECONDS = 30 * 60
_RESULT_PATH: Path | None = None
def configure_update_result_path(path: Path | str | None) -> None:
    """Bind the per-instance result marker (config dir) instead of shared %TEMP%.

    %TEMP% is shared by tests, other Orcsy instances and manual installs; a stale
    marker there can be consumed by an unrelated instance and show a false
    "upgrade failed" dialog. AppState binds this path before consuming/installing.
    """
    global _RESULT_PATH
    _RESULT_PATH = Path(path) if path else None
def _default_update_result_path() -> Path:
    """No AppState (tests/CLI): private temp dir, never the old shared %TEMP% file."""
    return (Path(tempfile.gettempdir()) / f"orcsy-update-{os.getpid()}"
            / "orcsy-update-result.json")
def update_result_path() -> Path:
    return _RESULT_PATH or _default_update_result_path()
def write_update_result(res: dict, path: Path | str | None = None) -> None:
    try:
        path = Path(path) if path else update_result_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(res, ensure_ascii=False),
                        encoding="utf-8")
    except OSError:
        pass
def read_update_result(max_age_seconds: float = _RESULT_MAX_AGE_SECONDS,
                       path: Path | str | None = None) -> dict | None:
    try:
        path = Path(path) if path else update_result_path()
        age = time.time() - path.stat().st_mtime
        res = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(res, dict):
        return None
    if age > max_age_seconds:
        return None  # 过期残留：消费方会顺手清掉，不再残留也不弹窗
    return res
def clear_update_result(path: Path | str | None = None) -> None:
    try:
        (Path(path) if path else update_result_path()).unlink()
    except OSError:
        pass
_INTENT_NAME = "orcsy-update-intent.json"
_LAST_INSTALL_ID = ""
def update_intent_path() -> Path:
    return update_result_path().with_name(_INTENT_NAME)
def begin_update_attempt(app_dir: Path | str, log: Path | str,
                         target_version: str | None) -> dict:
    """Write the per-install intent and bind the result marker to config dir."""
    state_dir = Path(log).parent.parent / "state"
    configure_update_result_path(state_dir / "orcsy-update-result.json")
    install_id = uuid.uuid4().hex
    intent = {
        "install_id": install_id,
        "app_dir": str(Path(app_dir).resolve()),
        "target_version": str(target_version or ""),
        "created_at": time.time(),
    }
    path = update_intent_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(intent, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        raise UpdateError(f"无法写入升级意图文件：{e}") from e
    global _LAST_INSTALL_ID
    _LAST_INSTALL_ID = install_id
    return intent
def read_update_intent(max_age_seconds: float = _RESULT_MAX_AGE_SECONDS) -> dict | None:
    try:
        path = update_intent_path()
        age = time.time() - path.stat().st_mtime
        if age > max_age_seconds:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
def clear_update_intent() -> None:
    global _LAST_INSTALL_ID
    _LAST_INSTALL_ID = ""
    try:
        update_intent_path().unlink()
    except OSError:
        pass
def active_install_id() -> str:
    return _LAST_INSTALL_ID
def result_matches_intent(res: dict | None, intent: dict | None,
                          app_dir: Path | str) -> bool:
    if not isinstance(res, dict) or not isinstance(intent, dict):
        return False
    rid = str(res.get("install_id") or "")
    iid = str(intent.get("install_id") or "")
    if not rid or not iid or rid != iid:
        return False
    want = str(intent.get("app_dir") or "")
    if not want:
        return False
    try:
        return os.path.normcase(str(Path(want).resolve())) == os.path.normcase(
            str(Path(app_dir).resolve()))
    except (OSError, RuntimeError):
        return False
# 看护脚本写入 result 的 reason 码 → 中文说明（新进程转述给用户/安装日志）
RESULT_REASONS = {
    "ok": "升级成功",
    "install-interrupted": "升级在文件替换完成前被中断，已尽力回滚；请重新安装更新包",
    "interrupted": "升级在文件替换完成前被中断，已回滚残留文件；请重新安装更新包",
    "partial-swap-rolled-back": "升级中途被中断，部分文件已回滚为旧版；请重新安装更新包",
    "tray-missing": "升级后未找到 orcsy-tray.exe，无法自动重启；请检查安装目录后手动启动",
    "tray-died-on-start": "新版程序启动后立即退出；可能更新包与当前系统不兼容，详见安装日志",
    "old-process-lingering": "旧进程未在预期时间内退出，升级未完成；请关闭程序后重新安装",
    "elevated-copy-timeout": "提权复制未在预期时间内完成，已按旧版重新启动；请重试更新或查看安装日志",
    "elevated-copy-failed": "提权复制文件失败（已回滚为旧版并重新启动）；详见安装日志",
    "install-unexpected-error": "升级过程中出现非预期异常，安装未完成；请查看安装日志并重试",
}
def result_message(reason: str) -> str:
    return RESULT_REASONS.get(str(reason or ""), f"升级未完成（{reason or '未知原因'}）")


__all__ = [
    "install_log_path",
    "append_install_log",
    "_heal_install_log",
    "read_install_log",
    "open_install_log",
    "_RESULT_MAX_AGE_SECONDS",
    "configure_update_result_path",
    "_default_update_result_path",
    "update_result_path",
    "write_update_result",
    "read_update_result",
    "clear_update_result",
    "_INTENT_NAME",
    "_LAST_INSTALL_ID",
    "update_intent_path",
    "begin_update_attempt",
    "read_update_intent",
    "clear_update_intent",
    "active_install_id",
    "result_matches_intent",
    "RESULT_REASONS",
    "result_message",
    "_HEALED_LOGS",
    "_RESULT_PATH",
]
