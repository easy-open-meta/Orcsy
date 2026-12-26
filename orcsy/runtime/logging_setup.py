"""统一日志：控制台 + 滚动文件 + 按保留天数归档/清理。"""

from __future__ import annotations

import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

_FMT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"

# RotatingFileHandler 的大小滚动上限（与保留天数的时间归档互为兜底）
_MAX_LOG_BYTES = 5 * 1024 * 1024
_BACKUP_COUNT = 5
_ARCHIVE_DIR = "archive"


def setup_logging(level: str = "INFO", file: str = "logs/orcsy.log") -> logging.Logger:
    logger = logging.getLogger("orcsy")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False

    console = logging.StreamHandler()
    console.setLevel(getattr(logging, level.upper(), logging.INFO))
    console.setFormatter(logging.Formatter(_FMT))
    logger.addHandler(console)

    log_path = Path(file)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        log_path, maxBytes=_MAX_LOG_BYTES, backupCount=_BACKUP_COUNT, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(_FMT))
    logger.addHandler(file_handler)

    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"orcsy.{name}")


def reconfigure_log_file(file: str) -> str:
    """把文件日志热切换到新路径（保存设置后立即生效，不需要重启）。

    先挂新 handler 再摘旧 handler，避免切换瞬间丢日志；路径未变返回空串。
    Windows 上旧文件句柄必须先关闭才能改名/归档，这里同步 close。
    失败抛 OSError，由调用方决定是否忽略（旧 handler 不受影响）。
    """
    logger = logging.getLogger("orcsy")
    target = Path(file)
    if not target.is_absolute():
        target = Path.cwd() / target
    target = target.resolve()
    existing = [h for h in logger.handlers if isinstance(h, logging.FileHandler)]
    if len(existing) == 1:
        current = Path(getattr(existing[0], "baseFilename", "")).resolve()
        if os.path.normcase(str(current)) == os.path.normcase(str(target)):
            return ""
    target.parent.mkdir(parents=True, exist_ok=True)
    level = existing[0].level if existing else logging.DEBUG
    formatter = existing[0].formatter if existing else logging.Formatter(_FMT)
    handler = RotatingFileHandler(
        target, maxBytes=_MAX_LOG_BYTES, backupCount=_BACKUP_COUNT, encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    for h in existing:
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:  # noqa: BLE001 — 关闭旧句柄失败不阻断切换
            pass
    return f"日志文件已切换到 {target}"


def anchored_log_path(config) -> Path:
    """config.logging.file 相对路径锚定到配置文件所在目录（与 cmd_web 同规则）。"""
    p = Path(config.logging.file)
    if not p.is_absolute() and config.source_path:
        p = config.source_path.parent / p
    return p


def _created_ts(path: Path) -> float:
    """文件创建时间：Windows 的 st_ctime 即创建时刻；其它平台退化用 mtime。"""
    st = path.stat()
    return st.st_ctime if sys.platform == "win32" else st.st_mtime


def rotate_and_cleanup(log_file: str | Path, retention_days: int,
                       max_total_mb: int = 0,
                       now: float | None = None) -> str | None:
    """按保留天数与体积上限归档/清理日志，返回给人看的说明（无动作时 None）。

    - 归档：活动日志的创建时间超过 retention_days 天 → 挪进 logs/archive/ 并
      重新打开新日志。Windows 不能重命名打开中的文件，因此先摘下文件句柄、
      改名、再按原级别/格式重建；另有 5MB×5 的大小滚动兜底，两者互不影响。
    - 按天清理：logs/archive/ 与 logs/ 下 mtime 超过保留期的旧日志删除
      （含大小滚动产生的 orcsy.log.N）。
    - 按大小清理：max_total_mb > 0 时，日志体系（活动日志 + 滚动备份 + 归档）
      总占用超过上限 → 从最旧的候选开始删，直到回到限额内。活动日志不可删
      （句柄占用，且有 5MB 滚动兜底）；install.log / usage.jsonl 不属于日志
      体系，不计入统计也不删除。
    - retention_days <= 0 关闭归档与按天清理；max_total_mb <= 0 关闭按大小
      清理——两个开关彼此独立。
    """
    log_path = Path(log_file)
    now = time.time() if now is None else now
    notes: list[str] = []

    def _candidates() -> list[Path]:
        """可清理的日志文件：大小滚动备份 + 归档（不含活动日志本体）。"""
        out = list(log_path.parent.glob(f"{log_path.name}.*"))  # orcsy.log.N
        out += list((log_path.parent / _ARCHIVE_DIR).glob(f"{log_path.stem}-*{log_path.suffix}"))
        # 历史版本曾把归档放在 logs/ 根下，一并兼容
        out += list(log_path.parent.glob(f"{log_path.stem}-*{log_path.suffix}"))
        return [f for f in out if f.is_file()]

    # ---- 归档：活动日志写满保留期就挪走 ----
    if int(retention_days) > 0:
        retention_days = int(retention_days)
        if log_path.is_file() and log_path.stat().st_size > 0:
            age_days = (now - _created_ts(log_path)) / 86400
            if age_days >= retention_days:
                logger = logging.getLogger("orcsy")
                # 匹配当前指向活动日志的文件句柄：两边都用 abspath+normcase 比较，
                # 避免 Windows 上 8.3 短路径（RUNNER~1）经 resolve 解析成长名后与
                # baseFilename（abspath 保留短名）不一致，导致句柄未被摘除、
                # 归档 move 触发 WinError 32（文件被占用）。
                swapped = [h for h in logger.handlers
                           if isinstance(h, logging.FileHandler)
                           and os.path.normcase(os.path.abspath(
                               getattr(h, "baseFilename", "")))
                           == os.path.normcase(os.path.abspath(str(log_path)))]
                for h in swapped:
                    logger.removeHandler(h)
                    h.close()
                archive_dir = log_path.parent / _ARCHIVE_DIR
                archive_dir.mkdir(parents=True, exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                dst = archive_dir / f"{log_path.stem}-{stamp}{log_path.suffix}"
                # 目标已存在（升级换名落位时新旧进程同秒各归档一次 → stamp 相同）
                # 时不能直接放弃：Path.rename 在 Windows 上目标已存在即 WinError 183，
                # 原文件保留会让之后每轮调度反复重试刷屏。按秒去重重试（-2/-3/…），
                # 归档成功且绝不覆盖已有归档。
                seq = 1
                while dst.exists():
                    seq += 1
                    dst = archive_dir / f"{log_path.stem}-{stamp}-{seq}{log_path.suffix}"
                    if seq > 99:  # 兜底：极端重名下放弃本次归档，不影响日志续写
                        break
                try:
                    log_path.rename(dst)
                    notes.append(f"已归档 {log_path.name} → archive/{dst.name}")
                except OSError as e:
                    notes.append(f"归档失败（保留原文件）：{e}")
                # 为被摘掉的文件句柄重建：无论改名成败都指向原活动路径——
                # 成功则此处是全新日志；失败则原文件还在，续写不丢输出
                for h in swapped:
                    nh = RotatingFileHandler(log_path,
                                             maxBytes=_MAX_LOG_BYTES,
                                             backupCount=_BACKUP_COUNT, encoding="utf-8")
                    nh.setLevel(h.level)
                    nh.setFormatter(h.formatter)
                    logger.addHandler(nh)

        # ---- 清理：超过保留期的旧日志（归档 + 大小滚动备份） ----
        deadline = now - retention_days * 86400
        for f in _candidates():
            try:
                if f.stat().st_mtime < deadline:
                    f.unlink()
                    notes.append(f"已清理过期日志 {f.name}")
            except OSError:
                continue

    # ---- 按大小清理：日志体系总占用超上限，从最旧删起 ----
    max_total_mb = int(max_total_mb)
    if max_total_mb > 0:
        limit = max_total_mb * 1024 * 1024

        def _log_size() -> int:
            """日志体系占用：活动日志 + 滚动备份 + 归档（不含 install.log 等）。"""
            total = 0
            if log_path.is_file():
                total += log_path.stat().st_size
            for f in _candidates():
                total += f.stat().st_size
            return total

        removed, freed = 0, 0
        for f in sorted(_candidates(), key=lambda p: p.stat().st_mtime):
            if _log_size() <= limit:
                break
            try:
                size = f.stat().st_size
                f.unlink()
                removed += 1
                freed += size
                notes.append(f"已按大小清理 {f.name}")
            except OSError:
                continue
        if removed:
            notes.append(f"按大小清理完成：删除 {removed} 个旧日志"
                         f"（释放 {freed / 1024 / 1024:.1f} MB，"
                         f"上限 {max_total_mb} MB）")
    return "；".join(notes) or None


__all__ = [
    "setup_logging",
    "get_logger",
    "anchored_log_path",
    "rotate_and_cleanup",
]

