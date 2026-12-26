r"""程序自更新：Gitee / GitHub Release 检查 / 下载 / 手动导入 / 静默换名安装。

更新包为 ZIP（orcsy-update-*.zip，含 orcsy-web.exe / orcsy-tray.exe / README*）。
安装目录用户可写时走零 UAC 静默升级：后台线程「换名落位」——解压到安装目录
暂存区，把运行中的 exe 改名 *.exe.old（Windows 允许对运行中的 PE 改名，绕开
镜像锁），新文件 os.replace 落位，再由看护脚本（detached、非提权）等旧进程
退出后清理 .old 并拉起新托盘，全程同一用户权限、不触发 UAC。
安装目录不可写时（如默认装进 C:\Program Files）走提权兜底：解压到用户
temp，弹一次 UAC 由管理员复制脚本完成替换（失败自动回滚），托盘仍由普通
权限看护脚本拉起（新程序绝不运行在管理员态）；用户取消 UAC 则如实报错、
程序继续运行、可重试。安装日志逐步写入，升级结束若有错误自动打开日志文档，
无错误则不打开。Inno 安装包（orcsy-setup-*.exe）仅用于首次安装（允许 UAC）。
Docker / Linux / 源码运行只支持检查，应用时给出对应指引。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

from orcsy.updater.release import _STABLE_MARKER_RE as _STABLE_MARKER_RE
from orcsy.updater.release import UpdateError as UpdateError
from orcsy.updater.release import _host_update_arch as _host_update_arch
from orcsy.updater.release import _pick_update_asset as _pick_update_asset
from orcsy.updater.release import _select_release as _select_release
from orcsy.updater.release import check_update as check_update
from orcsy.updater.release import detect_installer_version as detect_installer_version
from orcsy.updater.release import download_auth_headers as download_auth_headers
from orcsy.updater.release import download_installer as download_installer
from orcsy.updater.release import fetch_expected_sha256 as fetch_expected_sha256
from orcsy.updater.release import parse_sha256_file as parse_sha256_file
from orcsy.updater.release import parse_version as parse_version
from orcsy.updater.release import prune_stale_download_dirs as prune_stale_download_dirs
from orcsy.updater.release import version_newer as version_newer
from orcsy.updater.scripts import _SWAP_FLAG_NAME as _SWAP_FLAG_NAME
from orcsy.updater.scripts import _WATCHDOG_FLAGS as _WATCHDOG_FLAGS
from orcsy.updater.scripts import _clean_env as _clean_env
from orcsy.updater.scripts import _copier_bat as _copier_bat
from orcsy.updater.scripts import _watchdog_bat as _watchdog_bat
from orcsy.updater.scripts import _watchdog_bat_elevated as _watchdog_bat_elevated
from orcsy.updater.scripts import write_restart_watchdog as write_restart_watchdog
from orcsy.updater.scripts import write_watchdog as write_watchdog
from orcsy.updater.state import _HEALED_LOGS as _HEALED_LOGS
from orcsy.updater.state import _INTENT_NAME as _INTENT_NAME
from orcsy.updater.state import _LAST_INSTALL_ID as _LAST_INSTALL_ID
from orcsy.updater.state import _RESULT_MAX_AGE_SECONDS as _RESULT_MAX_AGE_SECONDS
from orcsy.updater.state import _RESULT_PATH as _RESULT_PATH
from orcsy.updater.state import RESULT_REASONS as RESULT_REASONS
from orcsy.updater.state import _default_update_result_path as _default_update_result_path
from orcsy.updater.state import _heal_install_log as _heal_install_log
from orcsy.updater.state import active_install_id as active_install_id
from orcsy.updater.state import append_install_log as append_install_log
from orcsy.updater.state import begin_update_attempt as begin_update_attempt
from orcsy.updater.state import clear_update_intent as clear_update_intent
from orcsy.updater.state import clear_update_result as clear_update_result
from orcsy.updater.state import configure_update_result_path as configure_update_result_path
from orcsy.updater.state import install_log_path as install_log_path
from orcsy.updater.state import open_install_log as open_install_log
from orcsy.updater.state import read_install_log as read_install_log
from orcsy.updater.state import read_update_intent as read_update_intent
from orcsy.updater.state import read_update_result as read_update_result
from orcsy.updater.state import result_matches_intent as result_matches_intent
from orcsy.updater.state import result_message as result_message
from orcsy.updater.state import update_intent_path as update_intent_path
from orcsy.updater.state import update_result_path as update_result_path
from orcsy.updater.state import write_update_result as write_update_result


def can_apply() -> bool:
    """应用更新仅支持 Windows 安装版（frozen 的 orcsy-web/orcsy-tray exe）。"""
    exe = Path(sys.executable).name.lower()
    return (sys.platform == "win32" and getattr(sys, "frozen", False)
            and exe in ("orcsy-web.exe", "orcsy-tray.exe"))
def apply_gate_message() -> str:
    if sys.platform != "win32":
        return "当前为 Docker / Linux 部署：请拉取新镜像或按对应部署方式更新，程序内自更新仅支持 Windows 安装版。"
    if not getattr(sys, "frozen", False):
        return "当前为源码运行：请在仓库执行 git pull 并重新同步依赖。"
    return "当前运行环境不支持程序内自更新。"
_PACKAGE_EXE_NAMES = ("orcsy-web.exe", "orcsy-tray.exe")
_STAGE_DIR_NAME = ".orcsy-staging"
def validate_package(path: Path | str) -> dict:
    """校验 ZIP 更新包：存在、可解压、成员白名单、无路径穿越（zip-slip）。

    返回 {"version": str|None, "members": [文件名]}。
    同版本/不同版本（升/降级）均允许，版本仅供确认展示，不拦截。
    """
    pkg = Path(path)
    if not pkg.is_file():
        raise UpdateError(f"更新包不存在：{pkg}")
    if pkg.suffix.lower() != ".zip":
        raise UpdateError("更新包格式不对：请选择 orcsy-update-*.zip"
                          "（构建产出的 zip 更新包；exe 安装包只用于首次安装）")
    try:
        with zipfile.ZipFile(pkg) as zf:
            bad = zf.testzip()
            if bad is not None:
                raise UpdateError(f"更新包已损坏（成员校验失败：{bad}）")
            names = zf.namelist()
    except zipfile.BadZipFile as e:
        raise UpdateError(f"更新包无法解压（不是有效的 zip 文件）：{e}") from e

    members: list[str] = []
    for n in names:
        if n.endswith("/"):
            continue  # 目录项
        # zip-slip：成员名必须是纯文件名（构建产出的包是扁平结构）
        if "/" in n or "\\" in n or ":" in n or n.startswith("."):
            raise UpdateError(f"更新包包含非法路径成员：{n}")
        if n in _PACKAGE_EXE_NAMES or n.upper().startswith("README"):
            members.append(n)
        else:
            raise UpdateError(f"更新包包含不允许的文件：{n}"
                              "（只允许 orcsy-web.exe / orcsy-tray.exe / README*）")
    missing = [e for e in _PACKAGE_EXE_NAMES if e not in members]
    if missing:
        raise UpdateError(f"更新包缺少必需文件：{', '.join(missing)}")
    return {"version": detect_installer_version(pkg.name), "members": members}
def is_writable(app_dir: Path | str) -> bool:
    """探测安装目录当前用户是否可写（写探针文件即删）；不抛错。

    run_local_install 用它分流：可写 → 零 UAC 换名落位；不可写（如
    Program Files 默认权限）→ 提权兜底（一次 UAC）。
    """
    app_dir = Path(app_dir)
    probe = app_dir / f".orcsy-write-probe-{os.getpid()}"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False
def check_writable(app_dir: Path) -> None:
    """安装目录可写性预检：换名落位需要当前用户写权限（零 UAC 方案的前提）。

    不可写（如 Program Files 默认权限）时明确报错并指引迁移目录——
    不尝试提权，也就不会出现 UAC 窗口。
    注：run_local_install 现改用 is_writable 分流（不可写走提权兜底），
    本函数保留给需要硬失败语义的调用方/测试。
    """
    app_dir = Path(app_dir)
    probe = app_dir / f".orcsy-write-probe-{os.getpid()}"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as e:
        raise UpdateError(
            f"安装目录不可写：{app_dir}（{e}）。静默升级（零 UAC）要求当前用户可写"
            "安装目录，请把程序迁移到用户可写位置（如 %LOCALAPPDATA%\\Orcsy"
            "或其它非系统目录）后重试。") from e
def stage_package(package: Path | str, app_dir: Path | str,
                  log: Path | str) -> list[str]:
    """解压更新包到安装目录暂存区并换名落位（装回原目录）。

    运行中的 exe 先改名 *.exe.old（Windows 允许对运行中 PE 改名，绕开镜像锁），
    新文件随即 os.replace 落位；.old 由看护脚本等旧进程退出后清理（失败时回滚）。
    每步写安装日志；任何失败抛 UpdateError（日志含 traceback，绝不静默吞错）。
    """
    package, app_dir, log = Path(package), Path(app_dir), Path(log)
    info = validate_package(package)  # 防御性复检：即使调用方没校验也拦下脏包
    staging = app_dir / _STAGE_DIR_NAME
    replaced: list[str] = []
    try:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        append_install_log(log, f"解压更新包 {package.name} → 暂存区 {_STAGE_DIR_NAME}/")
        with zipfile.ZipFile(package) as zf:
            zf.extractall(staging)
        for name in sorted(info["members"]):
            src = staging / name
            if not src.is_file():
                continue
            target = app_dir / name
            old = app_dir / (name + ".old")
            if old.exists():
                old.unlink()  # 上次升级的残留
            if target.exists():
                os.replace(target, old)  # 运行中也可改名（镜像锁只挡覆盖/删除）
                append_install_log(log, f"改名 {name} → {name}.old（释放镜像锁）")
            os.replace(src, target)  # 同卷改名，原子落位
            replaced.append(name)
            append_install_log(log, f"落位 {name}")
        shutil.rmtree(staging, ignore_errors=True)
        append_install_log(log, f"文件落位完成，共 {len(replaced)} 个：{', '.join(replaced)}")
    except (OSError, zipfile.BadZipFile) as e:
        append_install_log(log, f"安装失败：{e}\n{traceback.format_exc()}")
        shutil.rmtree(staging, ignore_errors=True)
        raise UpdateError(f"安装更新包失败：{e}") from e
    return replaced
def _auto_backup_config(log: Path) -> None:
    """升级前自动备份配置（best-effort：备份失败不阻止升级，只记日志）。

    配置定位：Docker/ORCSY_DATA_DIR 环境变量与 Windows 标准位置逐个探测；
    找不到配置就跳过（桌面 portable 等场景由用户自行 backup-config）。
    """
    import os as _os
    from pathlib import Path as _Path

    from orcsy.config import load_config, resolve_storage_target
    from orcsy.storage import LocalProvider, build_provider
    from orcsy.storage.backup import create_backup, push_backup_archive

    candidates = []
    env_dir = _os.environ.get("ORCSY_DATA_DIR")
    if env_dir:
        candidates.append(_os.path.join(env_dir, "config.yaml"))
    if _os.name == "nt":
        candidates.append(_os.path.join(_os.environ.get("APPDATA", ""), "Orcsy", "config.yaml"))
    candidates.append("/data/config.yaml")
    for cand in candidates:
        cfg_path = _Path(cand)
        if not cfg_path.is_file():
            continue
        try:
            archive = create_backup(cfg_path, cfg_path.parent / "backups", keep_last=10)
            append_install_log(log, f"升级前配置备份: {archive}")
            try:
                cfg = load_config(cfg_path, require_api_key=False)
                target = resolve_storage_target(cfg.storage_targets, cfg.backup.target)
                provider = build_provider(target, base_dir=cfg_path.parent)
                if not isinstance(provider, LocalProvider):
                    handle = push_backup_archive(archive, provider,
                                                 keep_last=cfg.backup.keep_last)
                    append_install_log(log, f"升级前配置备份已推送 {provider.kind}: {handle}")
            except Exception as push_exc:  # noqa: BLE001 — 推送失败不阻止升级
                append_install_log(log, f"升级前配置备份推送失败（不阻止升级）: {push_exc}")
        except Exception as exc:  # noqa: BLE001 — 备份失败不阻止升级
            append_install_log(log, f"升级前配置备份失败（不阻止升级）: {exc}")
        return
    append_install_log(log, "升级前配置备份跳过：未找到 config.yaml")
def start_watchdog(bat: Path) -> subprocess.Popen | None:
    """分离启动看护脚本（无提权、无窗口）；环境经 _clean_env 剥离脏 bootstrap 变量。"""
    return subprocess.Popen(["cmd", "/c", str(bat)],
                            cwd=str(Path(bat).parent), env=_clean_env(),
                            creationflags=_WATCHDOG_FLAGS, close_fds=True)
def plan_restart() -> tuple[Path, Path]:
    """手动重启的前置计算：返回 (看护脚本路径, 待启动的 exe)。

    仅 Windows 安装版支持（同 can_apply 门槛）；不满足时抛 UpdateError，
    由 Web 层转 400 提示（源码：git pull 自行重启；Docker：重启容器）。
    """
    if not can_apply():
        raise UpdateError(
            "当前运行环境不支持程序内重启：" +
            ("请源码方式自行 Ctrl+C 后重新启动（改动在下次启动生效）。"
             if sys.platform == "win32" and not getattr(sys, "frozen", False)
             else "请按部署方式手动重启（Docker 重启容器 / Linux 重启进程）。"))
    app_dir = Path(sys.executable).parent
    return write_restart_watchdog(app_dir, os.getpid()), Path(sys.executable)
def run_local_install(package: Path | str, app_dir: Path | str,
                      log: Path | str) -> dict:
    """静默安装主流程（后台线程调用，零 UAC）：校验 → 启动看护 → 换名落位。

    成功返回 {"version", "replaced"}，随后调用方应退出本进程，由看护脚本
    等旧进程退出后拉起新版。失败抛 UpdateError：日志已含 traceback，
    调用方负责弹窗并自动打开日志（看护已按需终止，不会干扰重试）。
    """
    package, app_dir, log = Path(package), Path(app_dir), Path(log)
    if not can_apply():
        raise UpdateError(apply_gate_message())
    _auto_backup_config(log)
    info = validate_package(package)
    intent = begin_update_attempt(app_dir, log, info.get("version"))
    install_id = str(intent["install_id"])
    if not is_writable(app_dir):
        # Program Files 等系统目录：提权兜底（一次 UAC），不再是死路报错
        return run_elevated_install(package, app_dir, log, info, install_id)
    append_install_log(log, f"==== 开始安装 {package.name}"
                            f"（目标版本 {info['version'] or '未知'}）→ {app_dir} ====")
    # 崩溃面包屑：若进程在完成前被杀，下次启动消费到「中断」并如实提示
    write_update_result({"ok": False, "reason": "install-interrupted",
                         "install_id": install_id})
    bat = write_watchdog(app_dir, log, install_id=install_id)
    append_install_log(log, f"启动看护脚本 {bat.name}（等待旧进程退出后拉起新版）")
    proc = start_watchdog(bat)
    try:
        replaced = stage_package(package, app_dir, log)
    except UpdateError:
        if proc is not None:  # 失败不退出进程：终止看护，避免它误判中断/回滚
            try:
                proc.kill()
            except OSError:
                pass
        clear_update_result()  # 错误已在本进程即时弹窗+开日志，避免下次启动重复报
        clear_update_intent()
        raise
    (app_dir / _SWAP_FLAG_NAME).write_text("", encoding="utf-8")
    append_install_log(log, "换名落位完成；旧进程退出后看护脚本将拉起新版（成功不打开日志）")
    return {"version": info["version"], "replaced": replaced}
def run_elevated_install(package: Path, app_dir: Path, log: Path,
                         info: dict, install_id: str = "") -> dict:
    """提权兜底安装：一次 UAC，管理员复制 + 普通权限看护拉起新托盘。

    调用前提：run_local_install 已判定 app_dir 不可写。UAC 同意框在
    Start-Process -Verb RunAs 时弹出（阻塞到用户决定）：
    - 批准 → 复制脚本启动，函数返回，调用方退出进程，看护接管后续；
    - 拒绝 → 终止看护、清理 temp 与面包屑，抛 UpdateError（程序继续运行）。
    """
    if not install_id:
        install_id = str(begin_update_attempt(
            app_dir, log, info.get("version"))["install_id"])
    work = Path(tempfile.gettempdir()) / f"orcsy-elev-{os.getpid()}"
    staging = work / "staging"
    marker = work / "copy-done.txt"
    shutil.rmtree(work, ignore_errors=True)  # 上次失败残留
    staging.mkdir(parents=True)
    append_install_log(log, f"==== 开始提权安装 {package.name}"
                            f"（目标版本 {info['version'] or '未知'}）→ {app_dir}"
                            f"（安装目录不可写，将请求一次管理员授权） ====")
    with zipfile.ZipFile(package) as zf:
        zf.extractall(staging)
    members = [n for n in sorted(info["members"]) if (staging / n).is_file()]
    if not members:
        shutil.rmtree(work, ignore_errors=True)
        clear_update_intent()
        raise UpdateError("更新包解压后没有可安装的文件")

    pid = os.getpid()
    copier = work / "orcsy-elev-copy.bat"
    copier.write_text(_copier_bat(staging, app_dir, log, marker, pid, members),
                      encoding="gbk")
    wdog = work / "orcsy-elev-watchdog.bat"
    wdog.write_text(_watchdog_bat_elevated(app_dir, log, update_result_path(),
                                           app_dir / "orcsy-tray.exe", pid, marker,
                                           install_id), encoding="gbk")
    # 崩溃面包屑：提权复制完成前进程被杀，下次启动如实报「中断」
    write_update_result({"ok": False, "reason": "install-interrupted",
                         "install_id": install_id})

    # 先拉管理员复制脚本（UAC 同意框在这里弹出，阻塞到用户决定），批准成功后
    # 再启动看护——顺序不能反：看护等旧进程退出只给 60 秒，若用户迟迟不点
    # UAC，先启动的看护会误报「旧进程未退出」退出，复制完成后就没人拉起新版了
    # cmd /c ""path"" 的双引号形态处理带空格路径（C:\Program Files\...）
    ps_cmd = (f'Start-Process -FilePath "$env:SystemRoot\\System32\\cmd.exe" '
              f'-ArgumentList \'/c ""{copier}""\' -Verb RunAs -WindowStyle Hidden')
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True, timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        rc, err_text = r.returncode, (r.stderr or b"").decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        rc, err_text = -1, str(e)
    if rc != 0:
        # UAC 被拒绝/取消：清理痕迹、如实报错（程序继续运行，可重试）
        shutil.rmtree(work, ignore_errors=True)
        clear_update_result()
        clear_update_intent()
        append_install_log(log, f"提权启动失败或被取消（returncode={rc}）：{err_text[:200]}")
        raise UpdateError(
            "用户取消了管理员授权（UAC），更新未开始，程序继续运行。可重试更新；"
            "或把程序迁移到用户可写目录（如 %LOCALAPPDATA%\\Orcsy）后即可零 UAC 静默更新。")
    proc = start_watchdog(wdog)
    append_install_log(log, f"UAC 已批准，复制脚本运行中；启动看护脚本 {wdog.name}"
                            "（普通权限：等复制完成后拉起新托盘）")
    append_install_log(log, "旧进程即将退出，复制完成后看护脚本将拉起新版（成功不打开日志）")
    return {"version": info["version"], "replaced": members, "elevated": True,
            "watchdog": proc is not None}


__all__ = [
    "UpdateError",
    "parse_version",
    "version_newer",
    "_host_update_arch",
    "_pick_update_asset",
    "_STABLE_MARKER_RE",
    "_select_release",
    "check_update",
    "download_installer",
    "download_auth_headers",
    "parse_sha256_file",
    "fetch_expected_sha256",
    "prune_stale_download_dirs",
    "detect_installer_version",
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
    "_watchdog_bat",
    "write_watchdog",
    "_clean_env",
    "_WATCHDOG_FLAGS",
    "write_restart_watchdog",
    "_copier_bat",
    "_watchdog_bat_elevated",
    "_SWAP_FLAG_NAME",
    "can_apply",
    "apply_gate_message",
    "_PACKAGE_EXE_NAMES",
    "_STAGE_DIR_NAME",
    "validate_package",
    "is_writable",
    "check_writable",
    "stage_package",
    "_auto_backup_config",
    "start_watchdog",
    "plan_restart",
    "run_local_install",
    "run_elevated_install",
]
