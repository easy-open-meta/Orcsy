"""操作级风险分级（SEC-02）：把工具调用/命令归入六档风险并给出策略决策。

风险档：read（只读）、test（测试）、local_write（本地写入/构建）、
commit（提交）、merge（合并/变基）、deploy（推送/发布/部署）。

决策：allow / ask / deny。规则：
- 内置高危模式与配置 deny_patterns **优先拒绝**，不受 allow 影响；
- 其余按 operation_policy.rules 的风险档决策；默认 commit/merge=ask、deploy=deny；
- 策略默认关闭；关闭时一律 allow，保持旧行为。
"""

from __future__ import annotations

import fnmatch
import shlex
from pathlib import Path

from orcsy.config import OperationPolicyConfig

RISK_READ = "read"
RISK_TEST = "test"
RISK_LOCAL_WRITE = "local_write"
RISK_COMMIT = "commit"
RISK_MERGE = "merge"
RISK_DEPLOY = "deploy"

READ_TOOLS = frozenset({
    "read_file", "list_dir", "find_files", "grep", "read_skill", "read_knowledge", "finish",
    "session_read", "delegate_explore", "list_tasks", "get_task",
})
LOCAL_WRITE_TOOLS = frozenset({
    "write_file", "edit_file", "multi_edit", "delete_file", "move_file",
    "create_tasks", "reassign_task", "report_bug", "post_task_comment",
    "update_architecture", "update_project_notes", "session_share",
    "dev_server_start", "dev_server_stop", "browser_click", "browser_type",
    "browser_eval", "http_request",
})

# 无论配置如何都不允许的命令前缀（防灾难性操作）；按 git 规范化命令匹配
_ALWAYS_DENY = (
    "rm -rf /", "rm -rf /*", "rm -fr /", "rm -fr /*",
    "mkfs*", "shutdown*", "reboot*", "halt*", "poweroff*",
)

_TEST_HEADS = frozenset({
    "pytest", "tox", "nox", "vitest", "jest", "ctest", "mocha",
})
_TEST_RUNNERS = {
    "npm": {"test", "run-test", "run:test"},
    "pnpm": {"test", "run-test", "run:test"},
    "yarn": {"test", "run-test", "run:test"},
    "go": {"test"},
    "cargo": {"test"},
    "dotnet": {"test"},
    "mvn": {"test"},
    "gradle": {"test"},
    "gradlew": {"test"},
    "python": {"-m pytest", "-m unittest"},
    "py": {"-m pytest", "-m unittest"},
}
_READ_COMMANDS = frozenset({
    "ls", "cat", "head", "tail", "wc", "grep", "find", "stat", "du", "df",
    "pwd", "which", "where", "type", "echo", "printf", "diff", "basename",
    "dirname", "md5sum", "sha256sum", "sort", "uniq", "cut", "tr", "date",
    "hostname", "whoami", "systeminfo", "tasklist", "more", "ver", "printenv",
})
_DEPLOY_COMMANDS = frozenset({
    "kubectl", "helm", "terraform", "ansible-playbook", "scp", "rsync", "ssh",
    "sftp", "ftp", "gh", "twine", "vercel", "netlify", "flyctl", "heroku",
})


def _argv(args: dict) -> list[str]:
    raw = args.get("command")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str) and raw.strip():
        try:
            return shlex.split(raw, posix=False)
        except ValueError:
            return raw.split()
    return []


def _head(argv: list[str]) -> str:
    if not argv:
        return ""
    return Path(argv[0]).name.lower().removesuffix(".exe").removesuffix(".cmd")


def _git_risk(sub: str) -> str:
    if sub in ("push",):
        return RISK_DEPLOY
    if sub in ("merge", "rebase", "cherry-pick", "pull"):
        return RISK_MERGE
    if sub in ("commit", "tag", "revert"):
        return RISK_COMMIT
    if sub in ("status", "diff", "log", "show", "branch", "rev-parse",
               "ls-files", "blame", "remote", "describe", "shortlog"):
        return RISK_READ
    return RISK_LOCAL_WRITE


def _git_subcommand(rest: list[str]) -> str:
    """跳过 git 全局选项（-C/-c/--git-dir 等）后的子命令。"""
    idx = 0
    while idx < len(rest) and rest[idx].startswith("-"):
        if rest[idx] in ("-c", "-C", "--git-dir", "--work-tree", "--namespace"):
            idx += 2
        else:
            idx += 1
    return rest[idx] if idx < len(rest) else ""


def classify_command(argv: list[str]) -> tuple[str, str]:
    """把 argv 命令归入风险档；返回 (risk, detail)。"""
    head = _head(argv)
    if not head:
        return RISK_LOCAL_WRITE, "empty-command"
    rest = [a.lower() for a in argv[1:]]
    sub = rest[0] if rest else ""
    if head == "git":
        sub = _git_subcommand(rest)
        risk = _git_risk(sub)
        return risk, f"git {sub}".strip()
    if head in _TEST_HEADS:
        return RISK_TEST, head
    if head in ("python", "py"):
        joined = " ".join(rest[:2])
        if joined in ("-m pytest", "-m unittest"):
            return RISK_TEST, joined
        return RISK_LOCAL_WRITE, head
    if head in _TEST_RUNNERS:
        wanted = _TEST_RUNNERS[head]
        candidate = " ".join(rest[:2]) if head == "python" else sub
        if sub in wanted or candidate in wanted:
            return RISK_TEST, f"{head} {sub}".strip()
        if head in ("npm", "pnpm", "yarn") and sub == "run" and len(rest) > 1:
            script = rest[1]
            if "test" in script:
                return RISK_TEST, f"{head} run {script}"
        if head in ("npm", "pnpm", "yarn") and sub in ("publish", "deploy"):
            return RISK_DEPLOY, f"{head} {sub}"
        return RISK_LOCAL_WRITE, f"{head} {sub}".strip()
    if head == "docker":
        if sub == "push":
            return RISK_DEPLOY, "docker push"
        return RISK_LOCAL_WRITE, f"docker {sub}".strip()
    if head in _DEPLOY_COMMANDS:
        return RISK_DEPLOY, head
    if head in ("curl", "wget"):
        return RISK_READ, head
    if head in _READ_COMMANDS:
        return RISK_READ, head
    return RISK_LOCAL_WRITE, head


def classify_operation(tool: str, args: dict | None = None) -> tuple[str, str]:
    """把一次工具调用归入风险档；未知工具按本地写入处理（保守）。"""
    if tool == "run_command":
        argv = _argv(args or {})
        return classify_command(argv)
    if tool in READ_TOOLS:
        return RISK_READ, tool
    if tool in LOCAL_WRITE_TOOLS:
        return RISK_LOCAL_WRITE, tool
    return RISK_LOCAL_WRITE, tool


def _matches(command_text: str, patterns: list[str]) -> str:
    lowered = command_text.lower()
    for pattern in list(_ALWAYS_DENY) + list(patterns):
        if fnmatch.fnmatch(lowered, pattern.lower()):
            return pattern
    return ""


def decide_operation(policy: OperationPolicyConfig | None, tool: str,
                     args: dict | None = None) -> tuple[str, str, str]:
    """返回 (decision, risk, reason)。deny 规则优先于 allow。"""
    if policy is None or not policy.enabled:
        return "allow", RISK_LOCAL_WRITE, "policy-disabled"
    risk, detail = classify_operation(tool, args)
    argv = _argv(args or {}) if tool == "run_command" else []
    command_text = " ".join(argv)
    hit = _matches(command_text, policy.deny_patterns) if command_text else ""
    if hit:
        return "deny", risk, f"deny-pattern:{hit}"
    decision = policy.rules.get(risk, "ask")
    return decision, risk, f"{risk}:{detail}"
