"""操作级风险分级（SEC-02）自检：命令分类、策略决策、deny 优先、审批门集成。

运行：uv run python tests/test_operation_policy.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

from orcsy.config import (
    LLMConfig,
    OperationPolicyConfig,
    ProjectConfig,
    load_config,
    save_config,
    validate_operation_policy,
)
from orcsy.executor import TaskExecutor
from orcsy.security.operation_policy import (
    RISK_COMMIT,
    RISK_DEPLOY,
    RISK_LOCAL_WRITE,
    RISK_MERGE,
    RISK_READ,
    RISK_TEST,
    classify_command,
    classify_operation,
    decide_operation,
)
from orcsy.tasks.model import parse_task_file


def _classify(cmd: list[str]) -> str:
    return classify_command(cmd)[0]


def check_classification() -> None:
    cases = {
        ("git", "push", "origin", "main"): RISK_DEPLOY,
        ("git", "commit", "-m", "x"): RISK_COMMIT,
        ("git", "merge", "main"): RISK_MERGE,
        ("git", "rebase", "main"): RISK_MERGE,
        ("git", "status"): RISK_READ,
        ("pytest", "-q"): RISK_TEST,
        ("python", "-m", "pytest"): RISK_TEST,
        ("npm", "test"): RISK_TEST,
        ("npm", "run", "test:unit"): RISK_TEST,
        ("npm", "install"): RISK_LOCAL_WRITE,
        ("npm", "publish"): RISK_DEPLOY,
        ("cat", "a.txt"): RISK_READ,
        ("kubectl", "apply", "-f", "x.yaml"): RISK_DEPLOY,
        ("docker", "push", "img"): RISK_DEPLOY,
        ("rm", "-rf", "dist"): RISK_LOCAL_WRITE,
    }
    for argv, expected in cases.items():
        actual = _classify(list(argv))
        assert actual == expected, (argv, expected, actual)
    assert classify_operation("write_file", {})[0] == RISK_LOCAL_WRITE
    assert classify_operation("read_file", {})[0] == RISK_READ
    assert classify_operation("mystery_tool", {})[0] == RISK_LOCAL_WRITE
    # 字符串命令也能分类
    assert classify_operation("run_command", {"command": "git push"})[0] == RISK_DEPLOY
    print("① 命令/工具风险分类 ✅")


def check_decisions() -> None:
    off = OperationPolicyConfig(enabled=False)
    assert decide_operation(off, "run_command", {"command": ["git", "push"]})[0] == "allow"

    policy = OperationPolicyConfig(enabled=True)
    assert decide_operation(policy, "run_command", {"command": ["git", "push"]})[0] == "deny"
    assert decide_operation(policy, "run_command", {"command": ["git", "commit"]})[0] == "ask"
    assert decide_operation(policy, "run_command", {"command": ["pytest"]})[0] == "allow"
    assert decide_operation(policy, "read_file", {})[0] == "allow"

    # 配置 deny_patterns 优先于 allow
    policy2 = OperationPolicyConfig(
        enabled=True, rules={**policy.rules, "deploy": "allow"},
        deny_patterns=["git push --force*"])
    decision, _, reason = decide_operation(
        policy2, "run_command", {"command": ["git", "push", "--force", "origin"]})
    assert decision == "deny" and "deny-pattern" in reason, (decision, reason)
    # 内置灾难命令始终拒绝
    decision, _, reason = decide_operation(
        policy, "run_command", {"command": ["rm", "-rf", "/"]})
    assert decision == "deny", reason
    print("② 策略决策 / deny 优先 / 内置高危拦截 ✅")


def check_config_roundtrip() -> None:
    cfg = validate_operation_policy({"enabled": True,
                                     "rules": {"deploy": "ask", "read": "deny"},
                                     "deny_patterns": ["git push --force*"]})
    assert cfg.enabled and cfg.rules["deploy"] == "ask" and cfg.rules["read"] == "deny"
    assert cfg.rules["commit"] == "ask"  # 未覆盖的档沿用默认
    for bad in ({"rules": {"nope": "allow"}}, {"rules": {"commit": "maybe"}},
                {"deny_patterns": "x"}, {"deny_patterns": [""]}):
        try:
            validate_operation_policy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"应报错：{bad}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "p").mkdir()
        path = root / "config.yaml"
        path.write_text(
            "config_version: 3\n"
            "llm:\n  api_key: k\n  base_url: http://localhost:9\n  model: m\n"
            "operation_policy:\n  enabled: true\n  rules:\n    deploy: ask\n"
            "  deny_patterns: ['git push --force*']\n"
            "projects:\n  - name: demo\n"
            f"    path: {str(root / 'p').replace(chr(92), '/')}\n",
            encoding="utf-8")
        cfg2 = load_config(path, require_api_key=False)
        assert cfg2.operation_policy.enabled
        assert cfg2.operation_policy.rules["deploy"] == "ask"
        save_config(cfg2)
        again = load_config(path, require_api_key=False)
        assert again.operation_policy.deny_patterns == ["git push --force*"]
    print("③ 配置校验 / 加载 / 保存往返 ✅")


class _Manager:
    def __init__(self, approved: bool = True, always: bool = False):
        self.approved = approved
        self.always = always
        self.calls: list[tuple] = []

    def request(self, project, task_id, tool, args, mode, timeout):
        self.calls.append((project, task_id, tool, args, mode, timeout))
        return SimpleNamespace(approved=self.approved, always=self.always, timed_out=False)


def check_gate_integration() -> None:
    import orcsy.executor as ex_mod

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proj = root / "app"
        (proj / "tasks").mkdir(parents=True)
        task_path = proj / "tasks" / "P2-risk.md"
        task_path.write_text("---\ntitle: risk\npriority: P2\nstatus: open\n---\n\n正文\n",
                             encoding="utf-8")
        task = parse_task_file(task_path)
        manager = _Manager()
        old = ex_mod.get_manager
        ex_mod.get_manager = lambda: manager
        try:
            ex = TaskExecutor(ProjectConfig(name="app", path=proj),
                              LLMConfig(api_key="k", base_url="http://localhost:9",
                                        model="m"),
                              permission_mode="full_access",
                              operation_policy=OperationPolicyConfig(enabled=True))
            gate = ex._make_approval_gate(task)
            assert gate is not None, "策略启用时 full_access 也必须构建门禁"
            assert gate("run_command", {"command": ["git", "push"]}) is not None
            assert not manager.calls, "deploy 默认 deny 不应发起审批"
            assert gate("read_file", {"path": "a.py"}) is None
            assert gate("run_command", {"command": ["git", "commit", "-m", "x"]}) is None
            assert manager.calls and manager.calls[-1][4] == "operation:commit"

            # 拒绝路径：commit 审批被拒 → 返回错误文本
            manager.approved = False
            denied = gate("run_command", {"command": ["git", "merge", "main"]})
            assert denied and "rejected" in denied
        finally:
            ex_mod.get_manager = old
    print("④ 审批门集成：deny 直接拒绝 / ask 走审批 / full_access 不绕过 ✅")


def main() -> int:
    check_classification()
    check_decisions()
    check_config_roundtrip()
    check_gate_integration()
    print("\n操作级风险分级（SEC-02）全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
