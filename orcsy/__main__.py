"""CLI 入口：orcsy init | validate | run | scan"""

from __future__ import annotations

import argparse as argparse
import os as os
import sys as sys

from orcsy.cli.commands import _config_fatal as _config_fatal
from orcsy.cli.commands import _display_url as _display_url
from orcsy.cli.commands import _print_mobile_access_hint as _print_mobile_access_hint
from orcsy.cli.commands import _probe_orcsy_instance as _probe_orcsy_instance
from orcsy.cli.commands import _write_templates as _write_templates
from orcsy.cli.commands import cmd_archive_project as cmd_archive_project
from orcsy.cli.commands import cmd_backup_config as cmd_backup_config
from orcsy.cli.commands import cmd_eval as cmd_eval
from orcsy.cli.commands import cmd_harness_adapter as cmd_harness_adapter
from orcsy.cli.commands import cmd_init as cmd_init
from orcsy.cli.commands import cmd_reset_password as cmd_reset_password
from orcsy.cli.commands import cmd_restore_config as cmd_restore_config
from orcsy.cli.commands import cmd_run as cmd_run
from orcsy.cli.commands import cmd_runner as cmd_runner
from orcsy.cli.commands import cmd_validate as cmd_validate
from orcsy.cli.commands import cmd_web as cmd_web
from orcsy.cli.config import _candidate_config_dirs as _candidate_config_dirs
from orcsy.cli.config import _ensure_default_config as _ensure_default_config
from orcsy.cli.config import _migrate_legacy_config as _migrate_legacy_config
from orcsy.cli.config import _readable_config as _readable_config
from orcsy.cli.config import default_data_dir as default_data_dir
from orcsy.cli.config import find_config as find_config
from orcsy.cli.defaults import CONFIG_EXAMPLE as CONFIG_EXAMPLE
from orcsy.cli.defaults import CONFIG_NAME as CONFIG_NAME

from . import __version__ as __version__


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    # 托盘 exe 允许省略子命令：`orcsy-tray.exe --tray --config ...`
    # 等价于 `web --tray ...`（自启动注册表与快捷方式都这样写；--tray 现为兼容参数）
    if argv and "--tray" in argv and argv[0] not in (
            "init", "validate", "run", "web", "harness-adapter"):
        argv = ["web", *argv]
    parser = argparse.ArgumentParser(
        prog="orcsy",
        description="Orcsy — Agent 任务编排系统：定时扫描各项目任务列表（手写 Markdown 或远程 Issues 导入），由大模型 Agent 按优先级完成功能开发与 bug 修复。",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="初始化运行目录：生成 config.yaml 与项目模板")
    p_init.add_argument("--dir", default=None,
                        help="目标目录（默认 %APPDATA%\\Orcsy 数据目录）")
    p_init.add_argument("--no-config", action="store_true",
                        help="只生成任务/指引模板，不生成 config.yaml"
                             "（配置由应用首次启动自动创建；安装器「初始化示例任务」用）")
    from orcsy.config.profiles import PROFILE_NAMES
    p_init.add_argument("--profile", choices=PROFILE_NAMES, default=None,
                        help="按场景预设生成 config.yaml：personal_fast | "
                             "intranet_trusted（推荐）| strict_team")
    p_init.set_defaults(func=cmd_init)

    p_val = sub.add_parser("validate", help="校验配置与各项目任务清单")
    p_val.add_argument("--config", default=None, help="配置文件路径（默认自动发现）")
    p_val.set_defaults(func=cmd_validate)

    p_run = sub.add_parser("run", help="启动调度：默认持续运行，--once 只执行一轮")
    p_run.add_argument("--config", default=None, help="配置文件路径（默认自动发现）")
    p_run.add_argument("--once", action="store_true", help="只执行一轮扫描后退出")
    p_run.set_defaults(func=cmd_run)

    p_web = sub.add_parser("web", help="启动 Web 可视化看板（含调度，默认自动打开浏览器）")
    p_web.add_argument("--config", default=None,
                       help="配置文件路径（默认自动发现：开发模式含 CWD，安装版为 %APPDATA%\\Orcsy）")
    p_web.add_argument("--port", type=int, default=None,
                       help="看板端口（覆盖 config.yaml 的 web.port；被占时自动换空闲端口）")
    p_web.add_argument("--host", default=None,
                       help="监听地址（覆盖 config.yaml 的 web.host，默认 127.0.0.1）")
    p_web.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    p_web.add_argument("--no-sched", action="store_true", help="不启动定时调度（仅手动触发）")
    p_web.add_argument("--tray", action="store_true",
                       help="兼容参数：托盘图标已默认随看板启动（开机自启动仍带此参数）")
    p_web.add_argument("--no-tray", action="store_true",
                       help="不启动托盘图标（纯控制台运行）")
    p_web.add_argument("--tray-autostart-on", action="store_true",
                       help=argparse.SUPPRESS)  # 安装器专用：写自启注册表后退出
    p_web.set_defaults(func=cmd_web)

    p_bk = sub.add_parser("backup-config",
                          help="创建配置备份归档并（可选）推送到存储目标")
    p_bk.add_argument("--config", help="配置文件路径（默认自动发现）")
    p_bk.add_argument("--dir", help="本地输出目录（强制本地，覆盖 backup.target）")
    p_bk.add_argument("--target", help="存储目标名（默认 config.yaml backup.target；local 为内置本地）")
    p_bk.set_defaults(func=cmd_backup_config)
    p_rs = sub.add_parser("restore-config",
                          help="从备份归档恢复配置（--target 时从远端下载，否则为本地路径）")
    p_rs.add_argument("archive", help="本地归档路径，或 --target 下的远端归档文件名")
    p_rs.add_argument("--config", help="配置文件路径（默认自动发现）")
    p_rs.add_argument("--target", help="存储目标名（指定后 archive 视为远端对象键）")
    p_rs.set_defaults(func=cmd_restore_config)
    p_ar = sub.add_parser("archive-project",
                          help="归档一个项目的任务快照（tasks + done + AGENT.md，可选 runs）")
    p_ar.add_argument("project", help="项目名（config.yaml projects 中）")
    p_ar.add_argument("--config", help="配置文件路径（默认自动发现）")
    p_ar.add_argument("--target", help="存储目标名（默认 config.yaml archive.target）")
    p_ar.add_argument("--include-runs", action="store_true",
                      help="附带 runs/<项目> 运行台账")
    p_ar.set_defaults(func=cmd_archive_project)
    p_runner = sub.add_parser(
        "runner", help="命令执行 Runner 服务（Docker 独立容器，不读取 /data）")
    p_runner.add_argument(
        "--socket", default=os.environ.get("ORCSY_RUNNER_SOCKET",
                                           "/run/orcsy/runner.sock"),
        help="Unix socket 路径（默认 /run/orcsy/runner.sock）")
    p_runner.add_argument(
        "--tcp", default="",
        help="测试/源码模式：监听 HOST:PORT（仅建议绑定 127.0.0.1）")
    p_runner.add_argument(
        "--root", default=os.environ.get("ORCSY_RUNNER_ROOT", "/projects"),
        help="允许执行命令的根目录（cwd 必须位于其中，默认 /projects）")
    p_runner.set_defaults(func=cmd_runner)

    p_eval = sub.add_parser("eval", help="盲测评测报告（ECO-01）与工件导出（ECO-02）")
    p_eval.add_argument("--manifest", required=True, help="评测清单 eval.yaml")
    p_eval.add_argument("--project", default="", help="被测项目路径（缺省用清单 project）")
    p_eval.add_argument("--out", default="", help="报告输出路径（缺省打印到 stdout）")
    p_eval.add_argument("--export", default="", help="工件包输出目录（可选）")
    p_eval.add_argument("--project-name", default="",
                        help="config.yaml 中的项目名（导出运行轨迹时用）")
    p_eval.add_argument("--config", default="", help="配置文件路径（导出策略快照用）")
    p_eval.set_defaults(func=cmd_eval)
    p_pwd = sub.add_parser("reset-password", aliases=["passwd"],
                           help="重置看板访问密码为管理员输入的密码（密文存储至 config.yaml）")
    p_pwd.add_argument("password", nargs="?", default=None,
                       help="新密码（未提供时进入交互式隐藏输入）")
    p_pwd.add_argument("--password", dest="flag_password", default=None,
                       help="新密码（命令行参数形式，与直接传参等价）")
    p_pwd.add_argument("--clear", action="store_true",
                       help="清除访问密码（关闭登录鉴权，切回本地免密模式）")
    p_pwd.add_argument("--config", default=None, help="配置文件路径（默认自动发现）")
    p_pwd.set_defaults(func=cmd_reset_password)

    p_hadapter = sub.add_parser(
        "harness-adapter",
        help="内部：外部 Harness 协议桥（安装版预设用，勿手动调用）")
    p_hadapter.add_argument("adapter", choices=["claude-code", "codex"])
    p_hadapter.add_argument("adapter_args", nargs=argparse.REMAINDER,
                            help="透传给协议桥的参数")
    p_hadapter.set_defaults(func=cmd_harness_adapter)

    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
