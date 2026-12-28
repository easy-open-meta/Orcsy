"""直跑式测试的公共引导：把仓库根目录加入 sys.path 并统一控制台编码。

`tests/test_*.py`、`tests/e2e_*.py` 既可以直接用 `python tests/test_x.py` 运行，
也可以被 pytest / run_all.py 收集。所有测试在导入 `orcsy` 之前都需要完成：

1. 把仓库根目录放到 sys.path 最前面（直接运行时脚本目录是 `tests/`）；
2. 把 stdout 切到 UTF-8，避免 Windows GBK 控制台无法输出 ✅ 等字符；
3. 本机回环请求不走系统代理（NO_PROXY，环境里可能带 http_proxy）。

把这些放在测试文件的模块顶层，会让后续 import 全部触发 ruff E402；因此集中到
本模块，测试文件只需在标准库导入之后、`orcsy` 导入之前 `import _bootstrap`。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
# 绝对凭据安全：直跑测试默认使用文件后端并跳过启动更新检查，
# 避免读取/写入宿主真实 OS 凭据库或 %APPDATA%\Orcsy。
os.environ.setdefault("ORCSY_SECRET_BACKEND", "file")
os.environ.setdefault("ORCSY_SKIP_UPDATE_CHECK", "1")

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")
