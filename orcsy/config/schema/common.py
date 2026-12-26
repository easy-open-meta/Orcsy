"""配置 schema 公共常量、角色模板与通用解析辅助。"""

from __future__ import annotations

import re
from typing import Any, Literal

# 任务状态机：open → in_progress → done / blocked / cancelled
TaskStatus = Literal["open", "in_progress", "done", "blocked", "cancelled"]


# LLMConfig 的可覆盖字段（项目专属模型绑定按此白名单过滤）
_LLM_FIELDS = (
    "provider", "api_key", "api_key_ref", "base_url", "model", "temperature",
    "max_tokens", "max_context_tokens", "enable_thinking", "reasoning_effort",
    "timeout_seconds", "retry_count", "retry_cooldown_seconds", "extra_body",
    "tool_protocol",
)


VALID_AGENT_ROLES = ("pm", "architect", "backend", "frontend", "qa",
                     "devops", "ui_critic", "security", "custom")


VALID_TEAM_EXECUTION_MODES = ("parallel_worktree", "sequential")


def _get_role_templates() -> dict[str, str]:
    from orcsy.runtime.templates import load_role_template
    return {r: load_role_template(r) for r in VALID_AGENT_ROLES}


ROLE_PROMPT_TEMPLATES: dict[str, str] = _get_role_templates()


BUILT_IN_ROLES: dict[str, dict[str, Any]] = {
    "pm": {
        "role": "pm",
        "label": "项目经理 (PM)",
        "icon": "workspace_premium",
        "description": "负责对用户下发的需求进行深度分析、子任务拆分与前后端依赖编排",
        "produces_code": False,
        "default_max_turns": 40,
        "default_tools": {
            "write_file": False, "edit_file": False, "multi_edit": False,
            "delete_file": False, "move_file": False, "run_command": False,
            "create_tasks": True, "reassign_task": True,
            "report_bug": False, "browser": False, "dev_server": False, "http_request": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("pm", ""),
    },
    "architect": {
        "role": "architect",
        "label": "系统架构师",
        "icon": "architecture",
        "description": "负责从零项目的技术选型、系统架构设计与可运行示例骨架搭建，为后续开发建立统一规范",
        "produces_code": True,
        "default_max_turns": 40,
        "default_tools": {
            "create_tasks": False, "reassign_task": False, "report_bug": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("architect", ""),
    },
    "backend": {
        "role": "backend",
        "label": "后端开发工程师",
        "icon": "terminal",
        "description": "负责后端服务架构、接口路由、数据库与业务逻辑编码及单元测试",
        "produces_code": True,
        "default_max_turns": 40,
        "default_tools": {
            "create_tasks": False, "reassign_task": False, "report_bug": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("backend", ""),
    },
    "frontend": {
        "role": "frontend",
        "label": "前端开发工程师",
        "icon": "palette",
        "description": "负责前端页面组件、状态管理、接口联调与构建校验",
        "produces_code": True,
        "default_max_turns": 40,
        "default_tools": {
            "create_tasks": False, "reassign_task": False, "report_bug": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("frontend", ""),
    },
    "qa": {
        "role": "qa",
        "label": "测试工程师 (QA)",
        "icon": "science",
        "description": "负责项目前后端联调验证与 E2E 测试，拥有新建 Bug 任务至项目列表权限",
        "produces_code": False,
        "default_max_turns": 40,
        "default_tools": {
            "write_file": False, "edit_file": False, "multi_edit": False,
            "delete_file": False, "move_file": False,
            "create_tasks": False, "reassign_task": False,
            "report_bug": True,
            "dev_server": True, "http_request": True, "browser": True,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("qa", ""),
    },
    "custom": {
        "role": "custom",
        "label": "自定义专职角色",
        "icon": "extension",
        "description": "用户自定义扩展专职 Agent 角色（如数据库工程师、技术文档工程师等）",
        "produces_code": True,
        "default_max_turns": 40,
        "default_tools": {
            "reassign_task": False, "report_bug": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("custom", ""),
    },
    # Phase 2 扩展专业职能角色（roadmap §3.1）
    "devops": {
        "role": "devops",
        "label": "运维/DevOps 工程师",
        "icon": "dns",
        "description": "负责 Dockerfile、docker-compose、CI/CD 流水线脚本、K8s 声明与环境配置的编写维护",
        "produces_code": True,
        "default_max_turns": 40,
        "default_tools": {
            "create_tasks": False, "reassign_task": False, "report_bug": False,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("devops", ""),
    },
    "ui_critic": {
        "role": "ui_critic",
        "label": "UI 视觉审查专家",
        "icon": "visibility",
        "description": "利用本地浏览器截图工具对前端页面排版、间距与响应式做纯视觉审美与体验把关",
        "produces_code": False,
        "default_max_turns": 40,
        "default_tools": {
            "write_file": False, "edit_file": False, "multi_edit": False,
            "delete_file": False, "move_file": False, "run_command": False,
            "create_tasks": False, "reassign_task": False,
            "report_bug": True,
            "dev_server": True, "http_request": True, "browser": True,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("ui_critic", ""),
    },
    "security": {
        "role": "security",
        "label": "安全合规审计工程师",
        "icon": "gpp_maybe",
        "description": "合并前执行静态代码扫描与依赖 CVE 检索，识别 SQL 注入、越权与硬编码密钥风险",
        "produces_code": False,
        "default_max_turns": 40,
        "default_tools": {
            "write_file": False, "edit_file": False, "multi_edit": False,
            "delete_file": False, "move_file": False,
            "create_tasks": False, "reassign_task": False,
            "report_bug": True,
        },
        "default_prompt_template": ROLE_PROMPT_TEMPLATES.get("security", ""),
    },
}


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _cfg_int(raw: dict, key: str, default: int, lo: int, hi: int,
             context: str) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ValueError(f"{context}.{key} 必须是 {lo}~{hi} 之间的整数")
    return value


def _cfg_bool(raw: dict, key: str, default: bool, context: str) -> bool:
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{context}.{key} 必须是布尔值")
    return value
