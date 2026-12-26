"""本机外部 CLI 的自动探测与 Harness 预设（M3 产品入口便利化）。

只做只读探测：查找可执行文件、执行 `--version` 探活、读取 `~/.claude/settings.json`
与 `~/.codex/config.toml` 的默认模型；不读取任何凭据、不写配置。探测结果由前端填入
可视化注册表，用户确认后才保存。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from orcsy.integrations.harness import _minimal_env

_ADAPTER_MODULES = {
    "claude-code": "orcsy.harness_adapters.claude_code",
    "codex": "orcsy.harness_adapters.codex",
}


def _adapter_launch_args(adapter: str) -> list[str]:
    """协议桥的启动参数（不含 executable）：源码用 `-m`，安装版用内部子命令。"""
    if getattr(sys, "frozen", False):
        return ["harness-adapter", adapter]
    return ["-m", _ADAPTER_MODULES[adapter]]


def _probe_version(exe: Path) -> str:
    try:
        proc = subprocess.run(
            [str(exe), "--version"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=8,
            env=_minimal_env(), check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    text = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    first = text.splitlines()[0].strip() if text else ""
    return first[:80]


# ---------- Claude Code ----------

def _candidate_claude_paths() -> list[Path]:
    """按优先级返回可能的 claude 入口（npm shim / 原生 exe / 常见安装位置）。"""
    out: list[Path] = []
    which = shutil.which("claude")
    if which:
        out.append(Path(which))
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / "npm"
        out.append(base / "node_modules" / "@anthropic-ai" / "claude-code"
                   / "bin" / "claude.exe")
        out.append(base / "claude.exe")
    home = Path.home()
    out.extend([
        home / ".local" / "bin" / "claude",
        home / ".npm-global" / "bin" / "claude",
        Path("/usr/local/bin/claude"),
        Path("/usr/bin/claude"),
    ])
    return out


def _resolve_claude_executable(path: Path) -> Path | None:
    """把 npm 包装脚本解析为可被 subprocess(shell=False) 直接执行的文件。"""
    try:
        if not path.exists():
            return None
        if path.suffix.lower() in (".cmd", ".ps1", ".bat"):
            # npm 的 .cmd/.ps1 包装不能直接 CreateProcess；取同目录 node_modules 的原生 exe
            native = (path.parent / "node_modules" / "@anthropic-ai" / "claude-code"
                      / "bin" / "claude.exe")
            return native if native.is_file() else None
        return path if path.is_file() else None
    except OSError:
        return None


def _claude_version(exe: Path) -> str:
    return _probe_version(exe)


def _claude_settings_model() -> str:
    """读取 ~/.claude/settings.json 的默认模型，仅用于 model_identity 提示。"""
    path = Path.home() / ".claude" / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    model = data.get("model") if isinstance(data, dict) else None
    return str(model).strip() if isinstance(model, str) else ""


def build_claude_code_spec(claude_exe: str, *, python_exe: str | None = None) -> dict:
    """生成 Claude Code 的 Harness 启动契约（与可视化注册表字段一一对应）。"""
    model = _claude_settings_model()
    args = _adapter_launch_args("claude-code") + [
        "--claude", claude_exe,
        "--allowed-tools", "Bash(python:*)",
    ]
    if model:
        args.extend(["--model", model])
    return {
        "executable": python_exe or sys.executable,
        "args": args,
        "input": "stdin",
        "output": "jsonl",
        "timeout_seconds": 1200,
        "model_identity": model,
        "reports_usage": True,
    }


# ---------- Codex CLI ----------

def _candidate_codex_paths() -> list[Path]:
    """按优先级返回可能的 codex 入口（npm shim / 原生 exe / 常见安装位置）。"""
    out: list[Path] = []
    which = shutil.which("codex")
    if which:
        out.append(Path(which))
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / "npm"
        out.extend(sorted(base.glob(
            "node_modules/@openai/codex/node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe")))
        out.extend(sorted(base.glob(
            "node_modules/@openai/codex/vendor/*/bin/codex.exe")))
        out.append(base / "codex.exe")
    home = Path.home()
    out.extend([
        home / ".local" / "bin" / "codex",
        home / ".npm-global" / "bin" / "codex",
        Path("/usr/local/bin/codex"),
        Path("/usr/bin/codex"),
    ])
    return out


def _resolve_codex_executable(path: Path) -> Path | None:
    """把 npm 包装脚本解析为可被 subprocess(shell=False) 直接执行的文件。"""
    try:
        if not path.exists():
            return None
        if path.suffix.lower() in (".cmd", ".ps1", ".bat"):
            # Codex 的平台二进制在可选依赖的嵌套 node_modules 里
            for rel in (
                "node_modules/@openai/codex/node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe",
                "node_modules/@openai/codex/vendor/*/bin/codex.exe",
            ):
                hits = sorted(path.parent.glob(rel))
                if hits:
                    return hits[0]
            return None
        return path if path.is_file() else None
    except OSError:
        return None


def _codex_config_model() -> str:
    """读取 ~/.codex/config.toml 的默认模型，仅用于 model_identity 提示。"""
    path = Path.home() / ".codex" / "config.toml"
    try:
        import tomllib
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, ImportError):
        return ""
    model = data.get("model") if isinstance(data, dict) else None
    return str(model).strip() if isinstance(model, str) else ""


def _codex_version(exe: Path) -> str:
    return _probe_version(exe)


def build_codex_spec(codex_exe: str, *, python_exe: str | None = None) -> dict:
    """生成 Codex CLI 的 Harness 启动契约。"""
    model = _codex_config_model()
    return {
        "executable": python_exe or sys.executable,
        "args": _adapter_launch_args("codex") + [
            "--codex", codex_exe, "--mode", "approve-for-me",
        ],
        "input": "stdin",
        "output": "jsonl",
        "timeout_seconds": 1800,
        "model_identity": model,
        "reports_usage": True,
    }


# ---------- 汇总探测 ----------

def detect_harness_presets() -> list[dict]:
    """探测本机可用的外部 CLI；返回可一键填入注册表的预设列表。"""
    presets: list[dict] = []

    seen: set[str] = set()
    for cand in _candidate_claude_paths():
        exe = _resolve_claude_executable(cand)
        if exe is None:
            continue
        key = str(exe).lower()
        if key in seen:
            continue
        seen.add(key)
        version = _claude_version(exe)
        if not version:
            continue
        presets.append({
            "name": "claude-code",
            "label": "Claude Code",
            "version": version,
            "executable": str(exe),
            "spec": build_claude_code_spec(str(exe)),
            "notes": "已放行 Bash(python:*) 以便 CLI 自行跑测试；可按需删改 args。",
        })
        break

    for cand in _candidate_codex_paths():
        exe = _resolve_codex_executable(cand)
        if exe is None:
            continue
        version = _codex_version(exe)
        if not version:
            continue
        presets.append({
            "name": "codex",
            "label": "Codex CLI",
            "version": version,
            "executable": str(exe),
            "spec": build_codex_spec(str(exe)),
            "notes": "使用 ~/.codex 的配置与登录；默认 approve-for-me（workspace-write + 自动审批）。",
        })
        break

    return presets


__all__ = ["build_claude_code_spec", "build_codex_spec", "detect_harness_presets"]
