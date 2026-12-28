"""程序自更新自检（离线）：版本比较、Gitee Release 检查、更新包校验、
换名落位、看护脚本、结果标记、安装日志、配置往返。

运行：uv run python tests/test_updater.py
"""

from __future__ import annotations

import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "."))

from orcsy.config import load_config
from orcsy.updater import (
    _WATCHDOG_FLAGS,
    UpdateError,
    _clean_env,
    _copier_bat,
    _pick_update_asset,
    _watchdog_bat,
    _watchdog_bat_elevated,
    append_install_log,
    check_update,
    clear_update_result,
    configure_update_result_path,
    detect_installer_version,
    download_installer,
    fetch_expected_sha256,
    install_log_path,
    is_writable,
    parse_sha256_file,
    parse_version,
    prune_stale_download_dirs,
    read_install_log,
    read_update_result,
    result_message,
    run_local_install,
    stage_package,
    update_result_path,
    validate_package,
    version_newer,
    write_update_result,
)

AUTH: dict[str, str] = {}  # 假服务捕获的请求头（User-Agent / Authorization 断言用）


def check_parse_version() -> None:
    assert parse_version("V0.13.0") == (0, 13, 0)
    assert parse_version("v0.14") == (0, 14)
    assert parse_version("0.14.0.1") == (0, 14, 0, 1)
    assert parse_version("") == ()
    assert version_newer("0.14.0", "0.13.0")
    assert version_newer("V0.14", "0.13.9")   # 段数不齐按 0 补齐比较
    assert not version_newer("0.13.0", "0.13.0")
    assert not version_newer("0.12.9", "0.13.0")
    assert not version_newer("unknown", "0.13.0")  # 解析失败宁可不更
    print("版本解析与比较 ✅")


def check_pick_update_asset() -> None:
    """更新包按运行架构选择：arm64 不回退 x64，历史无后缀包视为 amd64。"""
    def a(name):
        return {"name": name, "browser_download_url": f"https://x/{name}"}

    both = [a("orcsy-update-0.15.0-windows-arm64.zip"),
            a("orcsy-update-0.15.0.zip")]
    assert _pick_update_asset(both, "V0.15.0", arch="arm64")["name"]         == "orcsy-update-0.15.0-windows-arm64.zip"
    assert _pick_update_asset(both, "V0.15.0", arch="amd64")["name"]         == "orcsy-update-0.15.0.zip"
    # 旧 Release 只有无后缀包：amd64 兼容，arm64 明确拒绝而不是装成仿真版
    legacy = [a("orcsy-update-0.15.0.zip")]
    assert _pick_update_asset(legacy, "V0.15.0", arch="amd64")["name"]         == "orcsy-update-0.15.0.zip"
    try:
        _pick_update_asset(legacy, "V0.15.0", arch="arm64")
        raise AssertionError("arm64 缺包应报错")
    except UpdateError as e:
        assert "ARM64" in str(e) and "windows-arm64" in str(e)
    # 完全没有任何 zip 附件
    try:
        _pick_update_asset([a("orcsy-setup-0.15.0.exe")], "V0.15.0", arch="amd64")
        raise AssertionError("缺 zip 应报错")
    except UpdateError as e:
        assert "zip" in str(e).lower()
    print("更新包架构选择（arm64/amd64/旧包兼容）✅")


def check_detect_installer() -> None:
    assert detect_installer_version("orcsy-setup-0.14.0.exe") == "0.14.0"
    assert detect_installer_version("orcsy-setup-0.14.0-windows-amd64.exe") == "0.14.0"
    assert detect_installer_version("orcsy-update-0.15.0.zip") == "0.15.0"
    assert detect_installer_version("orcsy-setup-0.14.exe") == "0.14"
    assert detect_installer_version("随便.exe") is None
    print("更新包文件名版本解析 ✅")


def _make_zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def check_validate_package() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-upd-pkg-"))
    try:
        good = _make_zip(tmp / "orcsy-update-0.15.0.zip", {
            "orcsy-web.exe": b"web", "orcsy-tray.exe": b"tray",
            "README.md": b"readme"})
        info = validate_package(good)
        assert info["version"] == "0.15.0", info
        assert set(info["members"]) == {"orcsy-web.exe", "orcsy-tray.exe", "README.md"}

        # 缺 exe
        missing = _make_zip(tmp / "orcsy-update-0.15.1.zip", {"orcsy-tray.exe": b"t"})
        try:
            validate_package(missing)
            raise AssertionError("缺 orcsy-web.exe 应报错")
        except UpdateError as e:
            assert "orcsy-web.exe" in str(e)

        # 白名单外成员
        bad = _make_zip(tmp / "orcsy-update-0.15.2.zip", {
            "orcsy-web.exe": b"w", "orcsy-tray.exe": b"t", "evil.bat": b"x"})
        try:
            validate_package(bad)
            raise AssertionError("白名单外文件应报错")
        except UpdateError as e:
            assert "evil.bat" in str(e)

        # zip-slip：带路径穿越的成员
        slip = tmp / "orcsy-update-0.15.3.zip"
        with zipfile.ZipFile(slip, "w") as zf:
            zf.writestr("../evil.exe", b"x")
            zf.writestr("orcsy-web.exe", b"w")
            zf.writestr("orcsy-tray.exe", b"t")
        try:
            validate_package(slip)
            raise AssertionError("zip-slip 成员应报错")
        except UpdateError as e:
            assert "非法路径" in str(e) or "evil" in str(e)

        # 非 zip / 损坏 zip / 不存在
        not_zip = tmp / "orcsy-update-0.15.4.zip"
        not_zip.write_bytes(b"this is not a zip")
        try:
            validate_package(not_zip)
            raise AssertionError("损坏 zip 应报错")
        except UpdateError as e:
            assert "zip" in str(e).lower()
        exe_only = tmp / "orcsy-setup-0.15.5.exe"
        exe_only.write_bytes(b"MZ")
        try:
            validate_package(exe_only)
            raise AssertionError("exe 不是更新包，应报错")
        except UpdateError as e:
            assert "zip" in str(e).lower()
        try:
            validate_package(tmp / "no-such.zip")
            raise AssertionError("不存在应报错")
        except UpdateError as e:
            assert "不存在" in str(e)
        print("validate_package（好包/缺exe/白名单/zip-slip/损坏/非zip）✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_stage_package() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-upd-stage-"))
    try:
        app = tmp / "app"
        app.mkdir()
        (app / "orcsy-web.exe").write_bytes(b"OLD-WEB")   # 假装是运行中的旧 exe
        (app / "orcsy-tray.exe").write_bytes(b"OLD-TRAY")
        (app / "README.md").write_bytes(b"OLD-README")
        pkg = _make_zip(tmp / "orcsy-update-0.15.0.zip", {
            "orcsy-web.exe": b"NEW-WEB", "orcsy-tray.exe": b"NEW-TRAY",
            "README.md": b"NEW-README"})
        log = tmp / "install.log"

        replaced = stage_package(pkg, app, log)
        assert set(replaced) == {"orcsy-web.exe", "orcsy-tray.exe", "README.md"}, replaced
        # 新文件落位、旧文件改名保留（看护等进程退出后清理）
        assert (app / "orcsy-web.exe").read_bytes() == b"NEW-WEB"
        assert (app / "orcsy-web.exe.old").read_bytes() == b"OLD-WEB"
        assert (app / "orcsy-tray.exe").read_bytes() == b"NEW-TRAY"
        assert (app / "orcsy-tray.exe.old").read_bytes() == b"OLD-TRAY"
        assert (app / "README.md.old").read_bytes() == b"OLD-README"
        # 暂存区清空、每步留痕
        assert not (app / ".orcsy-staging").exists()
        text = read_install_log(log)
        assert "改名 orcsy-web.exe" in text and "落位 orcsy-tray.exe" in text, text

        # 覆盖安装（同版本重装）：目标已存在 → 依旧换名落位
        stage_package(pkg, app, log)
        assert (app / "orcsy-web.exe").read_bytes() == b"NEW-WEB"
        assert (app / "orcsy-web.exe.old").read_bytes() == b"NEW-WEB"  # 上轮的新版成了 .old
        print("stage_package（换名落位/覆盖重装/日志留痕/暂存清理）✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_apply_gate() -> None:
    import orcsy.updater as U
    # 源码运行（非 frozen）：应用更新必须被门禁拦下并给出指引。
    # 门禁文案按平台分支（Windows 源码 = git pull 指引；Linux/Docker = 拉取新镜像），
    # 本测试断言 Windows 文案——非 Windows 平台临时打 win32 补丁（同文件既有模式）
    orig = (U.sys.platform, getattr(U.sys, "frozen", False), U.sys.executable)
    try:
        U.sys.platform = "win32"
        U.sys.frozen = False
        try:
            run_local_install(Path("orcsy-update-0.15.0.zip"), Path("D:/x"), Path("t.log"))
            raise AssertionError("非 frozen 应拒绝应用更新")
        except UpdateError as e:
            assert "git pull" in str(e)
        print("apply 门禁（源码运行给指引）✅")
    finally:
        (U.sys.platform, U.sys.frozen, U.sys.executable) = orig


def _assert_wait_exit_race_guard(cmd: str) -> None:
    """等旧进程退出不得把「刚检查完就退出」误判成 60s 超时。

    Wait-Process 在 Get-Process 与 Wait-Process 之间进程退出时会抛
    「Cannot find a process」；旧脚本 catch 直接 exit 1 → old-process-lingering，
    必须在 catch 里再查一次进程是否真的还在。
    """
    assert "Wait-Process -Id %PID% -Timeout 60 -ErrorAction " in cmd
    assert "} catch { if (Get-Process -Id %PID% -ErrorAction " in cmd
    assert 'SilentlyContinue) { exit 1 } } }"' in cmd
    assert "} catch { exit 1 } }" not in cmd


def check_watchdog_script() -> None:
    cmd = _watchdog_bat(Path("D:/x"), Path("C:/u/logs/install.log"),
                        Path("C:/t/orcsy-update-result.json"),
                        Path("D:/x/orcsy-tray.exe"), 4321, "abc123")
    _assert_wait_exit_race_guard(cmd)
    # 零 UAC：绝不出现提权动词
    assert "runas" not in cmd and "ShellExecute" not in cmd
    assert '\\"' not in cmd, f"引号被转义，cmd 会解析失败：{cmd}"
    # 时间戳纯 ASCII（%date% 在中文系统带「周一」，GBK 落盘与 UTF-8 行混编必乱码）
    assert "%date%" not in cmd and "[%NOW%]" in cmd and "Get-Date" in cmd
    assert "set PID=4321" in cmd and "Wait-Process" in cmd  # 按 PID 等旧进程退出
    assert "*.old" in cmd and "move /y" in cmd              # 清理 + 回滚残留
    # 脚本内剥 PyInstaller bootstrap 变量（防新 exe 误认「已解压子进程」）
    for var in ('set "_PYI_APPLICATION_HOME_DIR="', 'set "_PYI_PARENT_PROCESS_LEVEL="',
                'set "_PYI_ARCHIVE_FILE="', 'set "_MEIPASS="', 'set "_MEIPASS2="'):
        assert var in cmd, var
    assert 'set "PYINSTALLER_RESET_ENVIRONMENT=1"' in cmd
    # 结果标记必须在拉起程序之前写（新进程启动即消费，防竞态误报）
    launch_at = cmd.index('start "" "%TRAY%"')
    assert 'set "IID=abc123"' in cmd
    assert cmd.index('echo {"ok": true, "install_id": "%IID%"}') < launch_at
    assert cmd.index('echo {"ok": false, "reason": "%REASON%", "install_id": "%IID%"}') < launch_at
    # 健康检查 = 结果标记被新进程消费（进程存活会骗过卡死在错误框的 exe）
    assert 'if not exist "%RESULT%"' in cmd
    assert "tasklist" not in cmd and "find /I" not in cmd  # 控制台子进程会弹窗，弃用
    # 成功分支不打开日志；只有 ERR!=0 才 notepad（要求：无错误不打开日志）
    assert 'start "" notepad "%LOG%"' in cmd
    assert cmd.index('start "" notepad') > cmd.index(":finish")
    assert 'if "%ERR%"=="0" goto done' in cmd
    print("看护脚本（等旧进程/回滚/结果先行/启动判据/出错才开日志/零提权）✅")


def check_clean_env() -> None:
    import os as _os
    old = dict(_os.environ)
    try:
        _os.environ["_PYI_APPLICATION_HOME_DIR"] = r"C:\Temp\_MEI1"
        _os.environ["_PYI_PARENT_PROCESS_LEVEL"] = "PARENT"
        _os.environ["_PYI_ARCHIVE_FILE"] = r"S:\Orcsy\orcsy-tray.exe"
        _os.environ["_MEIPASS"] = r"C:\Temp\_MEI1"
        _os.environ["_MEIPASS2"] = r"C:\Temp\_MEI1"
        _os.environ["KEEP_ME"] = "keep"
        env = _clean_env()
        for var in ("_PYI_APPLICATION_HOME_DIR", "_PYI_PARENT_PROCESS_LEVEL",
                    "_PYI_ARCHIVE_FILE", "_MEIPASS", "_MEIPASS2"):
            assert var not in env, var
        assert env.get("PYINSTALLER_RESET_ENVIRONMENT") == "1"
        assert env.get("KEEP_ME") == "keep"
        # 进程创建标志：绝不与 DETACHED_PROCESS 同用（会让 CREATE_NO_WINDOW
        # 失效、控制台子进程弹窗）
        # DETACHED_PROCESS 是 Windows 专属常量，Linux 的 subprocess 没有
        detached = getattr(subprocess, "DETACHED_PROCESS", 0)
        assert not (_WATCHDOG_FLAGS & detached)
        # CREATE_NO_WINDOW 是 Windows 专属常量，Linux 的 subprocess 没有
        create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if sys.platform == "win32":
            assert _WATCHDOG_FLAGS & create_no_window
        else:
            assert _WATCHDOG_FLAGS == 0  # 非 Windows 平台看护标志恒为 0
        print("子进程环境剥离（_PYI_* 全家 + RESET_ENVIRONMENT + 无弹窗标志）✅")
    finally:
        _os.environ.clear()
        _os.environ.update(old)


def check_update_result_marker() -> None:
    td = Path(tempfile.mkdtemp(prefix="upd-marker-"))
    configure_update_result_path(td / "state" / "result.json")
    try:
        clear_update_result()
        assert read_update_result() is None
        write_update_result({"ok": False, "reason": "tray-missing"})
        res = read_update_result()
        assert res == {"ok": False, "reason": "tray-missing"}, res
        # 时效：新写的标记在窗口内可读；把 mtime 拨到窗口外（模拟历史残留，如
        # 手动安装包升级后的首次启动读到几天前的标记）→ 不再当作本次升级结果
        stale = time.time() - 31 * 60
        os.utime(update_result_path(), (stale, stale))
        assert read_update_result() is None, "过期残留不得弹窗"
        clear_update_result()
        assert read_update_result() is None
        # reason → 中文说明兜底
        assert "orcsy-tray" in result_message("tray-missing")
        assert "未知" in result_message("no-such-reason") or "no-such-reason" in result_message("no-such-reason")
        print("更新结果标记读写 + 时效过滤 + reason 中文映射 ✅")
    finally:
        clear_update_result()
        configure_update_result_path(None)
        shutil.rmtree(td, ignore_errors=True)


def check_install_log() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-upd-log-"))
    try:
        # install_log_path：无配置回退 %TEMP%；带配置锚定 <配置目录>/logs/install.log
        assert install_log_path(None).name == "orcsy-setup-install.log"

        class _Cfg:
            source_path = tmp / "config.yaml"
        log = install_log_path(_Cfg())
        assert log == tmp / "logs" / "install.log", log
        append_install_log(log, "第一步")
        append_install_log(log, "第二步：失败样例")
        tail = read_install_log(log, max_chars=1000)
        assert "第一步" in tail and "第二步" in tail
        # 新建日志带 UTF-8 BOM（Notepad/VS Code 据此识别，且全文仅一个 BOM）
        raw = log.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf") and raw.count(b"\xef\xbb\xbf") == 1
        # 混编码旧日志（GBK 的 bat 行 + UTF-8 的 Python 行）自愈：改名归档重开
        mixed = tmp / "logs" / "mixed.log"
        mixed.write_bytes(
            "[2026/11/02 周一 3:31:07.39] elevated copy started\r\n".encode("gbk")
            + "[2026-11-02 03:31:03] UTF-8 中文行\n".encode())
        append_install_log(mixed, "新行")
        legacy = tmp / "logs" / "mixed.log.legacy-gbk"
        assert legacy.is_file(), "混编码旧日志应改名归档"
        assert mixed.read_bytes().startswith(b"\xef\xbb\xbf")
        assert "新行" in read_install_log(mixed)
        # 纯 UTF-8 旧日志不误伤
        clean = tmp / "logs" / "clean.log"
        clean.write_text("[x] 中文旧行\n", encoding="utf-8")
        append_install_log(clean, "追加")
        assert clean.is_file()
        assert not (tmp / "logs" / "clean.log.legacy-gbk").exists()
        print("安装日志路径锚定 + 追加/读取 + BOM + 混编码自愈 ✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_check_update() -> None:
    RELEASE = {
        "tag_name": "V0.14.0",
        "body": "新增自更新",
        "assets": [
            {"name": "orcsy-setup-0.14.0.exe", "browser_download_url": "https://gitee.com/o/r/releases/download/V0.14.0/orcsy-setup-0.14.0.exe"},
            {"name": "orcsy-update-0.14.0.zip", "browser_download_url": "https://gitee.com/o/r/releases/download/V0.14.0/orcsy-update-0.14.0.zip"},
            {"name": "README.md", "browser_download_url": "https://gitee.com/o/r/releases/download/V0.14.0/README.md"},
        ],
    }

    class FakeGitee(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            AUTH["ua"] = self.headers.get("User-Agent") or ""
            body = json.dumps(RELEASE).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a): pass

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), FakeGitee)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        r = check_update({"repo": "https://gitee.com/o/r", "api_base": base, "token": ""},
                         current_version="0.13.0")
        assert r["has_update"] and r["latest"] == "V0.14.0", r
        assert AUTH["ua"].startswith("Orcsy/"), f"UA 应标识程序身份：{AUTH['ua']}"
        assert r["asset_name"] == "orcsy-update-0.14.0.zip"  # 只认 zip 更新包，不挑 exe
        assert r["download_url"].startswith("https://gitee.com/")
        # 已是最新
        r = check_update({"repo": "https://gitee.com/o/r", "api_base": base,},
                         current_version="0.14.0")
        assert not r["has_update"]
        # token 追加到下载地址（私有仓库）
        r = check_update({"repo": "https://gitee.com/o/r", "api_base": base, "token": "tk"}, "0.13.0")
        assert "access_token=tk" in r["download_url"]
        # 只有 exe 附件 → 明确提示缺 zip，不静默回退 UAC 路径
        RELEASE["assets"] = [{"name": "orcsy-setup-0.14.0.exe",
                              "browser_download_url": "https://gitee.com/x.exe"}]
        try:
            check_update({"repo": "https://gitee.com/o/r", "api_base": base}, "0.13.0")
            raise AssertionError("缺 zip 更新包应报错")
        except UpdateError as e:
            assert "zip" in str(e).lower()
        RELEASE["assets"] = [
            {"name": "orcsy-update-0.14.0.zip",
             "browser_download_url": "https://gitee.com/o/r/releases/download/V0.14.0/orcsy-update-0.14.0.zip"},
        ]
        # 404（无 Release）→ 明确报错
        class H404(FakeGitee):
            def do_GET(self):
                self.send_response(404)
                self.send_header("content-length", "0")
                self.end_headers()
        srv2 = _Srv(("127.0.0.1", 0), H404)
        threading.Thread(target=srv2.serve_forever, daemon=True).start()
        try:
            check_update({"repo": "https://gitee.com/o/r",
                          "api_base": f"http://127.0.0.1:{srv2.server_address[1]}"}, "0.13.0")
            raise AssertionError("404 应报错")
        except UpdateError as e:
            assert "Release" in str(e) or "404" in str(e)
        print("check_update（假 Gitee：命中/最新/只认 zip/缺 zip 报错/404）✅")
    finally:
        srv.shutdown()


def check_check_update_github() -> None:
    """GitHub 更新源：API 域名切换、Bearer 头鉴权、digest 哈希、无查询串 token。"""
    RELEASE = {
        "tag_name": "V0.15.0",
        "body": "GitHub Release",
        "assets": [
            {"name": "orcsy-update-0.15.0.zip",
             "browser_download_url": "https://github.com/o/r/releases/download/V0.15.0/orcsy-update-0.15.0.zip",
             "digest": "sha256:" + "ab" * 32},
            {"name": "orcsy-update-0.15.0.zip.sha256",
             "browser_download_url": "https://github.com/o/r/releases/download/V0.15.0/orcsy-update-0.15.0.zip.sha256"},
        ],
    }

    class FakeGitHub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            AUTH["gh_ua"] = self.headers.get("User-Agent") or ""
            AUTH["gh_auth"] = self.headers.get("Authorization") or ""
            AUTH["gh_accept"] = self.headers.get("Accept") or ""
            body = json.dumps(RELEASE).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a): pass

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), FakeGitHub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        # api_base 指向假服务器（真实 api.github.com 不可测）；token 走 Bearer 头
        r = check_update({"repo": "https://github.com/o/r", "api_base": base,
                          "token": "gh-tok"}, current_version="0.14.0")
        assert r["has_update"] and r["latest"] == "V0.15.0", r
        assert r["provider"] == "github", r
        assert AUTH["gh_auth"] == "Bearer gh-tok", AUTH["gh_auth"]
        assert "vnd.github+json" in AUTH["gh_accept"], AUTH["gh_accept"]
        assert AUTH["gh_ua"].startswith("Orcsy/"), AUTH["gh_ua"]
        # GitHub 不做 access_token 查询串拼接（Gitee 专属）
        assert "access_token" not in r["download_url"], r
        # API digest 字段直接采信为 sha256_value
        assert r["sha256_value"] == "ab" * 32, r
        # 下载鉴权头构建
        from orcsy.updater import download_auth_headers
        assert download_auth_headers(r, "gh-tok") == {"Authorization": "Bearer gh-tok"}
        assert download_auth_headers(r, "") == {}
        gitee_info = {"provider": "gitee"}
        assert download_auth_headers(gitee_info, "tk") == {}  # Gitee 走查询串
        # 匿名（无 token）也不带 Authorization 头
        r2 = check_update({"repo": "https://github.com/o/r", "api_base": base},
                          current_version="0.15.0")
        assert AUTH["gh_auth"] == "", AUTH["gh_auth"]
        assert not r2["has_update"]
        # Gitee URL 回归：不带 api_base 时仍按 Gitee v1 路径解析（origin 拼接）
        r3 = check_update({"repo": "https://gitee.com/o/r",
                           "api_base": base, "token": "tk"}, "0.13.0")
        assert r3["provider"] == "gitee" and r3["has_update"], r3
        assert "access_token=tk" in r3["download_url"], r3
        print("check_update GitHub（Bearer 头/digest/无查询串 token/Gitee 回归）✅")
    finally:
        srv.shutdown()


def check_config_roundtrip() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-upd-cfg-"))
    try:
        (tmp / "config.yaml").write_text(
            "llm:\n  api_key: sk-x\n"
            "update:\n"
            "  repo: https://gitee.com/o/r\n"
            "  token: tok-1\n"
            "  auto_check: false\n",
            encoding="utf-8")
        cfg = load_config(tmp / "config.yaml")
        assert cfg.update.repo == "https://gitee.com/o/r"
        assert cfg.update.token == "tok-1" and cfg.update.auto_check is False
        assert cfg.update.channel == "latest"  # 旧配置缺省 latest
        # 老配置没有 update 节（或 repo 留空）→ 回退官方默认源，零配置可检查更新
        from orcsy.config import DEFAULT_UPDATE_REPO
        bare = tmp / "bare.yaml"
        bare.write_text("llm:\n  api_key: sk-x\n", encoding="utf-8")
        assert load_config(bare, require_api_key=False).update.repo == DEFAULT_UPDATE_REPO
        empty = tmp / "empty.yaml"
        empty.write_text("llm:\n  api_key: sk-x\nupdate:\n  repo: \"\"\n", encoding="utf-8")
        assert load_config(empty, require_api_key=False).update.repo == DEFAULT_UPDATE_REPO
        stable = tmp / "stable.yaml"
        stable.write_text("llm:\n  api_key: sk-x\nupdate:\n  channel: stable\n",
                          encoding="utf-8")
        assert load_config(stable, require_api_key=False).update.channel == "stable"
        bad = tmp / "bad.yaml"
        bad.write_text("llm:\n  api_key: sk-x\nupdate:\n  channel: nightly\n",
                       encoding="utf-8")
        try:
            load_config(bad, require_api_key=False)
        except ValueError as e:
            assert "channel" in str(e)
        else:
            raise AssertionError("非法通道应加载期报错")
        print("config.yaml update 节读回（含通道校验/缺省 latest）✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_channel_selection() -> None:
    """latest=最高版本；stable=说明标注「发布通道：stable」的最高版本。"""
    def rel(tag, body="", assets=None):
        return {"tag_name": tag, "body": body,
                "assets": assets or [{"name": f"orcsy-update-{tag.lstrip('Vv')}.zip",
                                      "browser_download_url": f"https://gitee.com/o/r/{tag}.zip"}]}
    RELEASES = [
        rel("V0.16.0", "latest only"),
        rel("V0.15.0", "发布通道：stable"),
        rel("V0.14.0", "[stable] older"),
    ]

    class FakeList(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(RELEASES).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a): pass

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), FakeList)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        r = check_update({"repo": "https://gitee.com/o/r", "api_base": base,
                          "channel": "latest"}, "0.13.0")
        assert r["latest"] == "V0.16.0" and r["channel"] == "latest", r
        r = check_update({"repo": "https://gitee.com/o/r", "api_base": base,
                          "channel": "stable"}, "0.13.0")
        assert r["latest"] == "V0.15.0" and r["channel"] == "stable", r
        RELEASES[:] = [rel("V0.16.0", "latest only")]
        try:
            check_update({"repo": "https://gitee.com/o/r", "api_base": base,
                          "channel": "stable"}, "0.13.0")
            raise AssertionError("无 stable 标记应报错")
        except UpdateError as e:
            assert "stable" in str(e) and "发布通道" in str(e)
    finally:
        srv.shutdown()
    print("更新通道：latest 最高版本 / stable 标记选择 / 无标记报错 ✅")


# ---- 提权兜底（安装目录不可写，如 C:\Program Files\Orcsy） ----

def check_is_writable() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-upd-w-"))
    try:
        assert is_writable(tmp) is True          # 用户 temp 可写
        assert is_writable(tmp / "nope") is False  # 不存在路径：False 而非抛错
        assert not list(tmp.glob(".orcsy-write-probe-*")), "探针文件应即写即删"
        print("is_writable 探测（可写/不可写/探针清理）✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_copier_script() -> None:
    cmd = _copier_bat(Path("C:/u/temp/orcsy-elev-1/staging"),
                      Path("C:/Program Files/Orcsy"),
                      Path("C:/u/logs/install.log"),
                      Path("C:/u/temp/orcsy-elev-1/copy-done.txt"),
                      4321, ["orcsy-tray.exe", "orcsy-web.exe"])
    cmd.encode("ascii")  # 纯 ASCII：控制台代码页安全
    _assert_wait_exit_race_guard(cmd)
    assert "set PID=4321" in cmd and "Wait-Process" in cmd      # 等旧进程退出
    assert 'move /y "%DST%" "%DST%.old"' in cmd                 # 先备份
    assert 'copy /y "%SRC%" "%DST%"' in cmd                     # 再复制
    assert ":copyfail" in cmd and "%%M.old" in cmd              # 失败整体回滚
    assert 'echo OK> "%MARKER%"' in cmd                         # 成功标记
    assert "FAIL copy-failed" in cmd and "FAIL old-process-lingering" in cmd
    assert '"orcsy-tray.exe" "orcsy-web.exe"' in cmd            # 成员白名单进 for 列表
    assert "runas" not in cmd.lower().replace("-verb runas", "")  # 脚本自身不提权（由外部拉起）
    print("管理员复制脚本（等进程/备份/复制/整体回滚/纯文本标记/ASCII）✅")


def check_watchdog_elevated_script() -> None:
    cmd = _watchdog_bat_elevated(Path("C:/Program Files/Orcsy"),
                                 Path("C:/u/logs/install.log"),
                                 Path("C:/t/orcsy-update-result.json"),
                                 Path("C:/Program Files/Orcsy/orcsy-tray.exe"),
                                 4321, Path("C:/u/temp/orcsy-elev-1/copy-done.txt"),
                                 "abc123")
    cmd.encode("ascii")
    _assert_wait_exit_race_guard(cmd)
    # 提权看护脚本的日志时间戳也必须初始化（否则 [%NOW%] 为空显示 []）
    assert 'set "NOW="' in cmd and "Get-Date" in cmd
    # 看护自身绝不提权（UAC 只发生在拉起复制脚本那一次）
    assert "runas" not in cmd and "ShellExecute" not in cmd
    assert "set PID=4321" in cmd and "Wait-Process" in cmd      # 等旧进程退出
    assert ":waitmarker" in cmd and 'findstr /b "OK" "%MARKER%"' in cmd  # 轮询复制标记
    assert "elevated-copy-timeout" in cmd and "elevated-copy-failed" in cmd
    # 新程序以普通权限拉起（start 而非任何提权动词）
    assert 'start "" "%TRAY%" --tray' in cmd
    # 结果标记先写后拉（契约同零 UAC 版）
    launch_at = cmd.index('start "" "%TRAY%"')
    assert 'set "IID=abc123"' in cmd
    assert cmd.index('echo {"ok": true, "install_id": "%IID%"}') < launch_at
    assert cmd.index('echo {"ok": false, "reason": "%REASON%", "install_id": "%IID%"}') < launch_at
    # 健康检查 = result 被新进程消费；出错才开日志
    assert 'if not exist "%RESULT%"' in cmd
    assert cmd.index('start "" notepad') > cmd.index(":finish")
    # 没有 app_dir swap flag 与 .old 清理段（那些在复制脚本的管理员权限里做）
    assert ".orcsy-swapped" not in cmd
    # PyInstaller bootstrap 变量剥离（同零 UAC 版）
    assert 'set "PYINSTALLER_RESET_ENVIRONMENT=1"' in cmd
    assert 'set "_PYI_ARCHIVE_FILE="' in cmd
    print("提权版看护脚本（轮询标记/新 reason/结果先行/普通权限拉托盘/出错才开日志）✅")


def _mock_elevated_env(rc: int):
    """给 run_local_install 的提权分支搭 mock 环境；返回 (patch还原fn, 捕获dict)。"""
    from types import SimpleNamespace

    import orcsy.updater as U

    captured: dict = {"watchdog": [], "ps": []}
    orig = {k: getattr(U, k) for k in
            ("can_apply", "is_writable", "start_watchdog", "subprocess", "_auto_backup_config")}

    class FakeProc:
        def kill(self) -> None:
            captured.setdefault("killed", []).append(True)

    U.can_apply = lambda: True
    U.is_writable = lambda p: False  # 强制走提权分支
    # 升级前备份会逐个探测 ORCSY_DATA_DIR / %APPDATA%\Orcsy / /data 的真实配置：开发机上
    # 安装版就住在 %APPDATA%\Orcsy，不替换掉就会备份并加载正式实例的配置与凭据
    U._auto_backup_config = lambda log: None

    def fake_start_watchdog(bat):
        captured["watchdog"].append(Path(bat))
        return FakeProc()
    U.start_watchdog = fake_start_watchdog

    class FakeSubprocess:
        CREATE_NO_WINDOW = 0

        @staticmethod
        def run(cmd, **kw):
            captured["ps"].append((cmd, kw))
            return SimpleNamespace(returncode=rc, stderr=b"", stdout=b"")
    U.subprocess = FakeSubprocess

    def restore() -> None:
        for k, v in orig.items():
            setattr(U, k, v)
    return restore, captured


def check_elevated_install_flow() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-upd-elev-"))
    import os as _os
    work = Path(tempfile.gettempdir()) / f"orcsy-elev-{_os.getpid()}"
    try:
        pkg = _make_zip(tmp / "orcsy-update-0.17.0.zip", {
            "orcsy-web.exe": b"WEB", "orcsy-tray.exe": b"TRAY", "README.md": b"# r"})
        app_dir = tmp / "ProgramFiles" / "Orcsy"   # is_writable 已 mock，目录只需存在
        app_dir.mkdir(parents=True)
        logf = tmp / "install.log"
        clear_update_result()
        restore, cap = _mock_elevated_env(rc=0)   # UAC 批准
        try:
            out = run_local_install(pkg, app_dir, logf)
        finally:
            restore()
        assert out["elevated"] is True and out["version"] == "0.17.0", out
        assert sorted(out["replaced"]) == ["README.md", "orcsy-tray.exe", "orcsy-web.exe"]
        # 暂存区解压落地 + 两个脚本写到用户 temp（安装目录写不进去）
        assert (work / "staging" / "orcsy-web.exe").is_file()
        copier = work / "orcsy-elev-copy.bat"
        assert copier.is_file() and str(app_dir) in copier.read_text(encoding="gbk")
        # UAC 批准成功后才启动看护（顺序不能反：防看护 60s 误报）
        assert len(cap["watchdog"]) == 1 and cap["watchdog"][0].name == \
            "orcsy-elev-watchdog.bat"
        # powershell 提权命令：-Verb RunAs + 复制脚本路径
        ps_cmd, kw = cap["ps"][0]
        joined = " ".join(ps_cmd)
        assert "-Verb RunAs" in joined and "orcsy-elev-copy.bat" in joined
        assert ps_cmd[0] == "powershell" and "-NoProfile" in ps_cmd
        # 崩溃面包屑已写（进程退出前被杀 → 下次启动如实报中断）
        res = read_update_result()
        assert res and res.get("ok") is False and res.get("reason") == "install-interrupted"
        assert res.get("install_id"), res
        log_text = logf.read_text(encoding="utf-8")
        assert "提权安装" in log_text and "UAC 已批准" in log_text
        clear_update_result()
        print("提权安装流程（分流/暂存/脚本落地/UAC 后启动看护/面包屑/日志）✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


def check_uac_cancel_flow() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-upd-uac-"))
    import os as _os
    work = Path(tempfile.gettempdir()) / f"orcsy-elev-{_os.getpid()}"
    try:
        pkg = _make_zip(tmp / "orcsy-update-0.17.0.zip", {
            "orcsy-web.exe": b"WEB", "orcsy-tray.exe": b"TRAY"})
        app_dir = tmp / "Orcsy"
        app_dir.mkdir(parents=True)
        logf = tmp / "install.log"
        clear_update_result()
        restore, cap = _mock_elevated_env(rc=1)   # UAC 取消/被拒
        try:
            try:
                run_local_install(pkg, app_dir, logf)
                raise AssertionError("UAC 取消应抛 UpdateError")
            except UpdateError as e:
                assert "UAC" in str(e) and "继续运行" in str(e), e
        finally:
            restore()
        # 取消路径：看护绝不启动、temp 工作目录清干净、面包屑不残留
        assert cap["watchdog"] == [], "UAC 批准前不得启动看护"
        assert not work.exists(), "取消后应清理 temp 工作目录"
        assert read_update_result() is None, "取消后不应残留中断面包屑"
        assert "取消" in logf.read_text(encoding="utf-8")
        print("UAC 取消路径（如实报错/程序继续运行/痕迹清理/看护未启动）✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


def check_elevated_reasons() -> None:
    assert "提权" in result_message("elevated-copy-timeout")
    assert "回滚" in result_message("elevated-copy-failed")
    print("提权流程 reason 码转述 ✅")


# ---- sha256 完整性校验（安全审计 2026-11-04 M2） ----

class _ReleaseSrv(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _serve_release(release: dict) -> tuple[_ReleaseSrv, str]:
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(release).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a): pass

    srv = _ReleaseSrv(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def check_check_update_sha256() -> None:
    """Release 里同名 .sha256 附件 → sha256_url；asset.digest → sha256_value。"""
    zip_url = "https://gitee.com/o/r/releases/download/V0.19.0/orcsy-update-0.19.0.zip"
    release = {
        "tag_name": "V0.19.0",
        "assets": [
            {"name": "orcsy-update-0.19.0.zip", "browser_download_url": zip_url},
            {"name": "orcsy-update-0.19.0.zip.sha256",
             "browser_download_url": zip_url + ".sha256"},
        ],
    }
    srv, base = _serve_release(release)
    try:
        r = check_update({"repo": "https://gitee.com/o/r", "api_base": base}, "0.18.0")
        assert r["sha256_url"] == zip_url + ".sha256", r
        assert r["sha256_value"] == "", r
        # 私有仓库：token 同样追加到校验文件下载地址
        r = check_update({"repo": "https://gitee.com/o/r", "api_base": base,
                          "token": "tk"}, "0.18.0")
        assert "access_token=tk" in r["sha256_url"], r
        # GitHub 新版 API：asset.digest 直接给哈希值
        release["assets"] = [{
            "name": "orcsy-update-0.19.0.zip", "browser_download_url": zip_url,
            "digest": "sha256:" + "a" * 64,
        }]
        r = check_update({"repo": "https://gitee.com/o/r", "api_base": base}, "0.18.0")
        assert r["sha256_value"] == "a" * 64 and r["sha256_url"] == "", r
        # 都没有 → 两个键为空（上层据此拒绝在线更新）
        release["assets"] = [{"name": "orcsy-update-0.19.0.zip",
                              "browser_download_url": zip_url}]
        r = check_update({"repo": "https://gitee.com/o/r", "api_base": base}, "0.18.0")
        assert r["sha256_value"] == "" and r["sha256_url"] == "", r
        print("check_update sha256 来源（同名附件/digest/缺省为空 + token 透传）✅")
    finally:
        srv.shutdown()


def check_download_sha256_verify() -> None:
    """download_installer 校验：正确通过；篡改拒绝并删包；.sha256 解析。"""
    import hashlib

    payload = b"PK" + b"update-payload" * 500
    good_hash = hashlib.sha256(payload).hexdigest()
    sha_text = f"{good_hash}  orcsy-update-0.19.0.zip\n".encode()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = payload if self.path == "/pkg.zip" else sha_text
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a): pass

    srv = _ReleaseSrv(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    tmp = Path(tempfile.mkdtemp(prefix="orcsy-upd-sha-"))
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        # 正确哈希 → 通过
        dest = download_installer(f"{base}/pkg.zip", tmp, filename="ok.zip",
                                  expected_sha256=good_hash)
        assert dest.read_bytes() == payload
        # 篡改（期望哈希不符）→ 报错且不落盘
        try:
            download_installer(f"{base}/pkg.zip", tmp, filename="bad.zip",
                               expected_sha256="f" * 64)
            raise AssertionError("哈希不符应报错")
        except UpdateError as e:
            assert "sha256" in str(e) and "校验" in str(e), e
        assert not (tmp / "bad.zip").exists(), "哈希不符的包不能留在磁盘上"
        # .sha256 解析（sha256sum 标准格式）+ 下载解析
        sha_file = tmp / "x.zip.sha256"
        sha_file.write_text(f"{good_hash}  x.zip\n", encoding="ascii")
        assert parse_sha256_file(sha_file) == good_hash
        sha_file.write_text(good_hash.upper() + "\n", encoding="ascii")
        assert parse_sha256_file(sha_file) == good_hash  # 大小写归一
        sha_file.write_text("not-a-hash\n", encoding="ascii")
        try:
            parse_sha256_file(sha_file)
            raise AssertionError("非法校验文件应报错")
        except UpdateError as e:
            assert "无法识别" in str(e), e
        assert fetch_expected_sha256(f"{base}/pkg.zip.sha256", tmp) == good_hash
        print("download_installer 哈希校验（通过/篡改删包/.sha256 解析与下载）✅")
    finally:
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


def check_prune_stale_dirs() -> None:
    """在线更新残留临时目录：超龄清理、新鲜的保留。"""
    import os
    import time

    tmp_root = Path(tempfile.gettempdir())
    stale = tmp_root / f"orcsy-update-test-stale-{os.getpid()}"
    fresh = tmp_root / f"orcsy-update-test-fresh-{os.getpid()}"
    try:
        stale.mkdir()
        fresh.mkdir()
        old = time.time() - 2 * 86400
        os.utime(stale, (old, old))
        prune_stale_download_dirs()
        assert not stale.exists(), "超龄下载目录应清理"
        assert fresh.exists(), "1 天内的下载目录应保留"
        assert update_result_path().name == "orcsy-update-result.json"
        print("prune_stale_download_dirs（超龄清理/新鲜保留）✅")
    finally:
        shutil.rmtree(stale, ignore_errors=True)
        shutil.rmtree(fresh, ignore_errors=True)


def check_restart_watchdog() -> None:
    """手动重启看护：源码运行拒绝；frozen 时脚本落 %TEMP%、按 PID 等退出、
    cd 回安装目录再拉起（托盘版补 --tray）。

    背景 bug：脚本原本写进安装目录——用户装在 Program Files 时
    PermissionError，托盘回调被 pystray 静默吞掉，表现为「点了没反应」。
    """
    import tempfile

    import orcsy.updater as U

    # 源码运行（本测试即非 frozen）：拒绝并给指引
    try:
        U.plan_restart()
        raise AssertionError("非 frozen 应拒绝手动重启")
    except UpdateError as e:
        assert "重启" in str(e)

    orig = (U.sys.platform, getattr(U.sys, "frozen", False), U.sys.executable)
    try:
        U.sys.platform = "win32"
        U.sys.frozen = True
        with tempfile.TemporaryDirectory() as d:
            U.sys.executable = str(Path(d) / "orcsy-web.exe")
            bat, exe = U.plan_restart()
            assert exe == Path(U.sys.executable)
            # 脚本必须落在一次性 %TEMP% 目录（安装目录可能不可写）
            assert bat.parent.name.startswith("orcsy-restart-"), bat.parent
            assert bat.parent.parent == Path(tempfile.gettempdir())
            cmd = bat.read_text(encoding="gbk")
            _assert_wait_exit_race_guard(cmd)
            assert f"set PID={U.os.getpid()}" in cmd and "Wait-Process" in cmd
            assert f'cd /d "{d}"' in cmd            # 新进程工作目录 = 安装目录
            assert "orcsy-web.exe" in cmd.split("start", 1)[1]
            assert "--tray" not in cmd.split("start", 1)[1]

            U.sys.executable = str(Path(d) / "orcsy-tray.exe")
            bat, _ = U.plan_restart()
            assert "--tray" in bat.read_text(encoding="gbk").split("start", 1)[1]
    finally:
        (U.sys.platform, U.sys.frozen, U.sys.executable) = orig
    print("手动重启看护（%TEMP% 落盘/等退出/工作目录/托盘参数/源码拒绝）✅")


def check_update_apply_keeps_sha_state() -> None:
    """update_apply 重置 downloading 状态时不得清掉 check_update 存的校验信息。

    曾因 _set_update_state 整体替换快照：置 downloading 后 sha256_url/value
    被清空，Release 明明有 .sha256 附件却报「未提供 sha256 校验文件」。
    """
    from orcsy.config import AppConfig, LLMConfig, UpdateConfig, WebConfig
    from orcsy.runtime.scheduler import Scheduler
    from orcsy.web import AppState

    tmp = Path(tempfile.mkdtemp(prefix="upd-sha-"))
    try:
        cfg = AppConfig(
            llm=LLMConfig(api_key="", base_url="http://localhost:9", model="m"),
            update=UpdateConfig(auto_check=False),
            web=WebConfig(host="127.0.0.1", auth_password=""),
            source_path=tmp / "config.yaml",
        )
        state = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "orcsy.log"))
        # 模拟 check_update 成功后的状态（真数据来自 Gitee API）
        state._set_update_state({
            "phase": "available", "latest": "V9.9.9",
            "asset_name": "orcsy-update-9.9.9.zip",
            "download_url": "https://example.com/x.zip",
            "sha256_url": "https://example.com/x.zip.sha256",
            "sha256_value": "a" * 64,
        })
        # 直接复刻 update_apply 开头对状态的消费路径：置 downloading 后
        # 校验信息必须仍可取到（修复前这里拿到的全是空串）
        snap = dict(state.update_state)
        expected = str(snap.get("sha256_value") or "")
        sha_url = str(snap.get("sha256_url") or "")
        name = snap.get("asset_name") or "orcsy-update-download.zip"
        state._set_update_state({"phase": "downloading", "percent": 0,
                                 "asset_name": name,
                                 "sha256_url": sha_url,
                                 "sha256_value": expected})
        assert state.update_state.get("sha256_value") == "a" * 64, state.update_state
        assert state.update_state.get("sha256_url") == "https://example.com/x.zip.sha256"
        print("update_apply 状态保留（sha256_value/url 不被重置清空）✅")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_install_worker_unexpected_error() -> None:
    """安装线程遇非预期异常（NameError 等）不得静默——必须落日志 + 翻 error 态。

    回归背景（0.31.0 现场故障）：0.30.0 的 updater._auto_backup_config 引用
    未导入的 _Path，每次手动升级都在安装线程抛 NameError；worker 只捕获
    UpdateError，异常无声杀死线程——无结果标记、无错误提示、前端挂单版本
    永不回归，看板遮罩永久卡「应用正常升级中」。修复后统一兜底。
    """
    import orcsy.updater as U
    from orcsy.config import AppConfig, LLMConfig, UpdateConfig, WebConfig
    from orcsy.runtime.scheduler import Scheduler
    from orcsy.web import AppState

    tmp = Path(tempfile.mkdtemp(prefix="upd-worker-"))
    try:
        cfg = AppConfig(
            llm=LLMConfig(api_key="", base_url="http://localhost:9", model="m"),
            update=UpdateConfig(auto_check=False),
            web=WebConfig(host="127.0.0.1", auth_password=""),
            source_path=tmp / "config.yaml",
        )
        state = AppState(cfg, Scheduler(cfg), log_path=str(tmp / "orcsy.log"))
        pkg = tmp / "orcsy-update-0.99.0.zip"
        pkg.write_bytes(b"x")  # 内容不校验：run_local_install 被 mock，不读包

        orig = U.run_local_install
        try:
            # 复刻现场故障：非 UpdateError 的编程错误（未导入符号等）
            def _boom(*a, **kw):
                raise NameError("name '_Path' is not defined")
            U.run_local_install = _boom
            state._install_worker(pkg)  # 不应抛出、不应调用 _exit_for_restart
        finally:
            U.run_local_install = orig

        st = state.update_state
        assert st.get("phase") == "error", st
        assert "非预期异常" in str(st.get("message", "")), st
        log_tail = U.read_install_log(state.install_log)
        assert "NameError" in log_tail and "Traceback" in log_tail, log_tail
        assert U.update_result_path().exists(), "失败面包屑必须落盘供重启后消费"
        assert str(tmp) in str(U.update_result_path()), \
            "结果标记必须绑定当前实例配置目录，不能写共享 %TEMP%"
        res = U.read_update_result()
        assert res is not None and res.get("ok") is False, res
        print("安装线程非预期异常兜底（落日志+error 态+失败标记）✅")
    finally:
        U.clear_update_result()  # 不得把测试失败标记留给真实安装版消费
        U.configure_update_result_path(None)
        shutil.rmtree(tmp, ignore_errors=True)


def check_isolated_result_marker() -> None:
    """结果标记只认配置目录 + 本次 install intent；不碰共享 %TEMP% 旧文件。"""
    import orcsy.updater as U
    from orcsy.config import AppConfig, LLMConfig, UpdateConfig, WebConfig
    from orcsy.runtime.scheduler import Scheduler
    from orcsy.web import AppState

    tmp = Path(tempfile.mkdtemp(prefix="upd-marker-"))
    old_open = U.open_install_log
    old_can_apply = U.can_apply
    U.open_install_log = lambda _p: None
    U.can_apply = lambda: True
    try:
        cfg = AppConfig(
            llm=LLMConfig(api_key="", base_url="http://localhost:9", model="m"),
            update=UpdateConfig(auto_check=False),
            web=WebConfig(host="127.0.0.1", auth_password=""),
            source_path=tmp / "config.yaml")
        (tmp / "logs").mkdir(parents=True, exist_ok=True)
        (tmp / "logs" / "install.log").write_text("== install ==\n", encoding="utf-8")
        U.configure_update_result_path(tmp / "state" / "orcsy-update-result.json")
        # 无 intent 的标记（旧格式/测试残留）只清理、不弹窗
        U.write_update_result({"ok": False, "reason": "install-unexpected-error"})
        old_format = AppState(cfg, Scheduler(cfg))
        assert old_format.update_result is None, old_format.update_result
        assert not U.update_result_path().exists()
        # 只有同一次安装的 intent + 相同 ID + 相同 app_dir 才会被消费
        intent = U.begin_update_attempt(
            Path(sys.executable).parent, tmp / "logs" / "install.log", "0.99.0")
        U.write_update_result({"ok": False, "reason": "tray-missing",
                               "install_id": intent["install_id"]})
        accepted = AppState(cfg, Scheduler(cfg))
        assert accepted.update_result is not None, accepted.update_result
        assert not U.update_intent_path().exists()
        assert not U.update_result_path().exists()
        # ID 不一致同样忽略并清理
        intent = U.begin_update_attempt(
            Path(sys.executable).parent, tmp / "logs" / "install.log", "0.99.0")
        U.write_update_result({"ok": False, "reason": "tray-missing",
                               "install_id": "wrong-id"})
        rejected = AppState(cfg, Scheduler(cfg))
        assert rejected.update_result is None, rejected.update_result
        assert not U.update_intent_path().exists()
        assert not U.update_result_path().exists()
        U.configure_update_result_path(None)
        assert U.update_result_path() != (
            Path(tempfile.gettempdir()) / "orcsy-update-result.json")
        print("结果标记按配置目录+intent+ID 隔离；旧共享文件不再参与 ✅")
    finally:
        U.open_install_log = old_open
        U.can_apply = old_can_apply
        U.clear_update_intent()
        U.clear_update_result()
        U.configure_update_result_path(None)
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    check_parse_version()
    check_pick_update_asset()
    check_detect_installer()
    check_validate_package()
    check_stage_package()
    check_apply_gate()
    check_watchdog_script()
    check_restart_watchdog()
    check_clean_env()
    check_update_result_marker()
    check_install_log()
    check_check_update()
    check_check_update_github()
    check_channel_selection()
    check_config_roundtrip()
    check_is_writable()
    check_copier_script()
    check_watchdog_elevated_script()
    check_elevated_install_flow()
    check_uac_cancel_flow()
    check_elevated_reasons()
    check_check_update_sha256()
    check_download_sha256_verify()
    check_update_apply_keeps_sha_state()
    check_prune_stale_dirs()
    check_install_worker_unexpected_error()
    check_isolated_result_marker()
    print("\n全部断言通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
