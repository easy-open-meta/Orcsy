"""代码图谱数据模型与常量：CodeSymbol/CodeFile/CodeGraph、语言后缀与正则、路径与深度辅助。"""

from __future__ import annotations

import json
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
    def from_dict(cls, data: dict) -> CodeFile:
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
    def from_dict(cls, data: dict) -> CodeGraph:
        return cls(
            root=str(data.get("root") or ""),
            truncated=bool(data.get("truncated")),
            skipped_dirs=int(data.get("skipped_dirs") or 0),
            built_at=float(data.get("built_at") or time.time()),
            files=[CodeFile.from_dict(f) for f in data.get("files") or []],
            edges=[dict(e) for e in data.get("edges") or [] if isinstance(e, dict)],
        )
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


__all__ = [
    "MAX_FILES_DEFAULT",
    "MAX_FILE_KB_DEFAULT",
    "MAX_SYMBOLS_PER_FILE",
    "MAX_QUERY_LIMIT",
    "CACHE_VERSION",
    "_SKIP_DIRS",
    "_CODE_SUFFIXES",
    "_TEXT_SUFFIXES",
    "_PY_SUFFIXES",
    "_JS_SUFFIXES",
    "_GO_SUFFIXES",
    "_RS_SUFFIXES",
    "_CS_SUFFIXES",
    "_JVM_SUFFIXES",
    "_C_CPP_SUFFIXES",
    "_PHP_SUFFIXES",
    "_RUBY_SUFFIXES",
    "_SWIFT_SUFFIXES",
    "_SCALA_SUFFIXES",
    "_DART_SUFFIXES",
    "_LUA_SUFFIXES",
    "_PERL_SUFFIXES",
    "_ELIXIR_SUFFIXES",
    "_FS_SUFFIXES",
    "_R_SUFFIXES",
    "_GROOVY_SUFFIXES",
    "_JS_CLASS_RE",
    "_JS_FUNC_RE",
    "_JS_ARROW_RE",
    "_JS_METHOD_RE",
    "_JS_IMPORT_RE",
    "_GO_TYPE_RE",
    "_GO_FUNC_RE",
    "_GO_IMPORT_LINE_RE",
    "_RS_TYPE_RE",
    "_RS_IMPL_RE",
    "_RS_FN_RE",
    "_RS_IMPORT_RE",
    "_RS_MOD_RE",
    "_CS_TYPE_RE",
    "_CS_METHOD_RE",
    "_CS_USING_RE",
    "_JVM_TYPE_RE",
    "_JVM_METHOD_RE",
    "_JVM_IMPORT_RE",
    "_C_CPP_TYPE_RE",
    "_C_CPP_NAMESPACE_RE",
    "_C_CPP_FUNC_RE",
    "_PHP_TYPE_RE",
    "_PHP_FUNC_RE",
    "_RUBY_TYPE_RE",
    "_RUBY_DEF_RE",
    "_SWIFT_TYPE_RE",
    "_SWIFT_FUNC_RE",
    "_SCALA_TYPE_RE",
    "_SCALA_DEF_RE",
    "_KOTLIN_TYPE_RE",
    "_KOTLIN_FUN_RE",
    "_DART_TYPE_RE",
    "_DART_FUNC_RE",
    "_OBJC_TYPE_RE",
    "_OBJC_METHOD_RE",
    "_LUA_FUNC_RE",
    "_PERL_SUB_RE",
    "_ELIXIR_MODULE_RE",
    "_ELIXIR_DEF_RE",
    "_FS_TYPE_RE",
    "_FS_LET_RE",
    "_R_FUNC_RE",
    "_C_INCLUDE_RE",
    "_PHP_USE_RE",
    "_PHP_REQUIRE_RE",
    "_RUBY_REQUIRE_RE",
    "_SWIFT_IMPORT_RE",
    "_SCALA_IMPORT_RE",
    "_DART_IMPORT_RE",
    "_LUA_REQUIRE_RE",
    "_PERL_USE_RE",
    "_ELIXIR_IMPORT_RE",
    "_FS_OPEN_RE",
    "_R_SOURCE_RE",
    "_GROOVY_IMPORT_RE",
    "_METHOD_KEYWORDS",
    "CodeSymbol",
    "CodeFile",
    "CodeGraph",
    "_norm_rel",
    "_looks_binary",
    "_depth_delta",
]
