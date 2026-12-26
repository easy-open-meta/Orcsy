"""Harness 预设探测单测：npm shim 解析、Claude Code spec 生成与去重。

直跑：uv run python tests/test_harness_preset.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import orcsy.integrations.harness_presets as hp


def check_resolve_npm_shim() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="harness-preset-"))
    try:
        native = tmp / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        native.parent.mkdir(parents=True)
        native.write_bytes(b"MZ")
        shim = tmp / "claude.cmd"
        shim.write_text("@echo off\n", encoding="utf-8")
        assert hp._resolve_claude_executable(shim) == native

        plain = tmp / "claude"
        plain.write_text("#!/bin/sh\n", encoding="utf-8")
        assert hp._resolve_claude_executable(plain) == plain

        orphan = tmp / "bin2" / "claude.cmd"
        orphan.parent.mkdir()
        orphan.write_text("@echo off\n", encoding="utf-8")
        assert hp._resolve_claude_executable(orphan) is None
        print("ok: npm .cmd shim 解析为原生 exe / 普通脚本保留 / 无原生 exe 返回 None")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_build_spec() -> None:
    original = hp._claude_settings_model
    hp._claude_settings_model = lambda: "model-x"  # type: ignore[assignment]
    try:
        spec = hp.build_claude_code_spec("C:/tools/claude.exe")
    finally:
        hp._claude_settings_model = original  # type: ignore[assignment]
    assert spec["executable"] == sys.executable
    assert spec["input"] == "stdin" and spec["output"] == "jsonl"
    assert spec["timeout_seconds"] == 1200 and spec["reports_usage"] is True
    assert spec["model_identity"] == "model-x"
    args = spec["args"]
    assert args[:3] == ["-m", "orcsy.harness_adapters.claude_code", "--claude"]
    assert "C:/tools/claude.exe" in args
    assert "--allowed-tools" in args and "Bash(python:*)" in args
    assert args[-2:] == ["--model", "model-x"]
    print("ok: Claude Code spec（模块入口 / 命令白名单 / 模型身份 / usage）")


def check_codex_resolve_and_spec() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="harness-codex-"))
    try:
        native = (tmp / "node_modules" / "@openai" / "codex" / "node_modules"
                  / "@openai" / "codex-win32-x64" / "vendor" / "x86_64-pc-windows-msvc"
                  / "bin" / "codex.exe")
        native.parent.mkdir(parents=True)
        native.write_bytes(b"MZ")
        shim = tmp / "codex.cmd"
        shim.write_text("@echo off\n", encoding="utf-8")
        assert hp._resolve_codex_executable(shim) == native
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    original = hp._codex_config_model
    hp._codex_config_model = lambda: "codex-model"  # type: ignore[assignment]
    try:
        spec = hp.build_codex_spec("C:/tools/codex.exe")
    finally:
        hp._codex_config_model = original  # type: ignore[assignment]
    assert spec["executable"] == sys.executable
    assert spec["timeout_seconds"] == 1800 and spec["reports_usage"] is True
    assert spec["model_identity"] == "codex-model"
    args = spec["args"]
    assert args[:3] == ["-m", "orcsy.harness_adapters.codex", "--codex"]
    assert "C:/tools/codex.exe" in args
    assert args[-2:] == ["--mode", "approve-for-me"]
    print("ok: Codex npm shim 解析 / spec（模块入口 / approve-for-me / usage）")


def check_frozen_codex_spec() -> None:
    old_exe = sys.executable
    had_frozen = hasattr(sys, "frozen")
    old_frozen = getattr(sys, "frozen", None)
    try:
        sys.executable = "C:/Program Files/Orcsy/orcsy-web.exe"
        sys.frozen = True  # type: ignore[attr-defined]
        spec = hp.build_codex_spec("C:/tools/codex.exe")
    finally:
        sys.executable = old_exe
        if had_frozen:
            sys.frozen = old_frozen  # type: ignore[attr-defined]
        else:
            del sys.frozen  # type: ignore[attr-defined]
    assert spec["args"][:3] == ["harness-adapter", "codex", "--codex"]
    print("ok: 安装版 frozen Codex 预设使用 harness-adapter codex 子命令")


def check_detect_dedup() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="harness-detect-"))
    try:
        exe = tmp / "claude.exe"
        exe.write_bytes(b"MZ")
        other = tmp / "claude2.exe"
        other.write_bytes(b"MZ")
        original_candidates = hp._candidate_claude_paths
        original_resolve = hp._resolve_claude_executable
        original_version = hp._claude_version
        original_codex = hp._candidate_codex_paths
        hp._candidate_claude_paths = lambda: [exe, exe, other]  # type: ignore[assignment]
        hp._resolve_claude_executable = lambda p: p if p.is_file() else None  # type: ignore[assignment]
        hp._claude_version = lambda p: "9.9.9 (Claude Code)"  # type: ignore[assignment]
        hp._candidate_codex_paths = lambda: []  # type: ignore[assignment]
        try:
            presets = hp.detect_harness_presets()
        finally:
            hp._candidate_claude_paths = original_candidates  # type: ignore[assignment]
            hp._resolve_claude_executable = original_resolve  # type: ignore[assignment]
            hp._claude_version = original_version  # type: ignore[assignment]
            hp._candidate_codex_paths = original_codex  # type: ignore[assignment]
        assert len(presets) == 1, presets  # 同名预设只保留第一个
        p = presets[0]
        assert p["name"] == "claude-code" and p["version"].startswith("9.9.9")
        assert p["spec"]["args"][1] == "orcsy.harness_adapters.claude_code"
        print("ok: 预设探测去重 / 版本透出 / spec 完整")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_frozen_spec() -> None:
    """安装版（frozen）预设改用 orcsy-web.exe 的内部子命令，不依赖外部 Python。"""
    old_exe = sys.executable
    had_frozen = hasattr(sys, "frozen")
    old_frozen = getattr(sys, "frozen", None)
    try:
        sys.executable = "C:/Program Files/Orcsy/orcsy-web.exe"
        sys.frozen = True  # type: ignore[attr-defined]
        spec = hp.build_claude_code_spec("C:/tools/claude.exe")
    finally:
        sys.executable = old_exe
        if had_frozen:
            sys.frozen = old_frozen  # type: ignore[attr-defined]
        else:
            del sys.frozen  # type: ignore[attr-defined]
    assert spec["executable"] == "C:/Program Files/Orcsy/orcsy-web.exe"
    assert spec["args"][:3] == ["harness-adapter", "claude-code", "--claude"]
    assert "C:/tools/claude.exe" in spec["args"]
    print("ok: 安装版 frozen 预设使用 orcsy-web.exe harness-adapter 子命令")


def main() -> int:
    check_resolve_npm_shim()
    check_build_spec()
    check_frozen_spec()
    check_codex_resolve_and_spec()
    check_frozen_codex_spec()
    check_detect_dedup()
    print("\nHarness 预设探测测试全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
