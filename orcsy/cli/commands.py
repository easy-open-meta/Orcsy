"""CLI 子命令实现（init/run/validate/web/backup/restore/archive/eval/reset-password/harness-adapter；从 orcsy/__main__.py 拆出）。"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from orcsy.cli.config import default_data_dir, find_config
from orcsy.cli.defaults import CONFIG_EXAMPLE, CONFIG_NAME
from orcsy.runtime.templates import TEMPLATES_DIR


def _write_templates(target_root: Path) -> None:
    """把内置模板复制到目标位置（不覆盖已有文件）。"""
    for src in TEMPLATES_DIR.rglob("*"):
        if src.is_dir():
            continue
        rel = src.relative_to(TEMPLATES_DIR)
        dst = target_root / rel
        if dst.exists():
            print(f"  跳过（已存在）：{dst}")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)
        print(f"  已生成：{dst}")
def cmd_init(args: argparse.Namespace) -> int:
    root = Path(args.dir).resolve() if args.dir else default_data_dir()
    root.mkdir(parents=True, exist_ok=True)
    print(f"初始化 orcsy 目录：{root}")

    config_path = root / CONFIG_NAME
    profile = str(getattr(args, "profile", "") or "").strip()
    if profile and getattr(args, "no_config", False):
        print("  --profile 与 --no-config 不能同时使用（--no-config 不生成 config.yaml）")
        return 1
    if getattr(args, "no_config", False):
        # 安装器「初始化示例任务」走这里：只落模板；config 由应用首次启动自动生成
        print("  跳过 config.yaml（应用首次启动时会在默认数据目录自动生成）")
    elif config_path.exists():
        print(f"  跳过（已存在）：{config_path}")
    elif profile:
        # 按场景预设生成标准 config.yaml（字段仍为常规配置，无额外版本/私有段）
        from orcsy.config import load_config, save_config
        from orcsy.config.profiles import apply_profile, describe_profile

        config_path.write_text(CONFIG_EXAMPLE, encoding="utf-8")
        try:
            cfg = load_config(config_path, require_api_key=False)
            cfg.source_path = config_path
            save_config(apply_profile(cfg, profile))
        except ValueError as e:
            config_path.unlink(missing_ok=True)
            print(f"配置预设无效：{e}")
            return 1
        spec = describe_profile(profile)
        print(f"  已生成：{config_path}（预设：{spec['name']} — {spec['title']}）")
    else:
        config_path.write_text(CONFIG_EXAMPLE, encoding="utf-8")
        print(f"  已生成：{config_path}")
        print("  提示：可用 --profile personal_fast|intranet_trusted|strict_team 生成场景预设配置")

    # 任务/指引模板落到数据目录作参考样本（不覆盖已有），往项目 tasks/ 里复制即可用
    _write_templates(root)

    print("\n接着把 config.yaml 里 llm.api_key 改成你的真实密钥，")
    print("并把 projects 指向你的项目。每个受管项目内需要：")
    print(f"  - <项目>/AGENT.md      开发指引（示例：{root / 'AGENT.md'}）")
    print(f"  - <项目>/tasks/*.md    任务清单（示例：{root / 'tasks'}）")
    return 0
def cmd_validate(args: argparse.Namespace) -> int:
    from orcsy.config import load_config
    from orcsy.tasks.model import scan_tasks

    config_path = find_config(args.config)
    try:
        config = load_config(config_path)
    except (FileNotFoundError, ValueError) as e:
        print(f"配置无效：{e}")
        return 1

    print(f"配置有效：{config_path}")
    print(f"  模型：{config.llm.provider} {config.llm.model} @ {config.llm.base_url}")
    print(f"  调度：间隔 {config.scheduler.interval_seconds}s，并行 {config.scheduler.max_parallel_agents}")

    problems = 0
    for p in config.projects:
        print(f"\n项目 [{p.name}] {p.path} {'(已禁用)' if not p.enabled else ''}")
        if not p.path.is_dir():
            print("  [错误] 项目目录不存在")
            problems += 1
            continue
        guide = p.path / p.guide_file
        if not guide.exists():
            print(f"  [警告] 缺少开发指引 {guide}（将使用默认指引）")
        tasks_dir = p.path / p.tasks_dir
        if not tasks_dir.is_dir():
            print(f"  [警告] 任务目录不存在：{tasks_dir}")
        else:
            open_tasks, errors = scan_tasks(tasks_dir)
            print(f"  open 任务 {len(open_tasks)} 个："
                  + (", ".join(f"{t.id}(P{t.rank})" for t in open_tasks[:10]) or "无"))
            for e in errors:
                print(f"  [警告] 任务文件问题 {e.id}：{e.error}")
    print()
    if problems:
        print(f"发现 {problems} 个错误")
        return 1
    print("校验通过")
    return 0
def cmd_runner(args: argparse.Namespace) -> int:
    """命令执行 Runner 服务（Docker 独立容器；不读取 /data 配置）。"""
    from orcsy.runtime.runner import serve

    tcp = None
    if getattr(args, "tcp", ""):
        host, sep, port = str(args.tcp).rpartition(":")
        if not sep or not host or not port.isdigit():
            print(f"--tcp 格式应为 HOST:PORT：{args.tcp}")
            return 1
        tcp = (host, int(port))
    socket_path = str(getattr(args, "socket", "") or "").strip()
    if not socket_path and tcp is None:
        print("必须提供 --socket 或 --tcp")
        return 1
    try:
        serve(socket_path=socket_path or None, tcp=tcp,
              root=getattr(args, "root", "/projects"))
    except KeyboardInterrupt:
        pass
    except Exception as e:  # noqa: BLE001 — CLI 顶层给出可读错误
        print(f"Runner 启动失败：{e}")
        return 1
    return 0
def cmd_run(args: argparse.Namespace) -> int:
    from orcsy.config import load_config
    from orcsy.runtime.logging_setup import anchored_log_path, rotate_and_cleanup, setup_logging
    from orcsy.runtime.scheduler import Scheduler

    config_path = find_config(args.config)
    try:
        config = load_config(config_path)
    except (FileNotFoundError, ValueError) as e:
        _config_fatal(e)
        return 1
    if config.scheduler.run_once or args.once:
        config.scheduler.run_once = True

    log_file = anchored_log_path(config)
    rotate_msg = rotate_and_cleanup(log_file, config.logging.retention_days,
                                config.logging.max_total_mb)
    if rotate_msg:
        print(f"日志维护：{rotate_msg}", file=sys.stderr, flush=True)
    setup_logging(config.logging.level, str(log_file))
    from orcsy.config import save_config
    from orcsy.runtime.lsp import configure_lsp
    from orcsy.runtime.runner import configure_from_env
    from orcsy.security.secret_store import migrate_config_secrets
    configure_from_env()
    configure_lsp(config.lsp)
    if migrate_config_secrets(config):
        try:
            save_config(config)
        except Exception as e:  # noqa: BLE001 — 迁移写盘失败不阻断启动
            print(f"警告：凭据迁移已写入 SecretStore，但 config.yaml 保存失败：{e}")
    scheduler = Scheduler(config)

    import atexit
    atexit.register(scheduler.stop)

    if config.scheduler.run_once:
        scheduler.run_cycle()
        return 0
    scheduler.run_forever()
    return 0
def _config_fatal(err: Exception) -> None:
    """配置加载失败的统一出口：控制台打印；冻结环境（托盘无控制台）弹消息框。"""
    msg = f"Orcsy 无法加载配置：\n\n{err}"
    print(msg, file=sys.stderr)
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, msg, "Orcsy 启动失败", 0x10)  # MB_ICONERROR
        except OSError:
            pass
def _display_url(host: str, port: int) -> str:
    """把绑定地址换算成「可打开」的访问 URL（浏览器自动打开/控制台展示用）。

    0.0.0.0 / :: 是「绑定所有网卡」的监听通配符，不是可访问地址——浏览器直接
    访问会报 ERR_ADDRESS_INVALID。绑全零时展示局域网 IP（缺省回环兜底）；
    绑回环时展示标准 127.0.0.1；绑具体地址原样展示。"""
    if host in ("0.0.0.0", "::"):
        from orcsy.web import lan_ipv4_addresses

        ips = lan_ipv4_addresses()
        return f"http://{ips[0] if ips else '127.0.0.1'}:{port}"
    if host.startswith("127.") or host in ("::1", "localhost"):
        return f"http://127.0.0.1:{port}"
    return f"http://{host}:{port}"
def _probe_orcsy_instance(host: str, port: int, timeout: float = 1.0) -> bool:
    """探测 host:port 上是否已有 Orcsy 看板在监听。

    用免登录的 /api/auth（而不是 /api/state）：开启登录密码后 /api/state
    会返回 401，曾被误判成「端口被其它程序占用」，随后自动换端口再起一个
    隐藏实例——两个实例同时扫描/执行同一批任务。这里只认 Orcsy 自己返回
    的 JSON 结构，旧版本没有 app 字段也能兼容。
    """
    import json
    import time
    import urllib.request

    probe_host = host
    if host in ("0.0.0.0", ""):
        probe_host = "127.0.0.1"
    elif host == "::":
        probe_host = "::1"
    elif host == "localhost":
        probe_host = "127.0.0.1"
    url_host = f"[{probe_host}]" if ":" in probe_host else probe_host
    url = f"http://{url_host}:{port}/api/auth"
    data = None
    # 回环探测偶发 RST/端口复用抖动：多试几次，避免误判后另起隐藏实例。
    # Connection: close 让探测连接用完即断，不占 keep-alive 线程。
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"Connection": "close"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if r.status != 200:
                    return False
                data = json.loads(r.read(8192).decode("utf-8"))
            break
        except Exception:  # noqa: BLE001 — 不是 Orcsy / 连不上都按「没有」处理
            if attempt < 3:
                time.sleep(0.15)
                continue
            return False
    if not isinstance(data, dict):
        return False
    return (data.get("ok") is True
            and isinstance(data.get("enabled"), bool)
            and isinstance(data.get("authed"), bool))
def _print_mobile_access_hint(config, host: str, port: int) -> None:
    """移动端远程访问启动提示：局域网地址清单 + 手机扫码二维码（stderr）。

    绑定 0.0.0.0/:: 时枚举非回环局域网 IPv4 并打印二维码（segno 可用时）；
    绑定回环时给一条「如何开放手机访问」的指引。二维码/枚举失败静默跳过，
    不影响启动。
    """
    try:
        from orcsy.web import lan_ipv4_addresses

        if host not in ("0.0.0.0", "::"):
            if host.startswith(("127.", "::1")):
                print("提示：当前仅监听本机回环地址，手机无法访问；"
                      "如需手机远程访问，把 config.yaml 的 web.host 改为 0.0.0.0"
                      "（并确保已设置 web.auth_password）。",
                      file=sys.stderr, flush=True)
            return
        ips = lan_ipv4_addresses()
        if not ips:
            return
        print("手机远程访问（同一局域网 Wi-Fi）：", file=sys.stderr, flush=True)
        primary = f"http://{ips[0]}:{port}"
        for ip in ips:
            print(f"  http://{ip}:{port}", file=sys.stderr, flush=True)
        if config.web.public_url:
            primary = config.web.public_url
            print(f"  配置的公网地址：{primary}", file=sys.stderr, flush=True)
        # 终端二维码（segno 缺失/失败静默跳过；URL 清单已足够指导连接）
        import io

        import segno

        buf = io.StringIO()
        segno.make(primary, error="m").save(buf, kind="ans", border=1)
        print(buf.getvalue(), file=sys.stderr, flush=True)
        print("（手机相机/浏览器扫码直达看板）", file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 — 提示失败不影响启动
        pass
def cmd_web(args: argparse.Namespace) -> int:
    import socket
    import threading
    import webbrowser

    from orcsy.config import load_config, validate_web_security
    from orcsy.runtime.logging_setup import anchored_log_path, rotate_and_cleanup, setup_logging
    from orcsy.runtime.scheduler import Scheduler
    from orcsy.web import AppState, _load_page, make_server

    # 安装器辅助：只写自启注册表后退出（不启服务）
    if getattr(args, "tray_autostart_on", False):
        from orcsy.app.autostart import enable

        enable()
        return 0

    config_path = find_config(args.config)
    # Web 模式允许暂无 api_key：先把看板跑起来，模型参数可后配
    try:
        config = load_config(config_path, require_api_key=False)
    except (FileNotFoundError, ValueError) as e:
        _config_fatal(e)
        return 1

    from orcsy.config import save_config
    from orcsy.runtime.lsp import configure_lsp
    from orcsy.security.secret_store import migrate_config_secrets
    configure_lsp(config.lsp)
    if migrate_config_secrets(config):
        try:
            save_config(config)
        except Exception as e:  # noqa: BLE001 — 迁移写盘失败不阻断启动
            print(f"警告：凭据迁移已写入 SecretStore，但 config.yaml 保存失败：{e}")

    # 端口/地址：命令行 > 配置文件；端口冲突时自动换一个空闲端口
    host = args.host or config.web.host
    port = args.port if args.port is not None else config.web.port
    if not (0 < port < 65536):
        print(f"端口号不合法：{port}（应为 1~65535）")
        return 1

    def port_free(h: str, p: int) -> bool:
        # 不设 SO_REUSEADDR：Windows 上它允许绑到正在监听的端口，探测会失真
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((h, p))
                return True
            except OSError:
                return False

    fallback_notice = ""
    if not port_free(host, port):
        # 端口被占：可能是已有的本系统实例，探测一下。必须用免登录端点，
        # 否则开了登录密码的实例会被误判成「别的程序」并另起隐藏端口。
        existing = _probe_orcsy_instance(host, port)
        if existing:
            base = _display_url(host, port)
            print(f"检测到已有 Orcsy 实例在运行：{base}")
            if args.port:
                print("该端口已被这个实例占用，请换一个端口再启动另一个实例。")
            else:
                print("本次启动已取消，避免两个实例同时扫描/执行同一批任务；"
                      "如需另起实例，请用 --port 指定其它端口。")
            # 托盘快捷方式被双击两次时，顺手打开已在运行的看板
            if getattr(args, "tray", False):
                try:
                    import webbrowser
                    webbrowser.open(base)
                except Exception:  # noqa: BLE001
                    pass
            return 0
        if args.port:
            print(f"端口 {port} 被其它程序占用，无法使用。")
            print(f"请换一个端口（如 orcsy web --port {port + 1}），"
                  f"或结束占用该端口的程序。")
            return 1
        # 配置文件里的端口被占且不是本系统：自动挑一个空闲端口
        import random
        for _ in range(20):
            candidate = random.randint(20000, 60000)
            if port_free(host, candidate):
                fallback_notice = (
                    f"提示：配置的端口 {port} 已被占用，本次改用空闲端口 {candidate}；"
                    f"想固定端口可改 config.yaml 的 web.port 或启动时加 --port。"
                )
                print(fallback_notice)
                port = candidate
                break
        else:
            print(f"端口 {port} 被占用，且自动寻找空闲端口失败，请手动指定 --port。")
            return 1

    # CLI --host 覆盖绕过了配置文件加载期的 bind 守卫，必须单独再验一次（M1）
    try:
        validate_web_security(host, config.web.auth_password, context="命令行")
    except ValueError as e:
        print(str(e))
        return 1
    config.web.host, config.web.port = host, port
    # 相对日志路径锚定到配置文件所在目录：工作目录可能在 Program Files（不可写）
    log_file = anchored_log_path(config)
    # 启动即做一次日志归档/清理（此刻文件尚未打开，改名无阻）
    rotate_msg = rotate_and_cleanup(log_file, config.logging.retention_days,
                                config.logging.max_total_mb)
    if rotate_msg:
        print(f"日志维护：{rotate_msg}", file=sys.stderr, flush=True)
    setup_logging(config.logging.level, str(log_file))

    # 启动清理：清理系统临时目录遗留的历史调试浏览器 profile 目录
    try:
        import glob
        import tempfile
        for legacy_profile in glob.glob(str(Path(tempfile.gettempdir()) / "orcsy-browser-profile-*")):
            shutil.rmtree(legacy_profile, ignore_errors=True)
    except Exception:
        pass

    from orcsy.config import save_config
    from orcsy.runtime.lsp import configure_lsp
    from orcsy.runtime.runner import configure_from_env
    from orcsy.security.secret_store import migrate_config_secrets
    configure_from_env()
    configure_lsp(config.lsp)
    if migrate_config_secrets(config):
        try:
            save_config(config)
        except Exception as e:  # noqa: BLE001 — 迁移写盘失败不阻断启动
            print(f"警告：凭据迁移已写入 SecretStore，但 config.yaml 保存失败：{e}")
    scheduler = Scheduler(config)
    state = AppState(config, scheduler, log_path=str(log_file))
    _load_page()  # 启动即缓存看板页面（冻结环境下 _MEI 文件可能稍后不可读）
    server = make_server(state, host, port)
    # 展示/自动打开用的 URL 必须是可访问地址：0.0.0.0 是监听通配符，
    # 浏览器直接访问会 ERR_ADDRESS_INVALID（绑定地址本身单独打印）
    url = _display_url(host, port)

    log = __import__("logging").getLogger("orcsy.web")
    log.info("看板服务启动：%s（绑定 %s:%s，配置：%s）", url, host, port, config_path)
    # 提示信息同时打到 stderr，避免被 logging 配置吞掉或缓冲
    bind_note = f"（绑定 {host}:{port}）" if host not in ("0.0.0.0", "::") else "（绑定全部网卡）"
    print(f"Orcsy 看板已启动：{url} {bind_note}（Ctrl+C 或右键托盘图标退出）",
          file=sys.stderr, flush=True)
    if fallback_notice:
        print(fallback_notice, file=sys.stderr, flush=True)
    print(f"配置文件：{config_path}", file=sys.stderr, flush=True)
    # 移动端远程访问：绑定全零地址（对外服务）时枚举局域网 IP 并打印手机连接
    # 二维码；绑定回环时提示如何开放局域网访问
    _print_mobile_access_hint(config, host, port)
    if not config.llm.api_key:
        print("提示：config.yaml 中 llm.api_key 尚未配置，Agent 执行任务前请先填写。",
              file=sys.stderr, flush=True)

    # 调度循环：run_once 配置优先，否则按间隔持续跑
    if config.scheduler.run_once or args.no_sched:
        pass  # 只由看板按钮手动触发
    else:
        scheduler.run_forever_background()
    # 定时拉取 Issues：独立线程，与调度周期解耦（间隔可短于调度周期）
    scheduler.run_issues_forever_background()
    # 定时备份：独立线程，30 秒轮询一次到期判断
    scheduler.run_backup_schedule_forever()
    # 外部告警扫描（待审批/熔断/预算）：独立线程，按 alerts.scan_seconds 周期
    scheduler.run_alerts_forever_background()
    # 任务看门狗：状态已被改走/文件已删但执行线程仍在挂起时，主动停止
    scheduler.run_watchdog_forever_background()
    # 汇率后台预取：自动模式下启动后取一次，避免首次模型调用的预算检查阻塞在网络
    from orcsy.integrations.exchange_rate import start_background_refresh
    start_background_refresh(config)

    if config.web.open_browser and not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    # 退出清理：无论 Ctrl+C、窗口关闭、托盘退出还是异常，都摘图标、停调度、关端口、收子进程
    def _cleanup() -> None:
        scheduler.stop()
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
        try:
            from orcsy.app.tray import stop_tray

            stop_tray()
        except Exception:
            pass
        from orcsy.tools import kill_running_children
        killed = kill_running_children()
        if killed:
            print(f"已终止 {killed} 个执行中的 Agent 子进程", file=sys.stderr, flush=True)

    import atexit
    atexit.register(_cleanup)

    # Windows 控制台事件（Ctrl+C / 关窗口 / 注销）：Ctrl+C 已由 KeyboardInterrupt 覆盖，
    # 这里主要兜住"直接关窗口"——Python 默认对此只给 5 秒且不做清理，导致退出不彻底。
    if sys.platform == "win32":
        import ctypes

        _HANDLER_REF = None  # 防 GC

        def _console_handler(event_type):  # noqa: ANN001
            threading.Thread(target=_cleanup, daemon=True).start()
            return False  # 让默认终止流程继续

        _HANDLER_REF = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)(_console_handler)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(_HANDLER_REF, True)

    # 托盘图标与控制台并存：图标放后台线程常驻，主线程留在 serve_forever 上，
    # 控制台 Ctrl+C 才能以 KeyboardInterrupt 打断。托盘「退出」菜单反向调
    # server.shutdown() 唤醒主线程，两种退出统一走 _cleanup。
    if not args.no_tray:
        def _run_tray() -> None:
            from orcsy.app.tray import run_tray

            try:
                run_tray(state, scheduler, url, server)
            except Exception:  # noqa: BLE001 托盘起不来不应拖垮看板服务
                __import__("logging").getLogger("orcsy.web").exception(
                    "托盘图标启动失败（看板服务不受影响）")

        threading.Thread(target=_run_tray, name="tray", daemon=True).start()

    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        # 退出硬兜底：清理通常 <1s；但运行中的 Agent 任务用的是
        # ThreadPoolExecutor（非守护线程），解释器会一直等它结束，表现为
        # 「托盘图标已退出，-web 进程/页面还在」。5 秒内没退干净就强制结束，
        # 已建立的 keep-alive 连接也已在 server_close 时主动断开。
        def _force_exit() -> None:
            __import__("logging").getLogger("orcsy.web").warning(
                "退出收尾超时（运行中的任务/连接未释放），强制结束进程")
            try:
                __import__("logging").shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:  # noqa: BLE001
                pass
            os._exit(0)

        exit_timer = threading.Timer(5.0, _force_exit)
        exit_timer.daemon = True
        exit_timer.start()
        _cleanup()
        atexit.unregister(_cleanup)
        print("看板服务已停止", file=sys.stderr, flush=True)
    return 0
def cmd_backup_config(args: argparse.Namespace) -> int:
    """创建配置备份归档（config.yaml + sessions.json；chmod 600），可推送到目标。"""
    from orcsy.config import load_config, resolve_storage_target
    from orcsy.storage import LocalProvider, build_provider
    from orcsy.storage.backup import create_backup, push_backup_archive

    try:
        cfg_path = find_config(args.config)
    except FileNotFoundError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
    base = cfg_path.parent
    try:
        cfg = load_config(cfg_path, require_api_key=False)
        target = resolve_storage_target(
            cfg.storage_targets, args.target or cfg.backup.target or "local")
        provider = build_provider(target, base_dir=base)
        local = isinstance(provider, LocalProvider)
        if args.dir:
            dest_dir = Path(args.dir)
            local = True
        elif local:
            dest_dir = provider.root  # type: ignore[attr-defined]
        else:
            dest_dir = base / "backups"
        archive = create_backup(cfg_path, Path(dest_dir), keep_last=cfg.backup.keep_last)
        print(f"备份完成: {archive}")
        if local:
            print(f"本地目标: {args.dir or provider.root}")
        else:
            handle = push_backup_archive(archive, provider, keep_last=cfg.backup.keep_last)
            print(f"已推送到 {provider.kind}: {handle}")
        return 0
    except Exception as e:  # noqa: BLE001 — CLI 报错给人看
        print(f"错误: {e}", file=sys.stderr)
        return 1
def cmd_restore_config(args: argparse.Namespace) -> int:
    """从备份归档恢复 config.yaml（+sessions.json）；现配置留 .pre-restore 兜底。

    --target 指定后，archive 是远端对象键（文件名），先下载再恢复。
    """
    from orcsy.config import load_config, resolve_storage_target
    from orcsy.storage import build_provider
    from orcsy.storage.backup import download_backup, restore_backup

    try:
        cfg_path = find_config(args.config)
    except FileNotFoundError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
    try:
        archive_path = Path(args.archive)
        if args.target:
            cfg = load_config(cfg_path, require_api_key=False)
            target = resolve_storage_target(cfg.storage_targets, args.target)
            provider = build_provider(target, base_dir=cfg_path.parent)
            tmp = cfg_path.parent / f".restore-{archive_path.name}"
            download_backup(provider, args.archive, tmp)
            archive_path = tmp
        restored = restore_backup(archive_path, cfg_path)
        print(f"已恢复: {restored}")
        print("当前配置已留兜底副本 config.yaml.pre-restore；看板/服务需重启生效。")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"错误: {e}", file=sys.stderr)
        return 1
def cmd_archive_project(args: argparse.Namespace) -> int:
    """归档一个项目的任务快照（tasks + done + AGENT.md，可选 runs），可推送到目标。"""
    from orcsy.config import load_config, resolve_storage_target
    from orcsy.storage import build_provider
    from orcsy.storage.archive import archive_prefix, archive_project, push_archive

    try:
        cfg_path = find_config(args.config)
    except FileNotFoundError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
    try:
        cfg = load_config(cfg_path, require_api_key=False)
        project = next((p for p in cfg.projects if p.name == args.project), None)
        if project is None:
            print(f"错误: 项目 {args.project!r} 未在 config.yaml projects 中", file=sys.stderr)
            return 1
        target = resolve_storage_target(
            cfg.storage_targets, args.target or cfg.archive.target or "local")
        provider = build_provider(target, base_dir=cfg_path.parent)
        archive = archive_project(
            project, data_dir=cfg_path.parent,
            include_runs=args.include_runs or cfg.archive.include_runs,
            keep_last=cfg.archive.keep_last)
        print(f"归档完成: {archive}")
        if provider.kind != "local":
            handle = push_archive(archive, provider, keep_last=cfg.archive.keep_last,
                                  prefix=archive_prefix(project.name))
            print(f"已推送到 {provider.kind}: {handle}")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"错误: {e}", file=sys.stderr)
        return 1
def cmd_eval(args: argparse.Namespace) -> int:
    """生成盲测评测报告；可选导出可复现工件包。"""
    import json
    from pathlib import Path as _Path

    from orcsy.runtime.evaluation import build_report, export_bundle, load_manifest
    from orcsy.runtime.runner import configure_from_env

    # 验收命令与 run_command 同属执行边界：按环境识别 Runner 模式（App 侧执行策略，见 runner.py）
    configure_from_env()

    try:
        manifest_path = _Path(args.manifest).expanduser().resolve()
        manifest = load_manifest(manifest_path)
        project = _Path(args.project or manifest.project or ".").expanduser().resolve()
        report = build_report(manifest, project=project, manifest_path=manifest_path)
        text = json.dumps(report, ensure_ascii=False, indent=2)
        if args.out:
            out = _Path(args.out).expanduser()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text + "\n", encoding="utf-8")
            print(f"评测报告已生成：{out}")
        else:
            print(text)
        if args.export:
            config = None
            project_name = args.project_name
            try:
                cfg_path = find_config(args.config or None)
                from orcsy.config import load_config
                config = load_config(cfg_path, require_api_key=False)
                if not project_name:
                    for p in config.projects:
                        if p.path.resolve() == project:
                            project_name = p.name
                            break
            except Exception:  # noqa: BLE001 — 无配置时仍导出基础工件
                config = None
            bundle = export_bundle(report, manifest, _Path(args.export),
                                   config=config, project_name=project_name)
            print(f"评测工件包已导出：{bundle}")
        summary = report.get("summary") or {}
        print(f"成功率：{summary.get('success_rate', 0):.1%} "
              f"（{summary.get('success', 0)}/{summary.get('tasks', 0)}）")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"错误: {e}", file=sys.stderr)
        return 1
def cmd_reset_password(args: argparse.Namespace) -> int:
    """重置看板访问密码为管理员输入的密码（PBKDF2-SHA256 密文写入 config.yaml）。"""
    import getpass

    from orcsy.config import load_config, validate_web_security
    from orcsy.security.auth import update_config_auth_password

    try:
        cfg_path = find_config(args.config)
    except FileNotFoundError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1

    # 1. 判定新密码
    if args.clear:
        new_pwd = ""
    elif args.password is not None:
        new_pwd = str(args.password)
    elif args.flag_password is not None:
        new_pwd = str(args.flag_password)
    else:
        # 未传参数时：交互式隐藏输入
        if sys.stdin.isatty():
            print(f"目标配置文件: {cfg_path.resolve()}")
            try:
                p1 = getpass.getpass("请输入新的看板访问密码: ")
                if not p1:
                    print("提示: 输入为空。如需关闭密码鉴权，请执行 orcsy reset-password --clear；本次未做任何修改。")
                    return 0
                p2 = getpass.getpass("请再次输入以确认新密码: ")
            except (KeyboardInterrupt, EOFError):
                print("\n操作已取消。")
                return 1
            if p1 != p2:
                print("错误: 两次输入的密码不一致，未做修改。", file=sys.stderr)
                return 1
            new_pwd = p1
        else:
            line = sys.stdin.readline().rstrip("\r\n")
            new_pwd = line

    # 2. 安全合规检查：若清空密码，检查当前 host 是否为非回环地址（非回环地址严禁免密）
    try:
        cur_cfg = load_config(cfg_path, require_api_key=False)
        validate_web_security(cur_cfg.web.host, new_pwd, context="重置密码安全检查")
    except ValueError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1

    # 3. 密文写入 config.yaml
    try:
        update_config_auth_password(cfg_path, new_pwd)
        load_config(cfg_path, require_api_key=False)
    except Exception as e:
        print(f"错误: 写入配置文件失败: {e}", file=sys.stderr)
        return 1

    if new_pwd:
        print(f"[OK] 看板访问密码已成功重置为安全密文并保存至：\n     {cfg_path.resolve()}")
        print("     存储方式: PBKDF2-HMAC-SHA256 (100,000 次加盐哈希，明文不入库)")
        print("     请使用新设置的密码登录看板。")
    else:
        print(f"[OK] 已成功清除看板访问密码（配置文件：{cfg_path.resolve()}）。")
        print("     看板已切换回本机免密访问模式。")
    return 0
def cmd_harness_adapter(args: argparse.Namespace) -> int:
    """内部子命令：把 orcsy 自身当作外部 Harness 的协议桥（安装版预设调用）。"""
    adapter = str(getattr(args, "adapter", "") or "")
    if adapter == "codex":
        from orcsy.harness_adapters.codex import main as adapter_main
    else:
        from orcsy.harness_adapters.claude_code import main as adapter_main
    return adapter_main(list(getattr(args, "adapter_args", []) or []))


__all__ = [
    "_write_templates",
    "cmd_init",
    "cmd_validate",
    "cmd_runner",
    "cmd_run",
    "_config_fatal",
    "_display_url",
    "_probe_orcsy_instance",
    "_print_mobile_access_hint",
    "cmd_web",
    "cmd_backup_config",
    "cmd_restore_config",
    "cmd_archive_project",
    "cmd_eval",
    "cmd_reset_password",
    "cmd_harness_adapter",
]
