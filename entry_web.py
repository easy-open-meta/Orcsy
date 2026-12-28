"""PyInstaller 入口：冻结环境下把模板目录定位到 _MEIPASS，再调用真实 CLI。"""

import sys
from pathlib import Path

import orcsy.runtime.templates as _tpl


def main() -> int:
    """定位冻结环境下的模板目录后转调 CLI（延后导入以先完成路径修正）。"""
    _bundled = Path(getattr(sys, "_MEIPASS", ".")) / "orcsy" / "templates"
    if _bundled.is_dir():
        _tpl.TEMPLATES_DIR = _bundled
    from orcsy.__main__ import main as _cli_main

    return _cli_main()


if __name__ == "__main__":
    sys.exit(main())
