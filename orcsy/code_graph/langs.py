"""代码图谱多语言符号/导入抽取器（Python AST 与 JS/TS/Go/Rust/C#/Java/C/C++ 等正则解析）。"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from orcsy.code_graph.model import (
    _C_CPP_FUNC_RE,
    _C_CPP_SUFFIXES,
    _C_CPP_TYPE_RE,
    _C_INCLUDE_RE,
    _CS_METHOD_RE,
    _CS_SUFFIXES,
    _CS_TYPE_RE,
    _CS_USING_RE,
    _DART_FUNC_RE,
    _DART_IMPORT_RE,
    _DART_SUFFIXES,
    _DART_TYPE_RE,
    _ELIXIR_DEF_RE,
    _ELIXIR_IMPORT_RE,
    _ELIXIR_MODULE_RE,
    _ELIXIR_SUFFIXES,
    _FS_LET_RE,
    _FS_OPEN_RE,
    _FS_SUFFIXES,
    _FS_TYPE_RE,
    _GO_FUNC_RE,
    _GO_IMPORT_LINE_RE,
    _GO_SUFFIXES,
    _GO_TYPE_RE,
    _GROOVY_IMPORT_RE,
    _GROOVY_SUFFIXES,
    _JS_ARROW_RE,
    _JS_CLASS_RE,
    _JS_FUNC_RE,
    _JS_IMPORT_RE,
    _JS_METHOD_RE,
    _JS_SUFFIXES,
    _JVM_IMPORT_RE,
    _JVM_METHOD_RE,
    _JVM_SUFFIXES,
    _JVM_TYPE_RE,
    _KOTLIN_FUN_RE,
    _KOTLIN_TYPE_RE,
    _LUA_FUNC_RE,
    _LUA_REQUIRE_RE,
    _LUA_SUFFIXES,
    _METHOD_KEYWORDS,
    _OBJC_METHOD_RE,
    _OBJC_TYPE_RE,
    _PERL_SUB_RE,
    _PERL_SUFFIXES,
    _PERL_USE_RE,
    _PHP_FUNC_RE,
    _PHP_REQUIRE_RE,
    _PHP_SUFFIXES,
    _PHP_TYPE_RE,
    _PHP_USE_RE,
    _PY_SUFFIXES,
    _R_FUNC_RE,
    _R_SOURCE_RE,
    _R_SUFFIXES,
    _RS_FN_RE,
    _RS_IMPL_RE,
    _RS_IMPORT_RE,
    _RS_MOD_RE,
    _RS_SUFFIXES,
    _RS_TYPE_RE,
    _RUBY_DEF_RE,
    _RUBY_REQUIRE_RE,
    _RUBY_SUFFIXES,
    _RUBY_TYPE_RE,
    _SCALA_DEF_RE,
    _SCALA_IMPORT_RE,
    _SCALA_SUFFIXES,
    _SCALA_TYPE_RE,
    _SWIFT_FUNC_RE,
    _SWIFT_IMPORT_RE,
    _SWIFT_SUFFIXES,
    _SWIFT_TYPE_RE,
    MAX_SYMBOLS_PER_FILE,
    CodeSymbol,
    _depth_delta,
)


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


__all__ = [
    "_lang_of",
    "_py_symbols",
    "_py_imports",
    "_scoped_symbols",
    "_js_symbols",
    "_js_imports",
    "_go_symbols",
    "_go_imports",
    "_rust_symbols",
    "_rust_imports",
    "_cs_symbols",
    "_cs_imports",
    "_jvm_symbols",
    "_jvm_imports",
    "_c_cpp_symbols",
    "_php_symbols",
    "_swift_symbols",
    "_scala_symbols",
    "_kotlin_symbols",
    "_dart_symbols",
    "_objective_c_symbols",
    "_ruby_symbols",
    "_lua_symbols",
    "_perl_symbols",
    "_elixir_symbols",
    "_fs_symbols",
    "_r_symbols",
    "_groovy_symbols",
    "_c_imports",
    "_php_imports",
    "_ruby_imports",
    "_swift_imports",
    "_scala_imports",
    "_dart_imports",
    "_lua_imports",
    "_perl_imports",
    "_elixir_imports",
    "_fs_imports",
    "_r_imports",
    "_groovy_imports",
    "_symbols_for",
    "_imports_for",
]
