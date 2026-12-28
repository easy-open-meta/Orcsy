"""自更新批处理脚本生成：看护脚本、提权复制脚本、重启脚本与干净环境（从 orcsy/updater.py 拆出）。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from orcsy.updater.state import update_result_path

_SWAP_FLAG_NAME = ".orcsy-swapped"
def _watchdog_bat(app_dir: Path, log: Path, result: Path, tray: Path,
                  pid: int, install_id: str = "") -> str:
    """构建看护脚本（.bat）内容：等旧进程退出 → 清理/回滚 .old → 拉起新托盘。

    全程无提权（普通用户权限即可），因此零 UAC。脚本只写 ASCII 行（避免
    控制台代码页把中文写花）；中文说明由新进程按 result 的 reason 码转述。
    结果标记必须在拉起程序之前写好——新进程启动即消费，避免竞态误报。
    启动成功的判据是「新进程消费掉了结果标记」（AppState 启动时读取并清除），
    而不是进程存活：卡死在错误对话框上的 exe 也算「存活」，不能骗过健康检查。
    出错才 `start notepad` 打开安装日志；成功路径绝不打开。
    """
    app_dir_s, log_s, result_s, tray_s = (str(p) for p in (app_dir, log, result, tray))
    lines = [
        "@echo off",
        "setlocal",
        # PyInstaller 父进程会把 bootstrap 环境变量（_PYI_*）传给子进程；
        # 不清掉的话，被拉起的新 exe 会误认自己是「已解压子进程」，直接去
        # 旧实例的 _MEI 目录加载 Python DLL（该目录正被旧实例删除）→ 起不来。
        # PYINSTALLER_RESET_ENVIRONMENT=1 再兜一层：强制任何 PyInstaller 子
        # 进程按全新 bootstrap 走（重新解压）。
        'set "_PYI_APPLICATION_HOME_DIR="',
        'set "_PYI_PARENT_PROCESS_LEVEL="',
        'set "_PYI_ARCHIVE_FILE="',
        'set "_PYI_SPLASH_IPC="',
        'set "_MEIPASS="',
        'set "_MEIPASS2="',
        'set "PYINSTALLER_RESET_ENVIRONMENT=1"',
        f'set "APPDIR={app_dir_s}"',
        f'set "LOG={log_s}"',
        f'set "RESULT={result_s}"',
        f'set "TRAY={tray_s}"',
        f"set PID={pid}",
        f'set "IID={install_id}"',
        # 时间戳统一 ASCII：zh-CN 系统的 %date% 带「周一」字样、按控制台 GBK
        # 码页落盘，与 Python 写的 UTF-8 行混编后任何编辑器都只显示对一半
        'set "NOW="',
        'for /f "usebackq delims=" %%T in (`powershell -NoProfile -Command '
        '"(Get-Date).ToString(\'yyyy-MM-dd HH:mm:ss\')"`) do set "NOW=%%T"',
        'if not defined NOW set "NOW=%time%"',
        "set ERR=0",
        "set REASON=ok",
        "rem ---- wait for the old process to exit (max ~60s) ----",
        'powershell -NoProfile -Command "if (Get-Process -Id %PID% -ErrorAction '
        'SilentlyContinue) { try { Wait-Process -Id %PID% -Timeout 60 -ErrorAction '
        'Stop } catch { if (Get-Process -Id %PID% -ErrorAction '
        'SilentlyContinue) { exit 1 } } }"',
        "if errorlevel 1 goto timeout",
        "rem ---- clean or roll back *.old images ----",
        'for %%F in ("%APPDIR%\\*.old") do call :handle_old "%%~fF" "%%~dpnF"',
        "rem ---- swap-complete flag written by the app after files landed ----",
        f'if not exist "%APPDIR%\\{_SWAP_FLAG_NAME}" goto noswap',
        f'del /f /q "%APPDIR%\\{_SWAP_FLAG_NAME}" >nul 2>&1',
        "goto start_tray",
        ":noswap",
        "set ERR=1",
        "set REASON=interrupted",
        'echo [%NOW%] ERROR: update interrupted before files swapped >> "%LOG%"',
        ":start_tray",
        'if not exist "%TRAY%" goto notray',
        "rem result marker is written BEFORE relaunch: the new process consumes it",
        "rem on startup, so a later write would race with that read",
        'if "%ERR%"=="0" goto write_ok',
        'echo {"ok": false, "reason": "%REASON%", "install_id": "%IID%"} > "%RESULT%"',
        "goto relaunch",
        ":write_ok",
        'echo {"ok": true, "install_id": "%IID%"} > "%RESULT%"',
        ":relaunch",
        'start "" "%TRAY%" --tray',
        "rem health = the new app consumed the result marker (proves it booted);",
        "rem a process stuck on an error dialog would fool a liveness probe",
        "set /a H=0",
        ":health",
        "ping -n 2 127.0.0.1 >nul",
        'if not exist "%RESULT%" goto running',
        "set /a H+=1",
        "if %H% GEQ 30 goto boot_failed",
        "goto health",
        ":boot_failed",
        "set ERR=1",
        "set REASON=tray-died-on-start",
        'echo {"ok": false, "reason": "tray-died-on-start", "install_id": "%IID%"} > "%RESULT%"',
        'echo [%NOW%] ERROR: new version never finished starting >> "%LOG%"',
        "goto finish",
        ":running",
        "goto finish",
        ":notray",
        "set ERR=1",
        "set REASON=tray-missing",
        'echo {"ok": false, "reason": "tray-missing", "install_id": "%IID%"} > "%RESULT%"',
        'echo [%NOW%] ERROR: "%TRAY%" not found, cannot restart >> "%LOG%"',
        "goto finish",
        ":timeout",
        "set ERR=1",
        "set REASON=old-process-lingering",
        'echo {"ok": false, "reason": "old-process-lingering", "install_id": "%IID%"} > "%RESULT%"',
        'echo [%NOW%] ERROR: old process did not exit within 60s >> "%LOG%"',
        "goto finish",
        ":handle_old",
        'if exist "%~2" goto old_del',
        'move /y "%~1" "%~2" >nul',
        "set ERR=1",
        'if "%REASON%"=="ok" set REASON=partial-swap-rolled-back',
        'echo [%NOW%] rolled back %~nx1 >> "%LOG%"',
        "goto :eof",
        ":old_del",
        'del /f /q "%~1" >nul 2>&1',
        "goto :eof",
        ":finish",
        'if "%ERR%"=="0" goto done',
        'echo [%NOW%] ERROR: finished with errors, reason=%REASON% >> "%LOG%"',
        'start "" notepad "%LOG%"',
        ":done",
        "exit /b 0",
    ]
    return "\r\n".join(lines)
def write_watchdog(app_dir: Path, log: Path, pid: int | None = None,
                   install_id: str = "") -> Path:
    """生成看护脚本到安装目录并返回其路径（调用方负责启动）。"""
    app_dir, log = Path(app_dir), Path(log)
    bat = app_dir / "orcsy-update-watchdog.bat"
    content = _watchdog_bat(app_dir, log, update_result_path(),
                            app_dir / "orcsy-tray.exe",
                            pid if pid is not None else os.getpid(),
                            install_id)
    bat.write_text(content, encoding="gbk")
    return bat
def _clean_env() -> dict[str, str]:
    """为子进程构建干净环境：剥离 PyInstaller bootstrap 变量。

    PyInstaller 6.x 的 onefile 父进程会把 _PYI_APPLICATION_HOME_DIR /
    _PYI_PARENT_PROCESS_LEVEL / _PYI_ARCHIVE_FILE 传给子进程；换名落位后新
    exe 与旧 exe 路径相同，_PYI_ARCHIVE_FILE 匹配会让 bootloader 跳过环境
    重置、误认自己是「已解压子进程」，直接去旧实例的 _MEI 目录加载 Python
    DLL（该目录正被旧实例退出清理）→ Failed to load Python DLL。_MEIPASS* 是
    老版变量名，一并剥离兜底；PYINSTALLER_RESET_ENVIRONMENT=1 强制全新 bootstrap。
    """
    drop = ("_PYI_APPLICATION_HOME_DIR", "_PYI_PARENT_PROCESS_LEVEL",
            "_PYI_ARCHIVE_FILE", "_PYI_SPLASH_IPC", "_MEIPASS", "_MEIPASS2")
    env = {k: v for k, v in os.environ.items() if k.upper() not in drop}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env
# 看护脚本进程创建标志：只用 CREATE_NO_WINDOW（隐藏控制台）——MSDN 明确
# CREATE_NO_WINDOW 在与 DETACHED_PROCESS 同用时会被忽略；而 DETACHED 让 cmd
# 没有控制台，powershell/find 等控制台子进程会各自弹出新窗口（曾弹出黑框）。
# 进程一旦创建就独立于本进程存活，不需要 DETACHED 来「防父退出被带走」。
# CREATE_NO_WINDOW 等 Windows 专属常量在 Linux 的 subprocess 里不存在——
# 看护脚本本身也只在 Windows 冻结版运行（start_watchdog 调 cmd /c *.bat），
# 非 Windows 平台置 0，保证模块在 Linux/Docker 部署下可导入
_WATCHDOG_FLAGS = (
    subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
) if sys.platform == "win32" else 0
def write_restart_watchdog(app_dir: Path | str, pid: int) -> Path:
    """生成手动重启看护脚本并返回其路径（调用方负责 start_watchdog 启动）。

    与升级看护（write_watchdog）同思路但职责单一：不碰文件、不写结果标记，
    只等当前进程退出（最多 60s）→ cd 到安装目录 → 拉起当前 exe 本身。
    托盘版补 --tray 参数（与升级看护的 start "" "%TRAY%" --tray 一致）。
    脚本写进 %TEMP% 下的一次性目录而不是安装目录：装在 Program Files 时
    安装目录不可写（写入会 PermissionError），而重启看护本不需要落在那里。
    环境清洗依赖 start_watchdog 的 _clean_env，脚本里无需再剥 _PYI_*。
    """
    app_dir = Path(app_dir)
    exe = Path(sys.executable)
    args = f'"{exe}"' + (" --tray" if exe.name.lower() == "orcsy-tray.exe" else "")
    lines = [
        "@echo off",
        "setlocal",
        f"set PID={pid}",
        # 等旧进程退出（最多 ~60s）：失败即放弃（旧进程可能卡在退出清理上，
        # 此时贸然拉新会撞端口/双实例；用户可手动再启动）
        'powershell -NoProfile -Command "if (Get-Process -Id %PID% -ErrorAction '
        'SilentlyContinue) { try { Wait-Process -Id %PID% -Timeout 60 -ErrorAction '
        'Stop } catch { if (Get-Process -Id %PID% -ErrorAction '
        'SilentlyContinue) { exit 1 } } }"',
        "if errorlevel 1 exit /b 1",
        # 新进程工作目录与升级看护拉起时一致（安装目录），不留在 %TEMP%
        f'cd /d "{app_dir}"',
        f'start "" {args}',
        "exit /b 0",
    ]
    # 一次性子目录 + 独占创建：不可预测路径 + 不覆盖既有文件（同更新下载的
    # 本地 TOCTOU 防护思路；脚本内容只是拉起本机自己的 exe，无提权面）
    holder = Path(tempfile.mkdtemp(prefix="orcsy-restart-"))
    bat = holder / "orcsy-restart-watchdog.bat"
    bat.write_text("\r\n".join(lines), encoding="gbk")
    return bat
def _copier_bat(staging: Path, app_dir: Path, log: Path, marker: Path,
                pid: int, members: list[str]) -> str:
    """构建管理员复制脚本（.bat）：等旧进程退出后备份-复制-回滚-写标记。

    只写 ASCII 行（控制台代码页安全）；成员名来自 validate_package 白名单
    （纯文件名、无空格），for 列表安全。
    """
    member_list = " ".join(f'"{m}"' for m in members)
    lines = [
        "@echo off",
        "setlocal",
        f'set "STAGING={staging}"',
        f'set "APPDIR={app_dir}"',
        f'set "LOG={log}"',
        f'set "MARKER={marker}"',
        f"set PID={pid}",
        f"set MEMBERS={member_list}",
        # 时间戳统一 ASCII（理由同 _watchdog_bat：避免 GBK/UTF-8 混编乱码）
        'set "NOW="',
        'for /f "usebackq delims=" %%T in (`powershell -NoProfile -Command '
        '"(Get-Date).ToString(\'yyyy-MM-dd HH:mm:ss\')"`) do set "NOW=%%T"',
        'if not defined NOW set "NOW=%time%"',
        "set ERR=0",
        "rem ---- wait for the old process to exit (max ~60s) ----",
        'powershell -NoProfile -Command "if (Get-Process -Id %PID% -ErrorAction '
        'SilentlyContinue) { try { Wait-Process -Id %PID% -Timeout 60 -ErrorAction '
        'Stop } catch { if (Get-Process -Id %PID% -ErrorAction '
        'SilentlyContinue) { exit 1 } } }"',
        "if errorlevel 1 goto timeout",
        'echo [%NOW%] elevated copy started >> "%LOG%"',
        "rem ---- backup + copy each member ----",
        'for %%M in (%MEMBERS%) do call :copy_one "%%~M"',
        'if "%ERR%"=="1" goto copyfail',
        'del /f /q "%APPDIR%\\*.old" >nul 2>&1',
        'echo OK> "%MARKER%"',
        'echo [%NOW%] elevated copy completed >> "%LOG%"',
        "goto end",
        ":copy_one",
        'set "SRC=%STAGING%\\%~1"',
        'set "DST=%APPDIR%\\%~1"',
        'if not exist "%SRC%" goto :eof',
        'if exist "%DST%" move /y "%DST%" "%DST%.old" >nul',
        'copy /y "%SRC%" "%DST%" >nul',
        "if errorlevel 1 (",
        "  set ERR=1",
        '  echo [%NOW%] ERROR: copy failed for %~1 >> "%LOG%"',
        '  if exist "%DST%.old" move /y "%DST%.old" "%DST%" >nul',
        ")",
        "goto :eof",
        ":copyfail",
        "rem ---- full rollback: restore every .old backup ----",
        'for %%M in (%MEMBERS%) do if exist "%APPDIR%\\%%M.old" '
        'move /y "%APPDIR%\\%%M.old" "%APPDIR%\\%%M" >nul',
        'echo FAIL copy-failed> "%MARKER%"',
        'echo [%NOW%] ERROR: elevated copy rolled back >> "%LOG%"',
        "goto end",
        ":timeout",
        'echo FAIL old-process-lingering> "%MARKER%"',
        'echo [%NOW%] ERROR: old process did not exit within 60s >> "%LOG%"',
        "goto end",
        ":end",
        "exit /b 0",
    ]
    return "\r\n".join(lines)
def _watchdog_bat_elevated(app_dir: Path, log: Path, result: Path, tray: Path,
                           pid: int, marker: Path, install_id: str = "") -> str:
    """构建提权流程的看护脚本（普通权限）：等复制完成标记 → 写 result → 拉托盘。

    与零 UAC 版 _watchdog_bat 共享同一套 result/健康检查契约（结果标记先写、
    新进程消费即健康、出错才开日志），但没有 .old 清理与 app_dir swap flag
    ——那些都由管理员复制脚本在它自己的权限里完成了。
    """
    app_dir_s, log_s, result_s, tray_s, marker_s = (
        str(p) for p in (app_dir, log, result, tray, marker))
    lines = [
        "@echo off",
        "setlocal",
        # 与零 UAC 版同款：剥离 PyInstaller bootstrap 变量，防新 exe 误认
        # 自己是已解压子进程（详见 _watchdog_bat 内注释）
        'set "_PYI_APPLICATION_HOME_DIR="',
        'set "_PYI_PARENT_PROCESS_LEVEL="',
        'set "_PYI_ARCHIVE_FILE="',
        'set "_PYI_SPLASH_IPC="',
        'set "_MEIPASS="',
        'set "_MEIPASS2="',
        'set "PYINSTALLER_RESET_ENVIRONMENT=1"',
        f'set "APPDIR={app_dir_s}"',
        f'set "LOG={log_s}"',
        f'set "RESULT={result_s}"',
        f'set "TRAY={tray_s}"',
        f'set "MARKER={marker_s}"',
        f"set PID={pid}",
        f'set "IID={install_id}"',
        'set "NOW="',
        'for /f "usebackq delims=" %%T in (`powershell -NoProfile -Command '
        '"(Get-Date).ToString(\'yyyy-MM-dd HH:mm:ss\')"`) do set "NOW=%%T"',
        'if not defined NOW set "NOW=%time%"',
        "set ERR=0",
        "set REASON=ok",
        "rem ---- wait for the old process to exit (max ~60s) ----",
        'powershell -NoProfile -Command "if (Get-Process -Id %PID% -ErrorAction '
        'SilentlyContinue) { try { Wait-Process -Id %PID% -Timeout 60 -ErrorAction '
        'Stop } catch { if (Get-Process -Id %PID% -ErrorAction '
        'SilentlyContinue) { exit 1 } } }"',
        "if errorlevel 1 goto timeout",
        "rem ---- wait for the elevated copier marker (max ~120s) ----",
        "set /a W=0",
        ":waitmarker",
        'if exist "%MARKER%" goto marker',
        "ping -n 2 127.0.0.1 >nul",
        "set /a W+=1",
        "if %W% GEQ 60 goto markertimeout",
        "goto waitmarker",
        ":markertimeout",
        "set ERR=1",
        "set REASON=elevated-copy-timeout",
        'echo [%NOW%] ERROR: elevated copier marker missing after 120s >> "%LOG%"',
        "goto start_tray",
        ":marker",
        'findstr /b "OK" "%MARKER%" >nul',
        "if errorlevel 1 (",
        "  set ERR=1",
        "  set REASON=elevated-copy-failed",
        '  type "%MARKER%" >> "%LOG%"',
        '  echo [%NOW%] ERROR: elevated copier reported failure >> "%LOG%"',
        ")",
        'del /f /q "%MARKER%" >nul 2>&1',
        ":start_tray",
        'if not exist "%TRAY%" goto notray',
        "rem result marker is written BEFORE relaunch: the new process consumes it",
        "rem on startup, so a later write would race with that read",
        'if "%ERR%"=="0" goto write_ok',
        'echo {"ok": false, "reason": "%REASON%", "install_id": "%IID%"} > "%RESULT%"',
        "goto relaunch",
        ":write_ok",
        'echo {"ok": true, "install_id": "%IID%"} > "%RESULT%"',
        ":relaunch",
        'start "" "%TRAY%" --tray',
        "rem health = the new app consumed the result marker (proves it booted);",
        "rem a process stuck on an error dialog would fool a liveness probe",
        "set /a H=0",
        ":health",
        "ping -n 2 127.0.0.1 >nul",
        'if not exist "%RESULT%" goto running',
        "set /a H+=1",
        "if %H% GEQ 30 goto boot_failed",
        "goto health",
        ":boot_failed",
        "set ERR=1",
        "set REASON=tray-died-on-start",
        'echo {"ok": false, "reason": "tray-died-on-start", "install_id": "%IID%"} > "%RESULT%"',
        'echo [%NOW%] ERROR: new version never finished starting >> "%LOG%"',
        "goto finish",
        ":running",
        "goto finish",
        ":notray",
        "set ERR=1",
        "set REASON=tray-missing",
        'echo {"ok": false, "reason": "tray-missing", "install_id": "%IID%"} > "%RESULT%"',
        'echo [%NOW%] ERROR: "%TRAY%" not found, cannot restart >> "%LOG%"',
        "goto finish",
        ":timeout",
        "set ERR=1",
        "set REASON=old-process-lingering",
        'echo {"ok": false, "reason": "old-process-lingering", "install_id": "%IID%"} > "%RESULT%"',
        'echo [%NOW%] ERROR: old process did not exit within 60s >> "%LOG%"',
        "goto finish",
        ":finish",
        'if "%ERR%"=="0" goto done',
        'echo [%NOW%] ERROR: finished with errors, reason=%REASON% >> "%LOG%"',
        'start "" notepad "%LOG%"',
        ":done",
        "exit /b 0",
    ]
    return "\r\n".join(lines)


__all__ = [
    "_watchdog_bat",
    "write_watchdog",
    "_clean_env",
    "_WATCHDOG_FLAGS",
    "write_restart_watchdog",
    "_copier_bat",
    "_watchdog_bat_elevated",
    "_SWAP_FLAG_NAME",
]
