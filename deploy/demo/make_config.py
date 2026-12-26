#!/usr/bin/env python3
"""Generate a locked-down Orcsy config for the public demo site.

The demo uses only the local mock LLM (no real provider key / paid token) and a
random dashboard password. Run from the repository root:

    uv run python deploy/demo/make_config.py --out data/config.yaml --password-stdin
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from orcsy.security.auth import hash_new_password  # noqa: E402

DEMO_KEY = "sk-orcsy-demo-mock-no-real-credentials"


def build_config(password: str, *, base_url: str, public_url: str,
                 project_path: str = "/projects/demo-calc") -> dict:
    example = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    if not isinstance(example, dict):
        raise SystemExit("config.example.yaml 格式异常")

    llm = dict(example.get("llm") or {})
    llm.update({
        "provider": "openai",
        "api_key": DEMO_KEY,
        "base_url": base_url,
        "model": "orcsy-demo",
        "temperature": 0.2,
        "max_tokens": 4096,
        "max_context_tokens": 131072,
        "enable_thinking": False,
        "reasoning_effort": "",
        "timeout_seconds": 60,
        "retry_count": 1,
        "retry_cooldown_seconds": 0,
        "tool_protocol": "native",
        "extra_body": {},
    })
    example["llm"] = llm

    scheduler = dict(example.get("scheduler") or {})
    scheduler.update({
        "interval_seconds": 3600,
        "max_parallel_agents": 1,
        "run_once": True,  # only manual "Scan now" from the dashboard
    })
    example["scheduler"] = scheduler

    web = dict(example.get("web") or {})
    web.update({
        "host": "0.0.0.0",
        "port": 5116,
        "open_browser": False,
        "auth_password": hash_new_password(password),
        "api_keys": [],
        "cors_origins": [public_url],
        "trusted_proxies": ["127.0.0.1", "::1", "172.16.0.0/12"],
        "public_url": public_url,
    })
    example["web"] = web

    tools = dict(example.get("tools") or {})
    # The mock never needs network/browser/dev-server tools; keep them off.
    tools.update({
        "browser": False,
        "dev_server": False,
        "http_request": False,
        "web_fetch": False,
    })
    example["tools"] = tools

    example["commands"] = {}
    example["permissions"] = {"mode": "full_access", "timeout_minutes": 30}
    example["exec_sandbox"] = {
        "enabled": True,
        "scrub_env": True,
        "env_deny_patterns": ["*KEY*", "*TOKEN*", "*SECRET*", "*PASSWORD*", "*CREDENTIAL*", "*AUTH*"],
        "env_allow": [],
        "command_prefix": [],
        "windows": {
            "enabled": False,
            "profile": "OrcsySandbox",
            "grant_project_acl": True,
            "grant_paths": [],
            "job_memory_mb": 0,
            "job_process_limit": 0,
            "mode": "appcontainer",
            "localuser_name": "OrcsySandboxUser",
            "network_mode": "off",
            "network_allow": [],
        },
    }
    example["operation_policy"] = {
        "enabled": False,
        "rules": {"read": "allow", "test": "allow", "local_write": "allow",
                  "commit": "ask", "merge": "ask", "deploy": "deny"},
        "deny_patterns": [],
    }
    example["transactional_sandbox"] = {
        "enabled": False,
        "mode": "worktree",
        "rollback_on": ["cancelled", "execution_error"],
    }
    example["code_graph"] = {"enabled": False, "max_files": 5000, "max_file_kb": 512}
    example["lsp"] = {"enabled": False}
    example["replan"] = {"enabled": False}

    example["review"] = {
        "enabled": True,
        "llm": {
            "provider": "openai",
            "api_key": DEMO_KEY,
            "base_url": base_url,
            "model": "orcsy-demo-review",
            "temperature": 0.2,
            "max_tokens": 2048,
            "max_context_tokens": 32768,
            "enable_thinking": False,
            "timeout_seconds": 60,
            "retry_count": 1,
            "retry_cooldown_seconds": 0,
            "tool_protocol": "native",
            "extra_body": {},
        },
        "max_turns": 5,
        "max_review_rounds": 1,
        "allow_test_commands": False,
        "squash_merge": False,
        "security_enabled": True,
        "security_fail_on": "major",
        "max_issues": 50,
        "require_evidence": True,
        "require_rework_verification": False,
        "verify_repro": False,
    }

    example["task_approval"] = {"enabled": False, "timeout_minutes": 0, "timeout_action": "block"}
    example["task_comments"] = {
        "enabled": False,
        "max_concurrent": 1,
        "max_per_task": 1,
        "max_per_task_daily": 20,
        "max_turns": 4,
    }
    example["update"] = {
        "repo": str((example.get("update") or {}).get("repo") or ""),
        "token": "",
        "auto_check": False,
        "channel": "latest",
    }
    example["alerts"] = dict(example.get("alerts") or {}, enabled=False)
    example["git"] = {"commit_and_merge": False, "author_name": "", "author_email": ""}
    for key in ("backup", "archive", "risk_approval", "storage_targets",
                "approval_providers", "approvers"):
        example.pop(key, None)
    example["egress"] = {
        "mode": "allowlist",
        "extra_hosts": [],
        "audit": True,
    }
    example["masking"] = {"enabled": True, "enhanced_rules": False, "custom_patterns": []}
    example["notify"] = {"sound": False, "system": False}

    example["projects"] = [{
        "name": "demo-calc",
        "path": project_path,
        "enabled": True,
        "tasks_dir": "tasks",
        "guide_file": "AGENT.md",
        "max_tasks_per_cycle": 1,
        "max_agent_turns": 8,
        "allowed_commands": ["python"],
        "review_enabled": True,
        "commit_and_merge": False,
        "permission_mode": "full_access",
    }]
    return example


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate demo Orcsy config.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--password-stdin", action="store_true",
                        help="read dashboard password from stdin")
    parser.add_argument("--base-url", default="http://orcsy-demo-llm:8000/v1")
    parser.add_argument("--public-url", default="https://orcsy-demo.oscode.top")
    parser.add_argument("--project-path", default="/projects/demo-calc")
    args = parser.parse_args(argv)
    password = sys.stdin.read().strip() if args.password_stdin else ""
    if len(password) < 4:
        raise SystemExit("need a demo password with at least 4 characters on stdin")
    cfg = build_config(password, base_url=args.base_url,
                       public_url=args.public_url, project_path=args.project_path)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        "# PUBLIC DEMO CONFIG — mock LLM only; contains no real API key.\n"
        + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
