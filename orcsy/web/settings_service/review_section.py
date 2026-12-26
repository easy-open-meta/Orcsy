"""任务审查 Review 分块保存与互斥复检。（从 settings_service.save_settings 拆出）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from orcsy.config import (
    ReviewConfig,
    iter_project_review_conflicts,
)
from orcsy.config import _coerce_llm as _coerce_llm_cfg
from orcsy.runtime.logging_setup import get_logger
from orcsy.security.secret_store import (
    REVIEW_SECRET_REF,
    get_secret_store,
)

if TYPE_CHECKING:
    from orcsy.web import AppState

log = get_logger("web")


def apply_review_section(state: AppState, data: dict) -> None:
    """任务审查 Review 分块保存与互斥复检。"""
    # 任务审查（Review Agent）：分块保存；模型三态 api_key 同 llm 全局节；
    # 保存后全项目互斥复检（全局审查模型换了，可能与任何项目的任务模型撞名）。
    # 先校验后赋值：复检失败抛 400 时配置保持原值（防半写）
    if "review" in data:
        rev = data.get("review") or {}
        rev_llm_raw = rev.get("llm")
        if rev_llm_raw is not None and not isinstance(rev_llm_raw, dict):
            raise ValueError("review.llm 必须是键值对字典或 null（null=清除绑定）")
        rev_llm = None
        if isinstance(rev_llm_raw, dict) and rev_llm_raw:
            rev_data = dict(rev_llm_raw)
            # api_key 三态（H2 配套）：键缺失=保持原值；空串=清除；非空=换新
            if ("api_key" not in rev_data and state.config.review.llm):
                rev_data["api_key"] = state.config.review.llm.api_key
            rev_data.setdefault(
                "api_key_ref",
                state.config.review.llm.api_key_ref if state.config.review.llm else "")
            # 未随请求提交的档位/思考开关保持原值，避免修改其它审查项时被静默重置
            if state.config.review.llm:
                rev_data.setdefault(
                    "enable_thinking",
                    state.config.review.llm.enable_thinking)
                rev_data.setdefault(
                    "reasoning_effort",
                    state.config.review.llm.reasoning_effort)
            rev_llm = _coerce_llm_cfg(rev_data, require_api_key=False,
                                      context="review.llm")
            if "api_key" in rev_llm_raw:
                store = get_secret_store()
                entered = str(rev_llm_raw.get("api_key") or "").strip()
                if entered and store is not None:
                    store.set(REVIEW_SECRET_REF, entered)
                    rev_llm.api_key_ref = REVIEW_SECRET_REF
                elif not entered:
                    rev_llm.api_key_ref = ""
                    if store is not None:
                        store.delete(REVIEW_SECRET_REF)
                else:
                    rev_llm.api_key_ref = ""
        rev_turns = int(rev.get("max_turns", state.config.review.max_turns))
        if not (rev_turns == -1 or 1 <= rev_turns <= 100):
            raise ValueError(f"review.max_turns 应为 -1（不设上限）或 1~100（当前：{rev_turns}）")
        rev_rounds = int(rev.get("max_review_rounds",
                                 state.config.review.max_review_rounds))
        if not (rev_rounds == -1 or 1 <= rev_rounds <= 10):
            raise ValueError(f"review.max_review_rounds 应为 -1（不设上限）或 1~10（当前：{rev_rounds}）")
        rev_max_issues = int(rev.get("max_issues", state.config.review.max_issues))
        if not (1 <= rev_max_issues <= 500):
            raise ValueError(f"review.max_issues 应为 1~500（当前：{rev_max_issues}）")
        rev_security_fail_on = str(
            rev.get("security_fail_on", state.config.review.security_fail_on)
        ).strip().lower()
        if rev_security_fail_on not in ("major", "blocker"):
            raise ValueError("review.security_fail_on 必须是 major 或 blocker")
        new_review = ReviewConfig(
            enabled=bool(rev.get("enabled", state.config.review.enabled)),
            llm=rev_llm,
            max_turns=rev_turns,
            max_review_rounds=rev_rounds,
            allow_test_commands=bool(rev.get(
                "allow_test_commands", state.config.review.allow_test_commands)),
            squash_merge=bool(rev.get("squash_merge", state.config.review.squash_merge)),
            security_enabled=bool(rev.get(
                "security_enabled", state.config.review.security_enabled)),
            security_fail_on=rev_security_fail_on,
            max_issues=rev_max_issues,
            require_evidence=bool(rev.get(
                "require_evidence", state.config.review.require_evidence)),
            require_rework_verification=bool(rev.get(
                "require_rework_verification",
                state.config.review.require_rework_verification)),
            verify_repro=bool(rev.get(
                "verify_repro", state.config.review.verify_repro)),
        )
        # 全项目互斥复检：审查模型与任一启用审查项目的生效任务模型撞名即拒绝
        # （含小组各启用成员的生效模型——成员经 全局→项目→预设→成员 继承链取值，
        # 撞名会让该成员审查在运行期被静默跳过，必须在保存期拦住）
        for p in state.config.projects:
            conflicts = iter_project_review_conflicts(
                state.config.llm, new_review, state.config.agent_profiles,
                state.config.tools, p)
            if conflicts:
                raise ValueError("\n".join(conflicts))
        state.config.review = new_review  # 复检全过才落盘
