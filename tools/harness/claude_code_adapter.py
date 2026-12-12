#!/usr/bin/env python3
"""兼容入口：Claude Code 协议桥的真实实现已移入 orcsy.harness_adapters.claude_code。

保留本脚本是为了让旧配置（直接指向 tools/harness/claude_code_adapter.py 的 Harness）
继续可用；新配置推荐使用模块方式：
    python -m orcsy.harness_adapters.claude_code --claude <claude.exe> ...
"""

from __future__ import annotations

import sys
from pathlib import Path

# 允许从源码仓库直接运行（未安装 orcsy 时也能找到包）
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from orcsy.harness_adapters.claude_code import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
