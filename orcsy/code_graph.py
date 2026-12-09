"""代码图谱（CTX-01）：文件/符号/导入依赖索引，供 Agent 搜索前锁定候选范围。

支持 Python（AST）与 JS/TS/Vue、Go、Rust、C#、Java/Kotlin（正则 + 轻量作用域）
的符号抽取；所有代码文件都进路径与导入索引。索引带文件数/大小上限，失败自动
降级为「仅路径索引」，不阻断任务。

v2（2026-12-06）新增：
- 多语言符号 + 类/结构体/impl 作用域（``CodeSymbol.scope``）；
- 本地导入依赖图（``CodeGraph.edges`` / ``dependencies`` / ``dependents``）；
- 可选的磁盘增量缓存（按文件 mtime/size 复用未变文件）；
- ``code_map`` 支持 imports / dependents 查询。

设计见 docs/design-code-graph.md。目标不是完整 LSP/调用图，而是用低成本索引
减少「全仓 grep → 逐个 read_file」的盲目探索：先查符号/路径/依赖，再只读命中文件。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import posixpath
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

MAX_FILES_DEFAULT = 5000
MAX_FILE_KB_DEFAULT = 512
MAX_SYMBOLS_PER_FILE = 400
MAX_QUERY_LIMIT = 50
CACHE_VERSION = 2

_SKIP_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "dist", "build", "out", "bin", "obj",
    "target", "vendor", "coverage", ".venv", "venv", "env", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".next", ".nuxt", ".turbo",
}
_CODE_SUFFIXES = {
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue",
    ".go", ".rs", ".cs", ".java", ".kt", ".kts",
    # C / C++ / Objective-C
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".m", ".mm",
    # PHP / Ruby / Swift / Scala / Dart
    ".php", ".phtml", ".rb", ".rake", ".gemspec", ".swift", ".scala", ".sc",
    ".dart",
    # Lua / Perl / Elixir / F# / R / Groovy
    ".lua", ".pl", ".pm", ".ex", ".exs", ".fs", ".fsi", ".fsx", ".r",
    ".groovy", ".gradle",
    # 仅路径索引（未内置符号解析）：汇编/硬件/函数式/配置语言等
    ".s", ".asm", ".sol", ".jl", ".nim", ".zig", ".v", ".sv", ".vhd", ".vhdl",
    ".clj", ".cljs", ".cljc", ".hs", ".lhs", ".ml", ".mli", ".elm", ".cr",
    ".d", ".pas", ".pp", ".vb", ".cshtml", ".razor", ".proto", ".graphql",
    ".gql", ".tf", ".hcl", ".tex", ".rkt", ".scm", ".lisp", ".el",
}
_TEXT_SUFFIXES = _CODE_SUFFIXES | {".md", ".json", ".yaml", ".yml", ".toml",
                                   ".ini", ".cfg", ".sql", ".sh", ".ps1",
                                   ".html", ".css", ".scss", ".less"}
_PY_SUFFIXES = {".py", ".pyi"}
_JS_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue"}
_GO_SUFFIXES = {".go"}
_RS_SUFFIXES = {".rs"}
_CS_SUFFIXES = {".cs"}
_JVM_SUFFIXES = {".java", ".kt", ".kts"}
_C_CPP_SUFFIXES = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx",
                   ".m", ".mm"}
_PHP_SUFFIXES = {".php", ".phtml"}
_RUBY_SUFFIXES = {".rb", ".rake", ".gemspec"}
_SWIFT_SUFFIXES = {".swift"}
_SCALA_SUFFIXES = {".scala", ".sc"}
_DART_SUFFIXES = {".dart"}
_LUA_SUFFIXES = {".lua"}
_PERL_SUFFIXES = {".pl", ".pm"}
_ELIXIR_SUFFIXES = {".ex", ".exs"}
_FS_SUFFIXES = {".fs", ".fsi", ".fsx"}
_R_SUFFIXES = {".r"}
_GROOVY_SUFFIXES = {".groovy", ".gradle"}

_JS_CLASS_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)")
_JS_FUNC_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)")
_JS_ARROW_RE = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"
    r"(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>")
_JS_METHOD_RE = re.compile(
    r"^\s*(?:async\s+)?(?:static\s+)?(?:get\s+|set\s+)?"
    r"([A-Za-z_$][\w$]*)\s*\([^;]*\)\s*\{")
_JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'"]*?\s+from\s+)?|require\s*\(\s*|import\s*\(\s*)['"]([^'"]+)['"]""")

_GO_TYPE_RE = re.compile(
    r"^\s*type\s+([A-Za-z_]\w*)\s+(struct|interface|func|map|chan|\[\]|\*)")
_GO_FUNC_RE = re.compile(
    r"^\s*func\s+(?:\(\s*(?:[A-Za-z_]\w*\s+)?\*?([A-Za-z_]\w*)\s*\)\s*)?([A-Za-z_]\w*)")
_GO_IMPORT_LINE_RE = re.compile(r'^\s*(?:import\s+)?(?:[A-Za-z_.]\w*\s+)?"([^"]+)"')

_RS_TYPE_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|union)\s+([A-Za-z_]\w*)")
_RS_IMPL_RE = re.compile(
    r"^\s*(?:unsafe\s+)?impl(?:<[^>]*>)?\s+(?:[A-Za-z_]\w*\s+for\s+)?([A-Za-z_]\w*)")
_RS_FN_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)")
_RS_IMPORT_RE = re.compile(r"^\s*use\s+([^;]+);")
_RS_MOD_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_]\w*)\s*;")

_CS_TYPE_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|static|sealed|abstract|partial)\s+)*"
    r"(?:class|struct|interface|record|enum)\s+([A-Za-z_]\w*)")
_CS_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|static|async|virtual|override|sealed|"
    r"abstract|extern|unsafe|new|partial)\s+)+"
    r"(?:[A-Za-z_][\w<>\[\],.? ]*\s+)?([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:\{|$)")
_CS_USING_RE = re.compile(r"^\s*using\s+(?:static\s+)?([A-Za-z_][\w.]*)\s*;")

_JVM_TYPE_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|abstract|final|static|sealed|"
    r"partial|data|open|inner)\s+)*(?:class|interface|enum|record|object)\s+"
    r"([A-Za-z_]\w*)")
_JVM_METHOD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|static|final|abstract|synchronized|"
    r"native|default|override|open|suspend|inline|operator|infix|tailrec|external)\s+)+"
    r"(?:fun\s+)?(?:<[^>]+>\s*)?(?:[A-Za-z_][\w<>\[\],.? ]*\s+)?"
    r"([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:\{|:|=|$)")
_JVM_IMPORT_RE = re.compile(r"^\s*import\s+(?:static\s+)?([A-Za-z_][\w.]*)\s*;?")

_C_CPP_TYPE_RE = re.compile(
    r"^\s*(?:template\s*<[^>]*>\s*)?(?:class|struct|union|enum(?:\s+class)?)\s+"
    r"([A-Za-z_]\w*)")
_C_CPP_NAMESPACE_RE = re.compile(r"^\s*namespace\s+([A-Za-z_]\w*)")
_C_CPP_FUNC_RE = re.compile(
    r"^\s*(?!(?:if|for|while|switch|catch|return|else|do|case|new|delete|"
    r"sizeof|throw)\b)(?:[\w:<>~*&\[\],.\s]+?)\s+([A-Za-z_~]\w*)\s*"
    r"\([^;{}]*\)\s*(?:const\s*)?(?:\{|;|$)")
_PHP_TYPE_RE = re.compile(
    r"^\s*(?:(?:abstract|final|readonly)\s+)*(?:class|interface|trait|enum)\s+"
    r"([A-Za-z_]\w*)")
_PHP_FUNC_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|final|abstract|readonly)\s+)*"
    r"function\s+&?\s*([A-Za-z_]\w*)\s*\(")
_RUBY_TYPE_RE = re.compile(r"^\s*(?:class|module)\s+([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)")
_RUBY_DEF_RE = re.compile(r"^\s*def\s+(?:self\.)?([A-Za-z_]\w*[?!=]?)")
_SWIFT_TYPE_RE = re.compile(
    r"^\s*(?:(?:public|private|internal|fileprivate|open|final)\s+)*"
    r"(?:class|struct|enum|protocol|extension|actor)\s+([A-Za-z_]\w*)")
_SWIFT_FUNC_RE = re.compile(
    r"^\s*(?:(?:public|private|internal|fileprivate|open|static|class|"
    r"override|mutating|nonmutating|async|throws)\s+)*func\s+([A-Za-z_]\w*)")
_SCALA_TYPE_RE = re.compile(
    r"^\s*(?:(?:private|protected|final|sealed|abstract|implicit|case)\s+)*"
    r"(?:class|object|trait|enum)\s+([A-Za-z_]\w*)")
_SCALA_DEF_RE = re.compile(
    r"^\s*(?:(?:private|protected|override|final|implicit|inline|transparent)\s+)*"
    r"def\s+([A-Za-z_]\w*)")
_KOTLIN_TYPE_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|open|abstract|sealed|final|"
    r"data|enum|annotation|value|inner)\s+)*"
    r"(?:class|interface|object)\s+([A-Za-z_]\w*)")
_KOTLIN_FUN_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|open|override|suspend|inline|"
    r"operator|infix|tailrec|external|abstract|final|expect|actual)\s+)*"
    r"fun\s+(?:<[^>]+>\s*)?(?:[A-Za-z_]\w*\.)?([A-Za-z_]\w*)")
_DART_TYPE_RE = re.compile(
    r"^\s*(?:(?:abstract|base|final|sealed|interface)\s+)*"
    r"(?:class|mixin|enum|extension)\s+([A-Za-z_]\w*)")
_DART_FUNC_RE = re.compile(
    r"^\s*(?:(?:static|external|factory|async)\s+)*"
    r"(?:[A-Za-z_][\w<>\[\],.? ]*\s+)?([A-Za-z_]\w*)\s*\([^;{}]*\)\s*(?:async\s*)?\{")
_OBJC_TYPE_RE = re.compile(r"^\s*@(?:interface|implementation|protocol)\s+([A-Za-z_]\w*)")
_OBJC_METHOD_RE = re.compile(r"^\s*[-+]\s*\([^)]*\)\s*([A-Za-z_]\w*)")
_LUA_FUNC_RE = re.compile(
    r"^\s*(?:local\s+)?function\s+([A-Za-z_]\w*(?:[.:][A-Za-z_]\w*)*)")
_PERL_SUB_RE = re.compile(r"^\s*sub\s+([A-Za-z_]\w*)")
_ELIXIR_MODULE_RE = re.compile(r"^\s*defmodule\s+([A-Za-z_][\w.]*)")
_ELIXIR_DEF_RE = re.compile(r"^\s*defp?\s+([A-Za-z_]\w*[?!=]?)")
_FS_TYPE_RE = re.compile(r"^\s*type\s+([A-Za-z_]\w*)")
_FS_LET_RE = re.compile(r"^\s*let\s+(?:rec\s+)?([A-Za-z_]\w*)")
_R_FUNC_RE = re.compile(r"^\s*([A-Za-z_.][\w.]*)\s*<-\s*function\s*\(")

_C_INCLUDE_RE = re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]')
_PHP_USE_RE = re.compile(r"^\s*use\s+([^;]+);")
_PHP_REQUIRE_RE = re.compile(
    r"(?:require|include)(?:_once)?\s*(?:\(\s*)?['\"]([^'\"]+)['\"]")
_RUBY_REQUIRE_RE = re.compile(
    r"^\s*require(?:_relative)?\s*\(?\s*['\"]([^'\"]+)['\"]")
_SWIFT_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_]\w*)")
_SCALA_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][\w.{}]*)")
_DART_IMPORT_RE = re.compile(r"^\s*import\s+['\"]([^'\"]+)['\"]")
_LUA_REQUIRE_RE = re.compile(r'require\s*\(?\s*[\'"]([^\'"]+)[\'"]')
_PERL_USE_RE = re.compile(r"^\s*(?:use|require)\s+([A-Za-z_][\w:]*)")
_ELIXIR_IMPORT_RE = re.compile(r"^\s*(?:alias|import|require)\s+([A-Za-z_][\w.]*)")
_FS_OPEN_RE = re.compile(r"^\s*open\s+([A-Za-z_][\w.]*)")
_R_SOURCE_RE = re.compile(r"^\s*source\s*\(\s*['\"]([^'\"]+)['\"]")
_GROOVY_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][\w.]*)")

_METHOD_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "return", "new", "sizeof", "typeof",
    "using", "lock", "fixed", "foreach", "do", "else", "try", "throw", "await",
}


@dataclass
class CodeSymbol:
    name: str
    kind: str          # class / function / method
    file: str
    line: int
    scope: str = ""    # 所属类/结构体/impl；空 = 顶层

    @property
    def qualified(self) -> str:
        return f"{self.scope}.{self.name}" if self.scope else self.name

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "file": self.file,
                "line": self.line, "scope": self.scope}


@dataclass
class CodeFile:
    path: str
    lang: str
    size: int
    symbols: list[CodeSymbol] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    mtime_ns: int = 0

    def to_dict(self) -> dict:
        return {"path": self.path, "lang": self.lang, "size": self.size,
                "mtime_ns": self.mtime_ns,
                "symbols": [s.to_dict() for s in self.symbols],
                "imports": list(self.imports)}

    @classmethod
    def from_dict(cls, data: dict) -> "CodeFile":
        return cls(
            path=str(data.get("path") or ""),
            lang=str(data.get("lang") or ""),
            size=int(data.get("size") or 0),
            mtime_ns=int(data.get("mtime_ns") or 0),
            symbols=[CodeSymbol(
                name=str(s.get("name") or ""), kind=str(s.get("kind") or ""),
                file=str(s.get("file") or data.get("path") or ""),
                line=int(s.get("line") or 0), scope=str(s.get("scope") or ""))
                for s in data.get("symbols") or []],
            imports=[str(i) for i in data.get("imports") or []],
        )


@dataclass
class CodeGraph:
    root: str
    files: list[CodeFile] = field(default_factory=list)
    edges: list[dict] = field(default_factory=list)
    truncated: bool = False
    skipped_dirs: int = 0
    built_at: float = field(default_factory=time.time)
    cache_hits: int = 0
    cache_misses: int = 0

    @property
    def file_count(self) -> int:
        return len(self.files)

    def stats(self) -> dict:
        langs: dict[str, int] = {}
        symbols = 0
        methods = 0
        for f in self.files:
            langs[f.lang] = langs.get(f.lang, 0) + 1
            symbols += len(f.symbols)
            methods += sum(1 for s in f.symbols if s.scope)
        return {"files": len(self.files), "symbols": symbols,
                "scoped_symbols": methods, "imports": len(self.edges),
                "languages": dict(sorted(langs.items())),
                "truncated": self.truncated, "skipped_dirs": self.skipped_dirs,
                "cache_hits": self.cache_hits, "cache_misses": self.cache_misses}

    def query(self, query: str, kind: str = "auto", limit: int = 20) -> list[dict]:
        """按符号/路径查候选；返回 [{file,line,symbol,kind,lang,scope,score}]。"""
        text = str(query or "").strip()
        if not text:
            return []
        limit = max(1, min(int(limit or 20), MAX_QUERY_LIMIT))
        lowered = text.lower()
        hits: list[dict] = []

        def add(sym: CodeSymbol, lang: str, score: int) -> None:
            hits.append({"file": sym.file, "line": sym.line,
                         "symbol": sym.name, "kind": sym.kind, "scope": sym.scope,
                         "qualified": sym.qualified, "lang": lang, "score": score})

        if kind in ("auto", "symbol"):
            exact, partial = [], []
            for f in self.files:
                for sym in f.symbols:
                    names = (sym.name.lower(), sym.qualified.lower())
                    if lowered in names:
                        exact.append((sym, f.lang))
                    elif lowered in sym.name.lower() or lowered in sym.qualified.lower():
                        partial.append((sym, f.lang))
            for sym, lang in exact[:limit]:
                add(sym, lang, 0)
            if len(hits) < limit:
                for sym, lang in partial[:limit - len(hits)]:
                    add(sym, lang, 1)
        if kind in ("auto", "file") and len(hits) < limit:
            for f in self.files:
                if lowered in f.path.lower():
                    hits.append({"file": f.path, "line": None, "symbol": "",
                                 "kind": "file", "scope": "", "qualified": "",
                                 "lang": f.lang, "score": 2})
                    if len(hits) >= limit:
                        break
        hits.sort(key=lambda h: (h["score"], h["file"], h["line"] or 0))
        return hits[:limit]

    def dependencies(self, path: str) -> list[dict]:
        """返回该文件导入的本地文件边。"""
        want = _norm_rel(path)
        return [e for e in self.edges if e.get("from") == want]

    def dependents(self, path: str) -> list[dict]:
        """返回导入了该文件的本地文件边（反向依赖）。"""
        want = _norm_rel(path)
        return [e for e in self.edges if e.get("to") == want]

    def outline(self, limit: int = 20) -> dict:
        """顶层目录概览：目录 → 文件数/语言，帮助锁定搜索范围。"""
        dirs: dict[str, dict] = {}
        for f in self.files:
            top = f.path.split("/", 1)[0] if "/" in f.path else "."
            entry = dirs.setdefault(top, {"files": 0, "languages": {}})
            entry["files"] += 1
            entry["languages"][f.lang] = entry["languages"].get(f.lang, 0) + 1
        items = sorted(dirs.items(), key=lambda kv: (-kv[1]["files"], kv[0]))[:limit]
        return {
            "root": self.root,
            "stats": self.stats(),
            "dirs": [{"dir": name, **info,
                      "languages": dict(sorted(info["languages"].items()))}
                     for name, info in items],
        }

    def to_dict(self) -> dict:
        return {"version": CACHE_VERSION, "root": self.root,
                "truncated": self.truncated, "skipped_dirs": self.skipped_dirs,
                "built_at": self.built_at,
                "files": [f.to_dict() for f in self.files],
                "edges": list(self.edges)}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict) -> "CodeGraph":
        return cls(
            root=str(data.get("root") or ""),
            truncated=bool(data.get("truncated")),
            skipped_dirs=int(data.get("skipped_dirs") or 0),
            built_at=float(data.get("built_at") or time.time()),
            files=[CodeFile.from_dict(f) for f in data.get("files") or []],
            edges=[dict(e) for e in data.get("edges") or [] if isinstance(e, dict)],
        )


# ---- 语言识别与基础工具 ----

def _lang_of(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".py", ".pyi"):
        return "python"
    if suffix in (".js", ".jsx", ".mjs", ".cjs"):
        return "javascript"
    if suffix in (".ts", ".tsx"):
        return "typescript"
    if suffix == ".vue":
        return "vue"
    if suffix == ".go":
        return "go"
    if suffix == ".rs":
        return "rust"
    if suffix == ".cs":
        return "csharp"
    if suffix == ".java":
        return "java"
    if suffix in (".kt", ".kts"):
        return "kotlin"
    if suffix in _C_CPP_SUFFIXES:
        if suffix in (".m", ".mm"):
            return "objective-c"
        return "c" if suffix in (".c", ".h") else "cpp"
    if suffix in _PHP_SUFFIXES:
        return "php"
    if suffix in _RUBY_SUFFIXES:
        return "ruby"
    if suffix in _SWIFT_SUFFIXES:
        return "swift"
    if suffix in _SCALA_SUFFIXES:
        return "scala"
    if suffix in _DART_SUFFIXES:
        return "dart"
    if suffix in _LUA_SUFFIXES:
        return "lua"
    if suffix in _PERL_SUFFIXES:
        return "perl"
    if suffix in _ELIXIR_SUFFIXES:
        return "elixir"
    if suffix in _FS_SUFFIXES:
        return "fsharp"
    if suffix in _R_SUFFIXES:
        return "r"
    if suffix in _GROOVY_SUFFIXES:
        return "groovy"
    return suffix.lstrip(".") or "text"


def _norm_rel(path: str | Path) -> str:
    raw = str(path or "").replace("\\", "/").strip()
    while raw.startswith("./"):
        raw = raw[2:]
    return posixpath.normpath(raw) if raw else ""


def _looks_binary(raw: bytes) -> bool:
    return b"\x00" in raw[:8192]


def _depth_delta(line: str) -> int:
    # 只做轻量花括号计数；字符串/注释里的花括号可能造成偏差，只用于作用域近似
    return line.count("{") - line.count("}")


# ---- 符号抽取 ----

def _py_symbols(text: str) -> list[CodeSymbol]:
    tree = ast.parse(text)
    out: list[CodeSymbol] = []

    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.class_stack: list[str] = []

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            out.append(CodeSymbol(node.name, "class", "", node.lineno,
                                  ".".join(self.class_stack)))
            self.class_stack.append(node.name)
            self.generic_visit(node)
            self.class_stack.pop()

        def _func(self, node) -> None:
            out.append(CodeSymbol(node.name, "method" if self.class_stack else "function",
                                  "", node.lineno, ".".join(self.class_stack)))
            self.generic_visit(node)

        visit_FunctionDef = _func
        visit_AsyncFunctionDef = _func

    Visitor().visit(tree)
    return out[:MAX_SYMBOLS_PER_FILE]


def _py_imports(text: str) -> list[str]:
    tree = ast.parse(text)
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * int(node.level or 0)
            if node.module:
                mods.add(prefix + node.module)
            elif prefix:
                mods.add(prefix)
    return sorted(mods)


def _scoped_symbols(text: str, *, class_re: re.Pattern, method_re: re.Pattern,
                    extra_top_re: re.Pattern | None = None,
                    top_func_re: re.Pattern | None = None) -> list[CodeSymbol]:
    """通用花括号语言符号扫描：类作用域 + 类内方法。"""
    out: list[CodeSymbol] = []
    scopes: list[tuple[str, int]] = []
    depth = 0
    pending: str | None = None
    for idx, line in enumerate(text.splitlines(), 1):
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
        m_class = class_re.match(line)
        if m_class:
            name = m_class.group(1)
            out.append(CodeSymbol(name, "class", "", idx, scopes[-1][0] if scopes else ""))
            pending = name
        elif extra_top_re is not None:
            m_extra = extra_top_re.match(line)
            if m_extra:
                out.append(CodeSymbol(m_extra.group(1), "class", "", idx,
                                      scopes[-1][0] if scopes else ""))
                pending = m_extra.group(1)
        if scopes:
            m_method = method_re.match(line)
            if m_method and m_method.group(1) not in _METHOD_KEYWORDS:
                out.append(CodeSymbol(m_method.group(1), "method", "", idx, scopes[-1][0]))
        elif top_func_re is not None:
            m_func = top_func_re.match(line)
            if m_func and m_func.group(1) not in _METHOD_KEYWORDS:
                out.append(CodeSymbol(m_func.group(1), "function", "", idx))
        open_now = "{" in line
        if pending and open_now:
            scopes.append((pending, depth))
            pending = None
        depth += _depth_delta(line)
        while scopes and depth <= scopes[-1][1]:
            scopes.pop()
    return out


def _js_symbols(text: str) -> list[CodeSymbol]:
    out: list[CodeSymbol] = []
    scopes: list[tuple[str, int]] = []
    depth = 0
    pending: str | None = None
    for idx, line in enumerate(text.splitlines(), 1):
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
        m_class = _JS_CLASS_RE.match(line)
        m_func = _JS_FUNC_RE.match(line)
        m_arrow = _JS_ARROW_RE.match(line)
        if m_class:
            name = m_class.group(1)
            out.append(CodeSymbol(name, "class", "", idx, scopes[-1][0] if scopes else ""))
            pending = name
        elif m_func:
            out.append(CodeSymbol(m_func.group(1), "function", "", idx,
                                  scopes[-1][0] if scopes else ""))
        elif m_arrow:
            out.append(CodeSymbol(m_arrow.group(1), "function", "", idx,
                                  scopes[-1][0] if scopes else ""))
        elif scopes:
            m_method = _JS_METHOD_RE.match(line)
            if m_method and m_method.group(1) not in _METHOD_KEYWORDS:
                out.append(CodeSymbol(m_method.group(1), "method", "", idx, scopes[-1][0]))
        if pending and "{" in line:
            scopes.append((pending, depth))
            pending = None
        depth += _depth_delta(line)
        while scopes and depth <= scopes[-1][1]:
            scopes.pop()
    return out


def _js_imports(text: str) -> list[str]:
    return sorted({m.group(1) for m in _JS_IMPORT_RE.finditer(text)})


def _go_symbols(text: str) -> list[CodeSymbol]:
    out: list[CodeSymbol] = []
    for idx, line in enumerate(text.splitlines(), 1):
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
        m_type = _GO_TYPE_RE.match(line)
        if m_type:
            kind = "class"
            out.append(CodeSymbol(m_type.group(1), kind, "", idx))
            continue
        m_func = _GO_FUNC_RE.match(line)
        if m_func:
            recv, name = m_func.group(1) or "", m_func.group(2)
            out.append(CodeSymbol(name, "method" if recv else "function", "", idx, recv))
    return out


def _go_imports(text: str) -> list[str]:
    mods: set[str] = set()
    in_block = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("import ("):
            in_block = True
            continue
        if in_block and stripped == ")":
            in_block = False
            continue
        m = _GO_IMPORT_LINE_RE.match(line)
        if m and (in_block or stripped.startswith("import ")):
            mods.add(m.group(1))
    return sorted(mods)


def _rust_symbols(text: str) -> list[CodeSymbol]:
    out: list[CodeSymbol] = []
    impl_stack: list[tuple[str, int]] = []
    depth = 0
    for idx, line in enumerate(text.splitlines(), 1):
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
        m_type = _RS_TYPE_RE.match(line)
        m_impl = _RS_IMPL_RE.match(line)
        m_fn = _RS_FN_RE.match(line)
        if m_type:
            out.append(CodeSymbol(m_type.group(1), "class", "", idx))
            if "{" in line:
                impl_stack.append((m_type.group(1), depth))
        elif m_impl:
            name = m_impl.group(1)
            if "{" in line:
                impl_stack.append((name, depth))
        elif m_fn:
            scope = impl_stack[-1][0] if impl_stack else ""
            out.append(CodeSymbol(m_fn.group(1), "method" if scope else "function",
                                  "", idx, scope))
        depth += _depth_delta(line)
        while impl_stack and depth <= impl_stack[-1][1]:
            impl_stack.pop()
    return out


def _rust_imports(text: str) -> list[str]:
    mods: set[str] = set()
    for line in text.splitlines():
        m = _RS_IMPORT_RE.match(line)
        if m:
            raw = m.group(1).strip()
            raw = re.sub(r"\s+as\s+\w+$", "", raw)
            mods.add(raw)
            continue
        m = _RS_MOD_RE.match(line)
        if m:
            mods.add(f"mod::{m.group(1)}")
    return sorted(mods)


def _cs_symbols(text: str) -> list[CodeSymbol]:
    return _scoped_symbols(text, class_re=_CS_TYPE_RE, method_re=_CS_METHOD_RE)


def _cs_imports(text: str) -> list[str]:
    return sorted({m.group(1) for line in text.splitlines()
                   if (m := _CS_USING_RE.match(line))})


def _jvm_symbols(text: str) -> list[CodeSymbol]:
    return _scoped_symbols(text, class_re=_JVM_TYPE_RE, method_re=_JVM_METHOD_RE)


def _jvm_imports(text: str) -> list[str]:
    return sorted({m.group(1) for line in text.splitlines()
                   if (m := _JVM_IMPORT_RE.match(line))})


def _c_cpp_symbols(text: str) -> list[CodeSymbol]:
    out: list[CodeSymbol] = []
    scopes: list[tuple[str, int]] = []
    depth = 0
    for idx, line in enumerate(text.splitlines(), 1):
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
        m_type = _C_CPP_TYPE_RE.match(line)
        if m_type:
            name = m_type.group(1)
            out.append(CodeSymbol(name, "class", "", idx, scopes[-1][0] if scopes else ""))
            if "{" in line:
                scopes.append((name, depth))
            depth += _depth_delta(line)
            while scopes and depth <= scopes[-1][1]:
                scopes.pop()
            continue
        m_func = _C_CPP_FUNC_RE.match(line)
        if m_func and m_func.group(1) not in _METHOD_KEYWORDS:
            scope = scopes[-1][0] if scopes else ""
            out.append(CodeSymbol(m_func.group(1), "method" if scope else "function",
                                  "", idx, scope))
        depth += _depth_delta(line)
        while scopes and depth <= scopes[-1][1]:
            scopes.pop()
    return out


def _php_symbols(text: str) -> list[CodeSymbol]:
    return _scoped_symbols(text, class_re=_PHP_TYPE_RE, method_re=_PHP_FUNC_RE,
                           top_func_re=_PHP_FUNC_RE)


def _swift_symbols(text: str) -> list[CodeSymbol]:
    return _scoped_symbols(text, class_re=_SWIFT_TYPE_RE, method_re=_SWIFT_FUNC_RE,
                           top_func_re=_SWIFT_FUNC_RE)


def _scala_symbols(text: str) -> list[CodeSymbol]:
    return _scoped_symbols(text, class_re=_SCALA_TYPE_RE, method_re=_SCALA_DEF_RE,
                           top_func_re=_SCALA_DEF_RE)


def _kotlin_symbols(text: str) -> list[CodeSymbol]:
    return _scoped_symbols(text, class_re=_KOTLIN_TYPE_RE, method_re=_KOTLIN_FUN_RE,
                           top_func_re=_KOTLIN_FUN_RE)


def _dart_symbols(text: str) -> list[CodeSymbol]:
    return _scoped_symbols(text, class_re=_DART_TYPE_RE, method_re=_DART_FUNC_RE,
                           top_func_re=_DART_FUNC_RE)


def _objective_c_symbols(text: str) -> list[CodeSymbol]:
    out: list[CodeSymbol] = []
    scope = ""
    for idx, line in enumerate(text.splitlines(), 1):
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
        m_type = _OBJC_TYPE_RE.match(line)
        if m_type:
            scope = m_type.group(1)
            out.append(CodeSymbol(scope, "class", "", idx))
            continue
        if line.strip() == "@end":
            scope = ""
            continue
        m_method = _OBJC_METHOD_RE.match(line)
        if m_method:
            out.append(CodeSymbol(m_method.group(1), "method", "", idx, scope))
    return out


def _ruby_symbols(text: str) -> list[CodeSymbol]:
    out: list[CodeSymbol] = []
    scopes: list[tuple[str, int]] = []
    for idx, line in enumerate(text.splitlines(), 1):
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        while scopes and indent <= scopes[-1][1] and stripped == "end":
            scopes.pop()
        m_type = _RUBY_TYPE_RE.match(line)
        if m_type:
            name = m_type.group(1)
            out.append(CodeSymbol(name, "class", "", idx, scopes[-1][0] if scopes else ""))
            scopes.append((name, indent))
            continue
        m_def = _RUBY_DEF_RE.match(line)
        if m_def:
            scope = scopes[-1][0] if scopes else ""
            out.append(CodeSymbol(m_def.group(1), "method" if scope else "function",
                                  "", idx, scope))
        while scopes and stripped == "end" and indent <= scopes[-1][1]:
            scopes.pop()
    return out


def _lua_symbols(text: str) -> list[CodeSymbol]:
    out: list[CodeSymbol] = []
    for idx, line in enumerate(text.splitlines(), 1):
        m = _LUA_FUNC_RE.match(line)
        if m:
            name = m.group(1)
            scope, _, short = name.rpartition(".")
            if not scope:
                scope, _, short = name.rpartition(":")
            out.append(CodeSymbol(short or name, "method" if scope else "function",
                                  "", idx, scope))
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
    return out


def _perl_symbols(text: str) -> list[CodeSymbol]:
    return [CodeSymbol(m.group(1), "function", "", idx)
            for idx, line in enumerate(text.splitlines(), 1)
            if (m := _PERL_SUB_RE.match(line))][:MAX_SYMBOLS_PER_FILE]


def _elixir_symbols(text: str) -> list[CodeSymbol]:
    out: list[CodeSymbol] = []
    scope = ""
    for idx, line in enumerate(text.splitlines(), 1):
        m_module = _ELIXIR_MODULE_RE.match(line)
        if m_module:
            scope = m_module.group(1)
            out.append(CodeSymbol(scope, "class", "", idx))
            continue
        m_def = _ELIXIR_DEF_RE.match(line)
        if m_def:
            out.append(CodeSymbol(m_def.group(1), "method" if scope else "function",
                                  "", idx, scope))
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
    return out


def _fs_symbols(text: str) -> list[CodeSymbol]:
    out: list[CodeSymbol] = []
    scope = ""
    for idx, line in enumerate(text.splitlines(), 1):
        m_type = _FS_TYPE_RE.match(line)
        if m_type:
            scope = m_type.group(1)
            out.append(CodeSymbol(scope, "class", "", idx))
            continue
        m_let = _FS_LET_RE.match(line)
        if m_let:
            out.append(CodeSymbol(m_let.group(1), "function", "", idx, scope))
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
    return out


def _r_symbols(text: str) -> list[CodeSymbol]:
    out: list[CodeSymbol] = []
    for idx, line in enumerate(text.splitlines(), 1):
        m = _R_FUNC_RE.match(line)
        if m:
            out.append(CodeSymbol(m.group(1), "function", "", idx))
        if len(out) >= MAX_SYMBOLS_PER_FILE:
            break
    return out


def _groovy_symbols(text: str) -> list[CodeSymbol]:
    return _scoped_symbols(text, class_re=_JVM_TYPE_RE, method_re=_JVM_METHOD_RE,
                           top_func_re=_JVM_METHOD_RE)


def _c_imports(text: str) -> list[str]:
    return sorted({m.group(1) for line in text.splitlines()
                   if (m := _C_INCLUDE_RE.match(line))})


def _php_imports(text: str) -> list[str]:
    out = {m.group(1).strip().replace("\\", "/")
           for line in text.splitlines() if (m := _PHP_USE_RE.match(line))}
    out.update(m.group(1) for m in _PHP_REQUIRE_RE.finditer(text))
    return sorted(out)


def _ruby_imports(text: str) -> list[str]:
    return sorted({m.group(1) for line in text.splitlines()
                   if (m := _RUBY_REQUIRE_RE.match(line))})


def _swift_imports(text: str) -> list[str]:
    return sorted({m.group(1) for line in text.splitlines()
                   if (m := _SWIFT_IMPORT_RE.match(line))})


def _scala_imports(text: str) -> list[str]:
    out = set()
    for line in text.splitlines():
        m = _SCALA_IMPORT_RE.match(line)
        if m:
            out.add(m.group(1).replace("{", "").replace("}", "").strip("._"))
    return sorted(out)


def _dart_imports(text: str) -> list[str]:
    return sorted({m.group(1) for line in text.splitlines()
                   if (m := _DART_IMPORT_RE.match(line))})


def _lua_imports(text: str) -> list[str]:
    return sorted({m.group(1) for m in _LUA_REQUIRE_RE.finditer(text)})


def _perl_imports(text: str) -> list[str]:
    return sorted({m.group(1).replace("::", "/") for line in text.splitlines()
                   if (m := _PERL_USE_RE.match(line))})


def _elixir_imports(text: str) -> list[str]:
    return sorted({m.group(1) for line in text.splitlines()
                   if (m := _ELIXIR_IMPORT_RE.match(line))})


def _fs_imports(text: str) -> list[str]:
    return sorted({m.group(1) for line in text.splitlines()
                   if (m := _FS_OPEN_RE.match(line))})


def _r_imports(text: str) -> list[str]:
    return sorted({m.group(1) for line in text.splitlines()
                   if (m := _R_SOURCE_RE.match(line))})


def _groovy_imports(text: str) -> list[str]:
    return sorted({m.group(1) for line in text.splitlines()
                   if (m := _GROOVY_IMPORT_RE.match(line))})


def _symbols_for(path: Path, text: str) -> list[CodeSymbol]:
    suffix = path.suffix.lower()
    try:
        if suffix in _PY_SUFFIXES:
            syms = _py_symbols(text)
        elif suffix in _JS_SUFFIXES:
            syms = _js_symbols(text)
        elif suffix in _GO_SUFFIXES:
            syms = _go_symbols(text)
        elif suffix in _RS_SUFFIXES:
            syms = _rust_symbols(text)
        elif suffix in _CS_SUFFIXES:
            syms = _cs_symbols(text)
        elif suffix in _JVM_SUFFIXES:
            syms = _kotlin_symbols(text) if suffix in (".kt", ".kts") else _jvm_symbols(text)
        elif suffix in _C_CPP_SUFFIXES:
            syms = (_objective_c_symbols(text) if suffix in (".m", ".mm")
                    else _c_cpp_symbols(text))
        elif suffix in _PHP_SUFFIXES:
            syms = _php_symbols(text)
        elif suffix in _RUBY_SUFFIXES:
            syms = _ruby_symbols(text)
        elif suffix in _SWIFT_SUFFIXES:
            syms = _swift_symbols(text)
        elif suffix in _SCALA_SUFFIXES:
            syms = _scala_symbols(text)
        elif suffix in _DART_SUFFIXES:
            syms = _dart_symbols(text)
        elif suffix in _LUA_SUFFIXES:
            syms = _lua_symbols(text)
        elif suffix in _PERL_SUFFIXES:
            syms = _perl_symbols(text)
        elif suffix in _ELIXIR_SUFFIXES:
            syms = _elixir_symbols(text)
        elif suffix in _FS_SUFFIXES:
            syms = _fs_symbols(text)
        elif suffix in _R_SUFFIXES:
            syms = _r_symbols(text)
        elif suffix in _GROOVY_SUFFIXES:
            syms = _groovy_symbols(text)
        else:
            syms = []
    except (SyntaxError, ValueError, RecursionError):
        syms = []
    for sym in syms:
        sym.file = ""
    return syms[:MAX_SYMBOLS_PER_FILE]


def _imports_for(path: Path, text: str) -> list[str]:
    suffix = path.suffix.lower()
    try:
        if suffix in _PY_SUFFIXES:
            return _py_imports(text)
        if suffix in _JS_SUFFIXES:
            return _js_imports(text)
        if suffix in _GO_SUFFIXES:
            return _go_imports(text)
        if suffix in _RS_SUFFIXES:
            return _rust_imports(text)
        if suffix in _CS_SUFFIXES:
            return _cs_imports(text)
        if suffix in _JVM_SUFFIXES:
            return _jvm_imports(text)
        if suffix in _C_CPP_SUFFIXES:
            return _c_imports(text)
        if suffix in _PHP_SUFFIXES:
            return _php_imports(text)
        if suffix in _RUBY_SUFFIXES:
            return _ruby_imports(text)
        if suffix in _SWIFT_SUFFIXES:
            return _swift_imports(text)
        if suffix in _SCALA_SUFFIXES:
            return _scala_imports(text)
        if suffix in _DART_SUFFIXES:
            return _dart_imports(text)
        if suffix in _LUA_SUFFIXES:
            return _lua_imports(text)
        if suffix in _PERL_SUFFIXES:
            return _perl_imports(text)
        if suffix in _ELIXIR_SUFFIXES:
            return _elixir_imports(text)
        if suffix in _FS_SUFFIXES:
            return _fs_imports(text)
        if suffix in _R_SUFFIXES:
            return _r_imports(text)
        if suffix in _GROOVY_SUFFIXES:
            return _groovy_imports(text)
    except (SyntaxError, ValueError, RecursionError):
        return []
    return []


# ---- 导入依赖图 ----

def _candidate_paths(rel: str, suffixes: tuple[str, ...]) -> list[str]:
    base = _norm_rel(rel)
    out = [base]
    for suffix in suffixes:
        out.append(base + suffix)
        out.append(posixpath.join(base, "index" + suffix))
    return out


def _resolve_import_targets(src: CodeFile, spec: str,
                            by_path: dict[str, CodeFile],
                            dir_files: dict[str, list[str]]) -> list[str]:
    raw = str(spec or "").strip()
    if not raw:
        return []
    lang = src.lang
    src_dir = posixpath.dirname(src.path)
    candidates: list[str] = []
    if lang in ("javascript", "typescript", "vue"):
        if not raw.startswith("."):
            return []
        base = posixpath.normpath(posixpath.join(src_dir, raw))
        candidates = _candidate_paths(base, (".ts", ".tsx", ".js", ".jsx", ".mjs",
                                             ".cjs", ".vue", ".json"))
    elif lang == "python":
        if raw.startswith("."):
            dots = len(raw) - len(raw.lstrip("."))
            rest = raw.lstrip(".").replace(".", "/")
            base_dir = src_dir
            for _ in range(max(0, dots - 1)):
                base_dir = posixpath.dirname(base_dir)
            base = posixpath.normpath(posixpath.join(base_dir, rest)) if rest else base_dir
        else:
            base = raw.replace(".", "/")
        candidates = _candidate_paths(base, (".py", ".pyi"))
    elif lang == "go":
        rel = raw.replace("\\", "/")
        candidates = [rel + ".go", rel + "/index.go"]
        for path in by_path:
            if path == rel or path.endswith("/" + rel):
                candidates.append(path)
            elif path.startswith(rel.rstrip("/") + "/"):
                candidates.append(path)
        # Go import 路径通常是模块前缀 + 包目录；按目录尾段匹配本地包
        for folder, paths in dir_files.items():
            if (folder == rel or folder.endswith("/" + rel)
                    or rel.endswith("/" + folder)
                    or rel.endswith("/" + folder.rsplit("/", 1)[-1])):
                candidates.extend(paths)
    elif lang == "rust":
        rel = raw.replace("crate::", "").replace("self::", "").replace("super::", "")
        rel = rel.replace("::", "/")
        if raw.startswith("mod::"):
            name = raw.split("::", 1)[1]
            base = posixpath.join(src_dir, name)
            candidates = [base + ".rs", posixpath.join(base, "mod.rs")]
        else:
            candidates = _candidate_paths(posixpath.join("src", rel), (".rs",))
            candidates += _candidate_paths(posixpath.join(src_dir, rel), (".rs",))
            candidates.append(posixpath.join("src", rel, "mod.rs"))
    elif lang in ("c", "cpp", "objective-c"):
        if raw.startswith("<"):
            return []
        base = posixpath.normpath(posixpath.join(src_dir, raw))
        candidates = _candidate_paths(base, (".h", ".hpp", ".hh", ".hxx", ".c",
                                             ".cc", ".cpp", ".cxx"))
        candidates += [p for p in by_path if p.endswith("/" + _norm_rel(raw))]
    elif lang == "php":
        rel = raw.replace("\\", "/").replace(".", "/")
        candidates = _candidate_paths(rel, (".php", ".phtml"))
        candidates += [p for p in by_path if p.endswith("/" + _norm_rel(raw))]
    elif lang == "ruby":
        rel = raw.replace(".", "/")
        candidates = _candidate_paths(rel, (".rb",))
        candidates += _candidate_paths(posixpath.join(src_dir, rel), (".rb",))
    elif lang == "dart":
        rel = raw.replace("package:", "").replace(":", "/")
        candidates = _candidate_paths(rel, (".dart",))
        candidates += _candidate_paths(posixpath.join(src_dir, rel), (".dart",))
    elif lang == "lua":
        rel = raw.replace(".", "/")
        candidates = _candidate_paths(rel, (".lua",))
        candidates += _candidate_paths(posixpath.join(src_dir, rel), (".lua",))
    elif lang == "perl":
        rel = raw.replace("::", "/")
        candidates = _candidate_paths(rel, (".pm", ".pl"))
    elif lang in ("swift", "scala", "fsharp", "elixir", "groovy"):
        rel = raw.replace(".", "/").replace("::", "/")
        suffixes = {"swift": (".swift",), "scala": (".scala",),
                    "fsharp": (".fs",), "elixir": (".ex", ".exs"),
                    "groovy": (".groovy",)}[lang]
        candidates = _candidate_paths(rel, suffixes)
        tail = rel.rsplit("/", 1)[-1]
        candidates += [p for p in by_path
                       if p.endswith("/" + tail + suffixes[0])]
    elif lang == "r":
        base = posixpath.normpath(posixpath.join(src_dir, raw))
        candidates = [base, base + ".R", base + ".r"]
    elif lang == "csharp":
        rel = raw.replace(".", "/")
        candidates = [rel + ".cs"]
        for path in by_path:
            if path.endswith("/" + rel + ".cs") or path == rel + ".cs":
                candidates.append(path)
        # namespace 尾段（如 Demo.Services → Services.cs / 目录）做保守匹配
        tail = rel.rsplit("/", 1)[-1]
        for path in by_path:
            if path.endswith("/" + tail + ".cs"):
                candidates.append(path)
    elif lang in ("java", "kotlin"):
        rel = raw.replace(".", "/")
        candidates = _candidate_paths(rel, (".java", ".kt"))
        for path in by_path:
            if path.endswith("/" + rel + ".java") or path.endswith("/" + rel + ".kt"):
                candidates.append(path)
            # 测试/扁平布局：按类名尾段兜底
            if path.endswith("/" + rel.rsplit("/", 1)[-1] + ".java") or \
                    path.endswith("/" + rel.rsplit("/", 1)[-1] + ".kt"):
                candidates.append(path)
    else:
        return []

    found: list[str] = []
    for cand in candidates:
        cand = _norm_rel(cand)
        if cand in by_path:
            found.append(cand)
            continue
        if cand in dir_files:
            found.extend(dir_files[cand])
    # 去重保序
    return list(dict.fromkeys(found))


def _build_edges(files: list[CodeFile]) -> list[dict]:
    by_path = {f.path: f for f in files}
    dir_files: dict[str, list[str]] = {}
    for f in files:
        parent = posixpath.dirname(f.path)
        while parent:
            dir_files.setdefault(parent, []).append(f.path)
            parent = posixpath.dirname(parent)
    edges: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for f in files:
        for spec in f.imports:
            for target in _resolve_import_targets(f, spec, by_path, dir_files):
                if target == f.path:
                    continue
                key = (f.path, target, spec)
                if key in seen:
                    continue
                seen.add(key)
                edges.append({"from": f.path, "to": target, "spec": spec})
    edges.sort(key=lambda e: (e["from"], e["to"], e["spec"]))
    return edges


# ---- 构建与缓存 ----

def _cache_path(cache_dir: Path, root: Path, max_files: int, max_file_kb: int) -> Path:
    key = hashlib.sha256(f"{root}|{max_files}|{max_file_kb}".encode()).hexdigest()[:16]
    return Path(cache_dir) / "code_graph" / f"{key}.json"


def _load_cached(path: Path, root: Path, max_files: int,
                 max_file_kb: int) -> dict[str, CodeFile]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if (int(data.get("version") or 0) != CACHE_VERSION
            or _norm_rel(data.get("root") or "") != _norm_rel(root)
            or int(data.get("max_files") or 0) != max_files
            or int(data.get("max_file_kb") or 0) != max_file_kb):
        return {}
    out: dict[str, CodeFile] = {}
    for raw in data.get("files") or []:
        try:
            f = CodeFile.from_dict(raw)
        except (TypeError, ValueError):
            continue
        if f.path:
            out[f.path] = f
    return out


def _save_cache(path: Path, graph: CodeGraph, max_files: int,
                max_file_kb: int) -> None:
    payload = graph.to_dict()
    payload.update({"max_files": max_files, "max_file_kb": max_file_kb})
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def build_code_graph(root: Path, *, max_files: int = MAX_FILES_DEFAULT,
                     max_file_kb: int = MAX_FILE_KB_DEFAULT,
                     cache_dir: Path | str | None = None) -> CodeGraph:
    """全量扫描并建立索引；有 cache_dir 时按文件 mtime/size 增量复用。"""
    root = Path(root).resolve()
    max_files = max(1, int(max_files))
    max_file_kb = max(1, int(max_file_kb))
    graph = CodeGraph(root=str(root))
    cache_path = _cache_path(Path(cache_dir), root, max_files, max_file_kb) if cache_dir else None
    cached = _load_cached(cache_path, root, max_files, max_file_kb) if cache_path else {}
    cap_bytes = max_file_kb * 1024

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS
                             and not d.startswith(".git"))
        if not dirnames and not filenames:
            continue
        for name in sorted(filenames):
            if len(graph.files) >= max_files:
                graph.truncated = True
                break
            path = Path(dirpath) / name
            suffix = path.suffix.lower()
            if suffix not in _TEXT_SUFFIXES and suffix not in _CODE_SUFFIXES:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size > cap_bytes:
                continue
            rel = path.relative_to(root).as_posix()
            old = cached.get(rel)
            if (old is not None and old.mtime_ns == stat.st_mtime_ns
                    and old.size == stat.st_size):
                graph.files.append(old)
                graph.cache_hits += 1
                continue
            graph.cache_misses += 1
            try:
                raw = path.read_bytes()
            except OSError:
                continue
            if _looks_binary(raw):
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("utf-8", errors="replace")
            symbols = _symbols_for(path, text)
            for sym in symbols:
                sym.file = rel
            imports = _imports_for(path, text)
            graph.files.append(CodeFile(
                path=rel, lang=_lang_of(path), size=stat.st_size,
                symbols=symbols, imports=imports, mtime_ns=stat.st_mtime_ns))
        if graph.truncated:
            break
    graph.edges = _build_edges(graph.files)
    if cache_path is not None:
        _save_cache(cache_path, graph, max_files, max_file_kb)
    return graph


# ---- 输出格式化 ----

def _edge_line(edge: dict) -> str:
    return f"- {edge.get('from')} -> {edge.get('to')}  ({edge.get('spec')})"


def format_outline(graph: CodeGraph, limit: int = 20) -> str:
    outline = graph.outline(limit=limit)
    stats = outline["stats"]
    langs = "、".join(f"{k} {v}" for k, v in stats["languages"].items()) or "无"
    lines = [f"代码图谱：{stats['files']} 个文件，{stats['symbols']} 个符号"
             f"（{stats['scoped_symbols']} 个带作用域），{stats['imports']} 条本地导入边"
             f"（{langs}）"
             + ("（已达文件上限，索引不完整）" if stats["truncated"] else ""),
             "顶层目录（文件数）："]
    for item in outline["dirs"]:
        lines.append(f"- {item['dir']}/  {item['files']} 个文件")
    lines.append("提示：用 query 查符号/文件名，先锁定候选文件再 read_file；"
                 "用 imports/dependents 查文件依赖；不要在未查询前全仓 grep/逐个读取。")
    return "\n".join(lines)


def format_query(graph: CodeGraph, query: str, kind: str = "auto",
                 limit: int = 20) -> str:
    if kind in ("imports", "dependents"):
        target = _norm_rel(query)
        if not target:
            return "错误：imports/dependents 查询需要提供文件路径。"
        edges = (graph.dependencies(target) if kind == "imports"
                 else graph.dependents(target))
        if not edges:
            return (f"代码图谱未找到 `{target}` 的"
                    + ("本地导入" if kind == "imports" else "反向依赖")
                    + "（未解析到同仓库文件；外部依赖不建边）。")
        title = "导入" if kind == "imports" else "被依赖"
        lines = [f"代码图谱依赖查询 `{target}`（{title}，{len(edges)} 条）："]
        lines.extend(_edge_line(e) for e in edges)
        return "\n".join(lines)
    hits = graph.query(query, kind=kind, limit=limit)
    if not hits:
        return (f"代码图谱未找到 `{query}`（{graph.file_count} 个文件已索引）。"
                "可换更短关键词，或直接用 find_files/grep 兜底。")
    files = {h["file"] for h in hits}
    lines = [f"代码图谱查询 `{query}`：{len(hits)} 处命中，涉及 {len(files)} 个文件；"
             "建议只读取下列文件，不要全仓展开。"]
    for hit in hits:
        loc = hit["file"] + (f":{hit['line']}" if hit.get("line") else "")
        label = (f"{hit['kind']} {hit.get('qualified') or hit['symbol']}"
                 if hit.get("symbol") else "文件")
        lines.append(f"- {loc}  [{label}]")
    return "\n".join(lines)
