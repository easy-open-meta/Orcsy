"""校验编译进安装包的看板页面 orcsy/web/dashboard_html.py 与前端源码是否同步。

页面由 tools/gen_page.py 从 dashboard/dist/index.html 生成后入库，改动 dashboard/src
后忘记重新生成，发布出去的就还是旧页面。这里用同样的方式读构建产物，和已入库的
PAGE 常量比较（只读，不写文件）。

Vue 的 scoped 样式 id（data-v-xxxxxxxx）是对源文件原始字节做哈希得到的：同一份源码
在 LF / CRLF 检出下不同，源码只动了注释也会变，但它与构建产物是否等价无关。除了
data-v-… 选择器，它还会被拼进 scoped 的 @keyframes 动画名，所以按「页面里出现过的
scope id」整体归一，而不是只替换 data-v- 前缀。

用法（仓库根目录；先 cd dashboard && npm run build）：

    uv run python tools/check_page_sync.py     # 不同步则退出 1，并指出第一处差异

退出码：0 同步；1 不同步；2 构建产物或入库页面缺失/无法解析。
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILT = ROOT / "dashboard" / "dist" / "index.html"
EMBEDDED = ROOT / "orcsy" / "web" / "dashboard_html.py"

_SCOPE_ID_RE = re.compile(r"data-v-([0-9a-f]{8})")
# 内联进单文件的 JS / CSS；其余部分是 HTML 外壳
_CODE_BLOCK_RE = re.compile(r"(<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>)", re.S | re.IGNORECASE)
CONTEXT_CHARS = 160


def _normalize(text: str) -> str:
    """抹平换行差异、外壳空白与 scope id（按首次出现顺序编号，两边用同一套序号）。

    开发机（Windows，CRLF 检出）与 CI（Linux，LF 检出）构建同一份源码，JS/CSS
    完全一致，只有外壳里标签间的空白会随 index.html 的换行变化，这部分不参与比较。
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    parts = _CODE_BLOCK_RE.split(text)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"\s+", " ", parts[i])
    text = "".join(parts)
    ids: list[str] = []
    for m in _SCOPE_ID_RE.finditer(text):
        if m.group(1) not in ids:
            ids.append(m.group(1))
    if not ids:
        return text
    # 前后不能紧邻别的十六进制字符，避免命中恰好包含这 8 位的更长哈希
    token = re.compile(r"(?<![0-9a-f])(" + "|".join(ids) + r")(?![0-9a-f])")
    return token.sub(lambda m: f"{ids.index(m.group(1)):08x}", text)


def _rel(path: Path) -> str:
    """仓库相对路径；不在仓库下（正常用法不会出现）就原样显示。"""
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _embedded_page() -> str:
    tree = ast.parse(EMBEDDED.read_text(encoding="utf-8"))
    for node in tree.body:
        if (isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "PAGE" for t in node.targets)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            return str(node.value.value)
    raise ValueError(f"{_rel(EMBEDDED)} 里找不到字符串常量 PAGE")


def main() -> int:
    if not BUILT.is_file():
        print(f"找不到构建产物 {_rel(BUILT)}；先在 dashboard/ 下执行 npm run build")
        return 2
    if not EMBEDDED.is_file():
        print(f"找不到入库页面 {_rel(EMBEDDED)}")
        return 2
    try:
        built = BUILT.read_text(encoding="utf-8")
        embedded = _embedded_page()
    except (OSError, ValueError, SyntaxError) as e:
        print(f"无法读取页面：{e}")
        return 2

    if _normalize(built) == _normalize(embedded):
        print(f"看板页面与前端构建产物同步 ✓（{len(embedded)} 字符）")
        return 0

    fresh, stale = _normalize(built), _normalize(embedded)
    limit = min(len(fresh), len(stale))
    at = next((i for i in range(limit) if fresh[i] != stale[i]), limit)
    print("看板页面与前端源码不同步：orcsy/web/dashboard_html.py 落后于 dashboard/src。")
    print(f"第一处差异在第 {at} 字符附近：")
    print(f"  构建产物：{fresh[max(0, at - 60):at + CONTEXT_CHARS]!r}")
    print(f"  入库页面：{stale[max(0, at - 60):at + CONTEXT_CHARS]!r}")
    print("修复：cd dashboard && npm run build && cd .. && uv run python tools/gen_page.py，"
          "然后把 orcsy/web/dashboard_html.py 和前端改动一起提交。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
