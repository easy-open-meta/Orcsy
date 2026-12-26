"""projects 领域 AppState mixin（从 web_state.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import orcsy.alerts as alerts
import orcsy.git.service as git_service
import orcsy.integrations.notify as notify
import orcsy.runtime.skills as skills_lib
import orcsy.security.masking as masking
import orcsy.tasks.approval as task_approval_mod
from orcsy.agent import ProjectAgent
from orcsy.config import (
    AppConfig,
    ProjectConfig,
    iter_project_review_conflicts,
    normalize_llm_override,
    normalize_review_llm,
    resolve_code_graph,
    resolve_commands,
    resolve_commit_and_merge,
    resolve_git_author,
    resolve_llm,
    resolve_permission_mode,
    resolve_replan,
    resolve_review_llm,
    resolve_tools,
    save_config,
    validate_allowed_hosts,
    validate_code_graph_override,
    validate_permission_mode,
    validate_project_ci,
    validate_project_quality,
    validate_project_team,
    validate_replan_override,
)
from orcsy.integrations.issues import IssueError, normalize_repo, sync_issues
from orcsy.integrations.mirrors import mirror_runtime_for
from orcsy.runlog import apply_runlog_config
from orcsy.runtime.audit import get_audit_log
from orcsy.runtime.budget import configure as configure_budget
from orcsy.runtime.budget import init_budget_store
from orcsy.runtime.claims import claims_state_dir
from orcsy.runtime.knowledge import normalize_knowledge_refs
from orcsy.runtime.resilience import configure as configure_resilience
from orcsy.runtime.resilience import init_resilience_store
from orcsy.security.egress import init_egress
from orcsy.security.secret_store import get_secret_store, make_ref, prepare_llm_mapping
from orcsy.task_sources import SourceError, normalize_task_sources
from orcsy.tasks.service import requeue_qa_blocked_tasks as _svc_requeue_qa_blocked_tasks
from orcsy.tools import validate_tools_map
from orcsy.web.common import _DIR_IGNORE, _NAME_RE, _browse_root_entries, _http_status_hint, _secret_transaction, log


class WebStateProjectsMixin:
    """AppState 的 projects 领域方法集；由 web_state.AppState 继承组合。"""

    @staticmethod
    def _safe_project_name(name: str) -> str:
        name = str(name).strip()
        if not _NAME_RE.fullmatch(name):
            raise ValueError(f"项目名不合法：{name!r}（字母数字/下划线/连字符，且不以符号开头）")
        return name

    def browse_dir(self, data: dict) -> dict:
        """列出指定目录的子目录与文件，供前端逐级选择本地路径/文件。

        dirs 恒返回（目录选择器用）；files 仅在选择文件模式时有意义，
        由前端按需展示。两者合计上限 300 项。
        """
        raw = str(data.get("path", "")).strip()
        p = Path(raw).resolve() if raw else None

        if p is None or not p.is_dir():
            # 根入口：跨平台清单见 _browse_root_entries
            return {"ok": True, "path": "", "parent": None,
                    "dirs": _browse_root_entries(os.name, str(Path.home())),
                    "files": []}

        dirs, files = [], []
        try:
            for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
                if child.is_dir():
                    if child.name not in _DIR_IGNORE and not child.name.startswith("$"):
                        dirs.append(str(child))
                else:
                    files.append(str(child))
                if len(dirs) + len(files) >= 300:
                    break
        except PermissionError:
            return {"ok": True, "path": str(p), "parent": None, "dirs": [],
                    "files": [], "note": "无权限读取该目录"}
        # 盘符根（pathlib 里 p.parent == p）的上一级是「盘符列表」根入口（path=""），
        # 返回 "" 而非 None——None 会让前端把「上一级」按钮禁掉，用户回不到盘符列表
        parent = "" if p.parent == p else str(p.parent)
        return {"ok": True, "path": str(p), "parent": parent, "dirs": dirs, "files": files}

    def probe_project_api(self, data: dict) -> dict:
        """静态探测目录的技术栈与常用命令（新建项目对话框自动预填用）。"""
        raw = str(data.get("path", "")).strip()
        p = Path(raw).expanduser() if raw else None
        if p is None or not p.is_dir():
            raise ValueError(f"目录不存在：{raw}")
        from orcsy.runtime.probe import probe_project
        return {"ok": True, **probe_project(p)}

    def _project_payload(self, data: dict, original_name: str | None = None) -> ProjectConfig:
        name = self._safe_project_name(data.get("name", original_name or ""))
        path = Path(str(data.get("path", "")).strip()).expanduser()
        if not path.is_absolute():
            raise ValueError("项目路径必须是绝对路径")
        if not path.is_dir():
            raise ValueError(f"目录不存在：{path}")
        tasks_dir = str(data.get("tasks_dir") or "tasks").strip().replace("\\", "/")
        guide_file = str(data.get("guide_file") or "AGENT.md").strip()
        max_tasks = int(data.get("max_tasks_per_cycle") or 1)
        # 不能用 `or 40` 兜底：0 是非法值该报错，且 -1 是合法语义不能被吞
        raw_turns = data.get("max_agent_turns")
        max_turns = 40 if raw_turns is None else int(raw_turns)
        if not (1 <= max_tasks <= 50):
            raise ValueError("每轮任务数应为 1~50")
        # -1 = 不设轮数上限（由强制停止/finish/审批兜底）
        if max_turns != -1 and not (5 <= max_turns <= 200):
            raise ValueError("工具循环轮数应为 5~200，或 -1 表示不设上限")
        cmds = data.get("allowed_commands")
        allowed = [str(c).strip() for c in cmds if str(c).strip()] if isinstance(cmds, list) else None
        branch = str(data.get("allowed_branch") or "").strip() or None
        # 编辑现有项目时取原配置：密钥类字段的「三态」合并需要它（H2 脱敏配套）
        existing = (next((p for p in self.config.projects if p.name == original_name), None)
                    if original_name else None)
        premerge_enabled = data.get("premerge_test_enabled", existing.premerge_test_enabled if existing else False)
        if not isinstance(premerge_enabled, bool):
            raise ValueError("premerge_test_enabled 必须是布尔值")
        premerge_command = data.get("premerge_test_command", existing.premerge_test_command if existing else None)
        if premerge_command is not None and (
            not isinstance(premerge_command, list) or not premerge_command
            or any(not isinstance(arg, str) or not arg.strip() or "\x00" in arg
                   for arg in premerge_command)
        ):
            raise ValueError("premerge_test_command 必须是非空字符串 argv 列表")
        if premerge_enabled and not premerge_command:
            raise ValueError("启用合入前重测必须填写测试命令")
        # 项目专属模型绑定：字典则清洗+校验（值非法立刻报错），显式 null 或全空=清除绑定。
        # api_key 三态：键缺失=保持原值（看板只拿到掩码，未输入就不带键）；带键
        # （含空串）=按新值处理，空串即清除绑定回「继承全局」
        llm_raw = data.get("llm")
        if llm_raw is not None and not isinstance(llm_raw, dict):
            raise ValueError("llm 绑定必须是键值对字典或 null")
        llm = None
        if isinstance(llm_raw, dict):
            llm_data = prepare_llm_mapping(
                dict(llm_raw), make_ref("project", name, "llm"),
                fallback=existing.llm if existing is not None else None,
                store=get_secret_store())
            llm = normalize_llm_override(llm_data) or None
            if llm:
                resolve_llm(self.config.llm, llm, context=f"项目 {name} 的 llm")
        # 远程仓库绑定（Issues 导入用）：null/空=清除；平台由 URL 识别或显式 provider。
        # token/password 同三态：键缺失=保持原值；带键（含空串）=新值/清除
        repo_raw = data.get("repo")
        if repo_raw is not None and not isinstance(repo_raw, dict):
            raise ValueError("repo 绑定必须是键值对字典或 null")
        repo = None
        if isinstance(repo_raw, dict) and repo_raw:
            repo_data = dict(repo_raw)
            if existing is not None and existing.repo:
                for key in ("token", "password"):
                    if key not in repo_data and existing.repo.get(key):
                        repo_data[key] = existing.repo[key]
                # 已迁入 SecretStore 的 token 引用：前端未回传时沿用，避免保存即丢凭据
                if "token_ref" not in repo_data and existing.repo.get("token_ref"):
                    repo_data["token_ref"] = existing.repo["token_ref"]
            try:
                repo = normalize_repo(repo_data, context=f"项目 {name} 的 repo")
            except IssueError as e:
                raise ValueError(str(e)) from e
        # 第三方任务源：凭据明文只进 SecretStore，config 留 credential_ref；
        # 前端未回传凭据/引用时沿用已保存的引用（键缺失=保持原值）
        sources_raw = data.get("task_sources")
        sources: list[dict[str, Any]] | None = None
        if sources_raw is not None:
            if not isinstance(sources_raw, list):
                raise ValueError("task_sources 必须是列表")
            existing_sources = {str(s.get("id") or ""): s for s in
                                ((existing.task_sources if existing else None) or [])}
            prepared: list[Any] = []
            for idx, item in enumerate(sources_raw, 1):
                if not isinstance(item, dict):
                    raise ValueError(f"task_sources[{idx}] 必须是键值对字典")
                src = dict(item)
                sid = str(src.get("id") or "").strip()
                credential = str(src.pop("credential", "") or "").strip()
                prev_ref = str(existing_sources.get(sid, {}).get("credential_ref") or "")
                if credential:
                    store = get_secret_store()
                    if store is None:
                        raise ValueError("凭据库未初始化，无法保存任务源凭据")
                    ref = make_ref("project", name, "task_source", sid)
                    store.set(ref, credential)
                    src["credential_ref"] = ref
                else:
                    raw_ref = str(src.get("credential_ref") or "").strip()
                    # credential_ref 只能由系统生成：调用方只能提交明文 credential 或留空
                    # 沿用已存引用；拒绝手填/指向别处秘密的 secret:// 引用（防借引用外带）
                    if raw_ref and raw_ref != prev_ref:
                        raise ValueError(
                            f"任务来源 {sid} 的 credential_ref 只能由系统生成（请改用 credential 提交明文凭据）")
                    if prev_ref:
                        src["credential_ref"] = prev_ref
                    else:
                        src.pop("credential_ref", None)
                prepared.append(src)
            try:
                sources = normalize_task_sources(prepared,
                                                context=f"项目 {name} 的 task_sources")
            except SourceError as e:
                raise ValueError(str(e)) from e
        # 项目级工具开关覆盖：字典则校验（未知工具名/禁 finish/非 bool 立刻报错），
        # 显式 null 或空字典=清除覆盖（跟随全局）
        tools_raw = data.get("tools")
        if tools_raw is not None and not isinstance(tools_raw, dict):
            raise ValueError("tools 覆盖必须是「工具名: true/false」字典或 null")
        tools = validate_tools_map(tools_raw, context=f"项目 {name} 的 tools") or None
        # 项目级访问权限模式覆盖：合法枚举或 null/缺失（跟随全局）
        perm_raw = data.get("permission_mode")
        perm = (validate_permission_mode(perm_raw,
                                         context=f"项目 {name} 的 permission_mode")
                if perm_raw else None)
        # 项目级审查配置：开关（三态 null=跟随全局）、模型绑定（部分覆盖全局
        # review.llm；api_key 三态同 llm）、返工次数（null=跟随全局，1~10）
        review_enabled_raw = data.get("review_enabled")
        if review_enabled_raw is not None and not isinstance(review_enabled_raw, bool):
            raise ValueError("review_enabled 必须是布尔值或 null（跟随全局）")
        review_llm_raw = data.get("review_llm")
        if review_llm_raw is not None and not isinstance(review_llm_raw, dict):
            raise ValueError("review_llm 绑定必须是键值对字典或 null")
        review_llm = None
        if isinstance(review_llm_raw, dict):
            review_llm_data = prepare_llm_mapping(
                dict(review_llm_raw), make_ref("project", name, "review"),
                fallback=existing.review_llm if existing is not None else None,
                store=get_secret_store())
            review_llm = normalize_review_llm(review_llm_data) or None
            if review_llm:
                # 显式 null/全空=清除绑定（回继承全局），同 llm 绑定语义
                resolve_review_llm(self.config.review, review_llm,
                                   context=f"项目 {name} 的 review_llm")
        review_rounds_raw = data.get("review_max_rounds")
        review_rounds = None
        if review_rounds_raw is not None:
            try:
                review_rounds = int(review_rounds_raw)
            except (TypeError, ValueError) as e:
                raise ValueError(f"review_max_rounds 必须是整数：{e}") from e
            if not (review_rounds == -1 or 1 <= review_rounds <= 10):
                raise ValueError(f"review_max_rounds 应为 -1（不设上限）或 1~10（当前：{review_rounds}）")
        debug_hosts_raw = data.get("debug_allowed_hosts")
        debug_hosts = (
            validate_allowed_hosts(debug_hosts_raw, context=f"项目 {name} 的 debug_allowed_hosts")
            if debug_hosts_raw is not None else None
        )
        cam_raw = data.get("commit_and_merge")
        commit_and_merge = bool(cam_raw) if cam_raw is not None else None
        # 提交身份覆盖：null/缺失 = 继承全局；非空串 = 覆盖
        git_author_name = (str(data.get("git_author_name")).strip()
                           if data.get("git_author_name") is not None else None)
        git_author_email = (str(data.get("git_author_email")).strip()
                            if data.get("git_author_email") is not None else None)

        # 项目小组编排：null / 缺失 = 沿用单兵模式；成员 llm.api_key 三态同其它密钥字段
        # （键缺失=保持原值；带键含空串=新值/清除）
        team = None
        if "team" in data and data.get("team") is not None:
            team_raw = data.get("team")
            if not isinstance(team_raw, dict):
                raise ValueError("team 配置必须是字典或 null")
            team_data = dict(team_raw)
            members_in = team_data.get("members") or []
            if not isinstance(members_in, list):
                raise ValueError("team.members 必须是列表")
            old_members = {m.id: m for m in (existing.team.members if existing and existing.team else [])}
            merged_members = []
            for m in members_in:
                if not isinstance(m, dict):
                    raise ValueError("team.members 每项必须是字典")
                m2 = dict(m)
                old = old_members.get(str(m2.get("id") or "").strip())
                # 成员级执行器：未携带该键的旧调用方保持原值（显式 ""=清除并继承项目）
                if old is not None:
                    m2.setdefault("runner", old.runner)
                    m2.setdefault("harness", old.harness)
                    if old.produces_code is not None:
                        m2.setdefault("produces_code", old.produces_code)
                m_llm = m2.get("llm")
                if isinstance(m_llm, dict):
                    mid = str(m2.get("id") or "").strip()
                    m2["llm"] = prepare_llm_mapping(
                        dict(m_llm), make_ref("project", name, "member", mid, "llm"),
                        fallback=old.llm if old is not None else None,
                        store=get_secret_store())
                merged_members.append(m2)
            team_data["members"] = merged_members
            team = validate_project_team(
                team_data, self.config.agent_profiles, self.config.llm,
                context=f"项目 {name} 的 team",
                harnesses=self.config.harnesses)
        elif existing is not None and "team" not in data:
            # 兼容未携带 team 键的旧调用方（如 toggleProject 回传遗漏）：保持原值不清空
            team = existing.team

        # 合入前 CI 门禁 / 确定性质量门：缺键=保持原值（兼容旧调用方）；显式 null=清除
        if "ci" in data:
            ci_allowed = (allowed if allowed is not None else
                          resolve_commands(self.config.commands,
                                           ProjectConfig(name=name, path=path)))
            ci = validate_project_ci(data.get("ci"), context=f"项目 {name} 的 ci",
                                     allowed_commands=ci_allowed)
        else:
            ci = existing.ci if existing is not None else None
        if "quality_gate" in data:
            quality = validate_project_quality(data.get("quality_gate"),
                                               context=f"项目 {name} 的 quality_gate")
        else:
            quality = existing.quality_gate if existing is not None else None
        if "code_graph" in data:
            code_graph = validate_code_graph_override(
                data.get("code_graph"), context=f"项目 {name} 的 code_graph")
        else:
            code_graph = existing.code_graph if existing is not None else None
        if "replan" in data:
            replan = validate_replan_override(
                data.get("replan"), context=f"项目 {name} 的 replan")
        else:
            replan = existing.replan if existing is not None else None
        # 外部知识引用：缺键=保持原值（兼容旧调用方）；显式 null/[]=清空
        if "knowledge_refs" in data:
            knowledge_refs = normalize_knowledge_refs(
                data.get("knowledge_refs"), context=f"项目 {name} 的 knowledge_refs")
        else:
            knowledge_refs = existing.knowledge_refs if existing is not None else None

        # 编码执行器：缺键=保持原值（兼容未携带 runner 的旧调用方）
        if "runner" in data:
            runner = str(data.get("runner") or "builtin").strip().lower()
        else:
            runner = existing.runner if existing is not None else "builtin"
        if runner not in ("builtin", "external"):
            raise ValueError(f"项目 {name} 的 runner 只能是 builtin / external")
        if "harness" in data:
            harness = str(data.get("harness") or "").strip()
        else:
            harness = existing.harness if existing is not None else ""
        if runner == "external":
            if not harness:
                raise ValueError(f"项目 {name} 选择 external runner 时必须配置 harness")
            if harness not in self.config.harnesses:
                raise ValueError(f"项目 {name} 的 harness 引用了不存在的注册项：{harness!r}")
        elif harness:
            raise ValueError(f"项目 {name} 的 harness 仅在 runner=external 时可用")

        draft = ProjectConfig(
            name=name, path=path, enabled=bool(data.get("enabled", True)),
            tasks_dir=tasks_dir, guide_file=guide_file,
            max_tasks_per_cycle=max_tasks, max_agent_turns=max_turns,
            allowed_commands=allowed, allowed_branch=branch, llm=llm, repo=repo,
            task_sources=sources,
            premerge_test_enabled=premerge_enabled,
            premerge_test_command=list(premerge_command) if premerge_command else None,
            ci=ci, quality_gate=quality,
            code_graph=code_graph, replan=replan,
            knowledge_refs=knowledge_refs,
            runner=runner, harness=harness,
            tools=tools, permission_mode=perm,
            review_enabled=review_enabled_raw,
            review_llm=review_llm,
            review_max_rounds=review_rounds,
            debug_allowed_hosts=debug_hosts,
            commit_and_merge=commit_and_merge,
            git_author_name=git_author_name or None,
            git_author_email=git_author_email or None,
            team=team,
        )
        if draft.premerge_test_enabled:
            from orcsy.tools.cmd import check_command_allowed
            allowed_cmd, reason = check_command_allowed(
                draft.premerge_test_command or [], resolve_commands(self.config.commands, draft))
            if not allowed_cmd:
                raise ValueError(f"合入前重测命令不允许：{reason}")
        # 审查模型互斥校验（R4）：配置了审查模型且开关生效时，与该项目生效
        # 任务模型同名即拒绝保存（400，前端红字提示同一文案）；含小组各启用
        # 成员的生效模型——成员撞名会让该成员审查在运行期被静默跳过
        conflicts = iter_project_review_conflicts(
            self.config.llm, self.config.review, self.config.agent_profiles,
            self.config.tools, draft)
        if conflicts:
            raise ValueError("\n".join(conflicts))
        return draft

    def _save_config(self, cfg: AppConfig) -> None:
        """把配置对象写回 config.yaml（序列化实现在 config.save_config，逐字不变）。"""
        save_config(cfg)

    def _apply_config(self, new_cfg: AppConfig) -> None:
        self.config = new_cfg
        from orcsy.llm import configure_runtime_timeout
        configure_runtime_timeout(new_cfg.llm.timeout_seconds)
        from orcsy.runtime.lsp import configure_lsp
        configure_lsp(new_cfg.lsp)
        # Windows 沙箱 ACL 台账目录（卸载清理跨重启依据）；windows_sandbox 依赖
        # ctypes.wintypes，仅 Windows 可导入，非 Windows 跳过
        try:
            from orcsy.security.windows_sandbox import configure_grants_dir
            configure_grants_dir(
                new_cfg.source_path.parent / "state" if new_cfg.source_path else None)
        except (ImportError, ValueError):
            pass
        # 镜像源运行时随配置重建（custom/disabled 可能变了；测速边车路径不变）
        self.mirror_runtime = mirror_runtime_for(new_cfg)
        # 技能库根目录随配置刷新（看板侧 agent 构建/技能列表共用）
        self.skills_dir = skills_lib.skills_base(new_cfg)
        # 任务结束提醒开关随配置刷新（看板保存后立即生效，无需重启）
        notify.configure(new_cfg.notify)
        # 外部告警规则/通道随配置刷新（发送线程按需启动）
        alerts.configure(new_cfg)
        masking.configure(new_cfg.masking)
        # 出网白名单随配置热生效（模型/Issue/镜像/更新源主机重新推导）
        init_egress(new_cfg)
        # 运行台账（V1-R1）：同目录只更新选项；改目录则后台迁移历史记录
        apply_runlog_config(new_cfg)
        # 预算硬闸：限额与单价表热生效
        configure_budget(new_cfg.budget)
        init_budget_store(new_cfg, force=True)
        # 熔断阈值热生效；状态文件位置不变
        configure_resilience(new_cfg.resilience)
        init_resilience_store(new_cfg, force=True)
        # 任务审批门：全局开关/超时策略热生效（与调度器 reload_config 同源配置）
        task_approval_mod.configure(new_cfg.task_approval)
        # agents 覆盖全部项目（含停用的，便于看板展示与编辑）；
        # 调度器只留启用的（reload_config 已按 enabled 过滤）
        self.agents = self._build_agents(new_cfg)

    def _build_agents(self, cfg: AppConfig) -> dict[str, ProjectAgent]:
        """按配置构建全部项目的 ProjectAgent 映射（__init__ 与 _apply_config 共用）。"""
        return {p.name: ProjectAgent(p, resolve_llm(cfg.llm, p.llm,
                                                    context=f"项目 {p.name} 的 llm"),
                                     skills_base=self.skills_dir,
                                     state_dir=claims_state_dir(cfg),
                                     tools=resolve_tools(cfg.tools, p.tools),
                                     permission_mode=resolve_permission_mode(cfg.permissions, p),
                                     permission_timeout_minutes=cfg.permissions.timeout_minutes,
                                     allowed_commands=resolve_commands(cfg.commands, p),
                                     extra_env=cfg.env.vars or None,
                                     mirror_runtime=self.mirror_runtime,
                                     path_autofix=cfg.env.path_autofix,
                                     review_cfg=cfg.review,
                                     local_debug=cfg.local_debug,
                                     commit_and_merge=resolve_commit_and_merge(cfg.git, p),
                                     git_author=resolve_git_author(cfg.git, p),
                                     risk_approval_cfg=cfg.risk_approval,
                                     approval_providers=cfg.approval_providers,
                                     approvers=cfg.approvers,
                                     operation_policy=cfg.operation_policy,
                                     exec_sandbox=cfg.exec_sandbox,
                                     transactional_sandbox=cfg.transactional_sandbox,
                                     code_graph=resolve_code_graph(cfg.code_graph, p),
                                     replan_cfg=resolve_replan(cfg.replan, p),
                                     harnesses=cfg.harnesses,
                                     agent_profiles=cfg.agent_profiles,
                                     global_tools=cfg.tools)
                for p in cfg.projects}

    def backup_config_now(self, data: dict) -> dict:
        """手动触发一次配置备份：创建归档并按 backup.target 推送（本地/远端）。"""
        import httpx

        from orcsy.security.egress import EgressDenied
        from orcsy.storage import StorageError
        from orcsy.storage.backup import do_backup

        try:
            result = do_backup(self.config)
        except httpx.HTTPStatusError as e:
            raise ValueError(
                f"备份推送到目标失败：{_http_status_hint(e.response.status_code)}"
                f"（{e.response.url}）") from e
        except (httpx.HTTPError, StorageError, EgressDenied) as e:
            raise ValueError(f"备份推送到目标失败：{e}") from e
        return {"ok": True, **result}

    def archive_project_now(self, data: dict) -> dict:
        """手动触发一次项目归档：打包并推送。body: {project: 项目名}。"""
        import httpx

        from orcsy.config import resolve_storage_target
        from orcsy.security.egress import EgressDenied
        from orcsy.storage import StorageError, build_provider
        from orcsy.storage.archive import archive_prefix, archive_project, push_archive

        name = str((data or {}).get("project") or "").strip()
        if not name:
            raise ValueError("缺少 project 参数")
        project = next((p for p in self.config.projects if p.name == name), None)
        if project is None:
            raise ValueError(f"项目未找到：{name}")
        if self.config.source_path is None:
            raise ValueError("配置来源未知，无法归档")
        base = self.config.source_path.parent
        target = resolve_storage_target(self.config.storage_targets, self.config.archive.target)
        provider = build_provider(target, base_dir=base)
        archive = archive_project(project, data_dir=base,
                                  include_runs=self.config.archive.include_runs,
                                  keep_last=self.config.archive.keep_last)
        handle = str(archive)
        if provider.kind != "local":
            try:
                handle = push_archive(archive, provider,
                                      keep_last=self.config.archive.keep_last,
                                      prefix=archive_prefix(project.name))
            except httpx.HTTPStatusError as e:
                raise ValueError(
                    f"归档推送到 {provider.kind} 目标失败："
                    f"{_http_status_hint(e.response.status_code)}（{e.response.url}）") from e
            except (httpx.HTTPError, StorageError, EgressDenied) as e:
                raise ValueError(f"归档推送到 {provider.kind} 目标失败：{e}") from e
        return {"ok": True, "path": str(archive), "handle": handle, "kind": provider.kind}

    def storage_probe(self, data: dict) -> dict:
        """测试一个存储目标（WebDAV 会列子目录）。body 为目标字段（type/url/…）。"""
        from orcsy.config import _parse_storage_target
        from orcsy.storage import build_provider, probe_provider

        raw = (data or {}).get("target") or data or {}
        target = _parse_storage_target("probe", raw)
        provider = build_provider(target, base_dir=self.config.source_path.parent
                                  if self.config.source_path else None)
        return probe_provider(provider)

    @_secret_transaction
    def save_project(self, data: dict) -> dict:
        """新建或修改项目并持久化 + 热重载。original_name 用于重命名。"""
        original = data.get("original_name")
        original = str(original).strip() if original else None
        proj = self._project_payload(data, original_name=original)

        names = [p.name for p in self.config.projects]
        old_proj = None
        if original is None:
            if proj.name in names:
                raise ValueError(f"项目名已存在：{proj.name}")
            self.config.projects.append(proj)
            action = "新建"
        else:
            if original not in names:
                raise ValueError(f"项目不存在：{original}")
            idx = names.index(original)
            if proj.name != original and proj.name in names:
                raise ValueError(f"项目名已存在：{proj.name}")
            old_proj = self.config.projects[idx]
            self.config.projects[idx] = proj
            action = "修改"
            if proj.name != original:
                # 项目改名：同步重映射专属技能的 scope（悬空 scope 无害但会失效）
                for s in skills_lib.load_skills(self.skills_dir):
                    if s.scope == original and not s.error:
                        try:
                            skills_lib.set_skill_meta(s.path, scope=proj.name)
                        except OSError as e:
                            log.warning("技能 %s 的 scope 重映射失败：%s", s.name, e)

        # 新项目（含导入现有项目）：只初始化任务目录与 AGENT.md，均不覆盖已有；
        # 不再生成示例任务等其它文件，已有代码的项目根目录保持干净
        created = []
        tasks_dir = proj.path / proj.tasks_dir
        if not tasks_dir.exists():
            tasks_dir.mkdir(parents=True, exist_ok=True)
            created.append(f"{proj.tasks_dir}/")
        guide = proj.path / proj.guide_file
        if not guide.exists():
            from orcsy.runtime.templates import default_guide
            # 请求里带了 stack/run/test 键（新建项目对话框）就按用户填的来，
            # 没带（CLI init / 老调用方）才走自动探测
            if any(k in data for k in ("stack", "run", "test")):
                overrides = {k: str(data.get(k) or "").strip()
                             for k in ("stack", "run", "test")}
            else:
                overrides = None
            guide.write_text(
                default_guide(proj.name, proj.path, overrides=overrides),
                encoding="utf-8")
            created.append(proj.guide_file)

        # 新项目/导入项目：git 就绪——非仓库则 git init，是仓库则补齐 .gitignore
        # （任务目录 / AGENT.md / worktree 不入版本库）。已有条目与用户内容一律
        # 不动；git 不可用等失败只记日志，不阻断建项。
        git_notes = git_service.bootstrap_project_git(proj) if original is None else []

        # QA 回归上限调高：此前因轮次超限受阻的任务立即重新入队，避免用户
        # 看到「配置已保存但任务仍 blocked」而误以为必须重启。
        requeued: list[str] = []
        if (old_proj is not None and proj.team and old_proj.team
                and proj.team.enabled):
            old_cap = int(getattr(old_proj.team, "max_qa_rounds", 3))
            new_cap = int(getattr(proj.team, "max_qa_rounds", 3))
            # -1 = 不设上限，比较时当作无穷大
            cap_value = lambda c: float("inf") if c < 0 else c  # noqa: E731
            if cap_value(new_cap) > cap_value(old_cap):
                try:
                    requeued = _svc_requeue_qa_blocked_tasks(proj, new_cap)
                except Exception:  # noqa: BLE001 — 自动重入队是旁路
                    log.exception("调高 QA 回归上限后自动重新入队失败（忽略）")

        self.scheduler.reload_config(self.config)
        self._apply_config(self.config)
        self._save_config(self.config)
        log.info("Web %s项目 %s（%s）", action, proj.name, proj.path)
        return {"ok": True, "created": created, "git": git_notes, "requeued": requeued,
                "message":
                f"已{action}项目 {proj.name}"
                + (f"，初始化了 {'、'.join(created)}" if created else "")
                + (f"；{'；'.join(git_notes)}" if git_notes else "")
                + (f"；已自动重新入队 {len(requeued)} 个因 QA 轮次超限受阻的任务"
                   if requeued else "")}

    def sync_project_issues(self, body: dict) -> dict:
        """拉取绑定仓库的 open Issues 导入任务队列（单向；去重含 done/ 归档）。"""
        # 兼容两种键名：项目级端点惯例是 name（与 /api/project/delete 一致）
        name = str(body.get("name") or body.get("project") or "").strip()
        agent = self.agents.get(name)
        if agent is None:
            raise ValueError(f"项目不存在：{name}")
        repo = agent.project.repo
        if not repo:
            raise ValueError(f"项目 {name} 未绑定远程仓库（项目设置里先填仓库 URL）。")
        try:
            result = sync_issues(name, repo, agent.tasks_dir)
        except IssueError as e:
            raise ValueError(str(e)) from e
        imported, skipped = result["imported"], result["skipped"]
        log.info("Web 项目 %s 拉取 Issues：导入 %d，跳过 %d（共 %d）",
                 name, imported, skipped, result["total"])
        return {"ok": True, "imported": imported, "skipped": skipped,
                "message": (f"导入 {imported} 个 Issue 为任务，跳过 {skipped} 个已存在"
                            if imported or skipped else
                            f"仓库没有新的 open Issue（共 {result['total']} 条）")}

    def refresh_exchange_rate(self) -> dict:
        """看板「立即更新汇率」：自动模式下强制重新获取；手动模式原样返回当前值。"""
        from orcsy.integrations.exchange_rate import SOURCE_MANUAL, current, refresh_now, source_mode
        budget = self.config.budget
        if source_mode(budget) == SOURCE_MANUAL:
            return {"ok": True, "refreshed": False, "rate_info": current(budget),
                    "message": "当前为手动汇率，无需更新"}
        info = refresh_now(budget)
        log.info("Web 手动更新汇率：%s（来源：%s）", info["rate"], info["label"])
        return {"ok": True, "refreshed": not info["stale"], "rate_info": info}

    def _task_source_project(self, body: dict) -> tuple[str, Any]:
        name = str(body.get("project") or body.get("name") or "").strip()
        agent = self.agents.get(name)
        if agent is None:
            raise ValueError(f"项目不存在：{name}")
        return name, agent

    def _task_source_credential(self, name: str, cfg: dict, body: dict) -> str:
        """草稿凭据优先；否则解析已保存的 credential_ref（仅内存，不落日志）。

        看板外发的来源不携带 credential_ref（零明文/零内部引用），编辑已保存来源时
        按 source.id 在项目配置里回查已存引用，测试/选面板不必重新输入 PAT。
        """
        from orcsy.security.secret_store import SecretStoreError
        from orcsy.task_sources import resolve_credential
        credential = str(body.get("credential") or "").strip()
        cfg = cfg if isinstance(cfg, dict) else {}
        ref = str(cfg.get("credential_ref") or "").strip()
        if not credential and not ref:
            sid = str(cfg.get("id") or "").strip()
            agent = self.agents.get(name) if sid else None
            for src in (getattr(agent.project, "task_sources", None) or []) if agent else []:
                if str(src.get("id") or "") == sid and src.get("credential_ref"):
                    ref = str(src["credential_ref"])
                    break
        if not credential and ref:
            try:
                credential = resolve_credential({"credential_ref": ref}, get_secret_store())
            except SecretStoreError as e:
                raise ValueError(str(e)) from e
        return credential

    def task_sources_test(self, body: dict) -> dict:
        """用草稿配置测试连通性/版本（不保存、不写任务）。"""
        from orcsy.task_sources import SourceError, test_source
        name, _agent = self._task_source_project(body)
        try:
            credential = self._task_source_credential(name, body.get("source") or {}, body)
            info = test_source(body.get("source"), credential)
        except SourceError as e:
            raise ValueError(str(e)) from e
        return {"ok": True, **info}

    def task_sources_scopes(self, body: dict) -> dict:
        """返回草稿凭据下可选的面板/列表（不保存、不写任务）。"""
        from orcsy.task_sources import SourceError, list_scopes
        name, _agent = self._task_source_project(body)
        try:
            credential = self._task_source_credential(name, body.get("source") or {}, body)
            scopes = list_scopes(body.get("source"), credential)
        except SourceError as e:
            raise ValueError(str(e)) from e
        return {"ok": True, "scopes": scopes}

    def task_sources_sync(self, body: dict) -> dict:
        """手动同步任务源：preview 只预览不落盘；item_ids 勾选导入。审计只记数量。"""
        from orcsy.security.secret_store import SecretStoreError
        from orcsy.task_sources import SourceError, resolve_credential, sync_task_source
        name, agent = self._task_source_project(body)
        sid = str(body.get("source_id") or "").strip()
        src = next((s for s in (getattr(agent.project, "task_sources", None) or [])
                    if str(s.get("id") or "") == sid), None)
        if src is None:
            raise ValueError(f"项目 {name} 未配置任务源：{sid}")
        if not src.get("enabled", True):
            raise ValueError(f"任务源 {sid} 已禁用，请先在项目设置里启用")
        preview = bool(body.get("preview"))
        item_ids = body.get("item_ids") or None
        try:
            credential = resolve_credential(src, get_secret_store())
            result = sync_task_source(name, src, agent.tasks_dir, credential=credential,
                                     preview=preview, item_ids=item_ids)
        except (SourceError, SecretStoreError) as e:
            self.scheduler.task_source_status[(name, sid)] = {
                "interval": int((src.get("pull") or {}).get("interval_seconds") or 0),
                "last_error": str(e)[:300], "imported": 0, "skipped": 0, "failed": 0,
            }
            raise ValueError(str(e)) from e
        if not preview:
            self.scheduler.task_source_status[(name, sid)] = {
                "interval": int((src.get("pull") or {}).get("interval_seconds") or 0),
                "imported": result["imported"], "skipped": result["skipped"],
                "failed": result["failed"], "total": result["total"],
                "last_error": "", "last_run_at": result.get("last_run_at", ""),
            }
            try:
                get_audit_log().record(
                    "task_source.sync", actor="user", target=f"{name}/{sid}",
                    detail={"imported": result["imported"], "skipped": result["skipped"],
                            "failed": result["failed"]})
            except Exception:  # noqa: BLE001 — 审计失败不影响同步
                log.warning("审计写入失败（忽略）：task_source.sync", exc_info=True)
        summary = (f"预览 {result['total']} 条" if preview else
                   f"导入 {result['imported']}，跳过 {result['skipped']}，"
                   f"失败 {result['failed']}（共 {result['total']}）")
        log.info("Web 项目 %s 同步任务源 %s：%s", name, sid, summary)
        return {"ok": True, **result}

    def delete_project(self, data: dict) -> dict:
        name = str(data.get("name", "")).strip()
        names = [p.name for p in self.config.projects]
        if name not in names:
            raise ValueError(f"项目不存在：{name}")
        self.config.projects.pop(names.index(name))
        self.scheduler.reload_config(self.config)
        self._apply_config(self.config)
        self._save_config(self.config)
        log.info("Web 删除项目 %s（仅移出配置，未删磁盘文件）", name)
        return {"ok": True, "message": f"已移除项目 {name}（项目目录未删除）"}

    def open_project_folder(self, data: dict) -> dict:
        """用系统文件管理器打开项目根目录（看板「打开文件夹」按钮）。"""
        name = str(data.get("name", "")).strip()
        agent = self.agents.get(name)
        if agent is None:
            raise ValueError(f"未知项目：{name}")
        path = agent.project.path
        if not path.is_dir():
            raise ValueError(f"项目目录不存在：{path}")
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606 — 本机用户主动打开自己的项目目录
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            try:
                subprocess.Popen([opener, str(path)])
            except OSError as e:
                # 无头/容器部署：服务器上没有桌面会话，无法弹出文件夹——
                # 明确告知路径，让用户走 SFTP/云控制台文件管理器
                raise ValueError(
                    f"当前部署无法打开服务器上的文件夹（{opener} 不可用）。"
                    f"项目目录：{path}（可通过 SFTP 或云控制台文件管理器访问）") from e
        log.info("Web 打开项目文件夹 %s（%s）", name, path)
        return {"ok": True, "path": str(path)}

    def manual_commit_project(self, data: dict) -> dict:
        """人工把关确认：将主工作区已落地的未提交变更在主分支执行 git commit（可选推送）。

        exclude：本次不提交的文件名列表（如临时测试产物），这些文件保留在工作区。
        """
        return git_service.manual_commit(self.agents, data)

    def project_file_diff(self, data: dict) -> dict:
        """人工把关提交页：查看单个文件在主工作区的未提交改动 diff（实现在 git_service）。"""
        return git_service.file_diff(self.agents, data)

    def discard_project_files(self, data: dict) -> dict:
        """丢弃指定文件的未提交改动（实现在 git_service）。"""
        return git_service.discard_files(self.agents, data)

    def git_init_project(self, data: dict) -> dict:
        """为非 Git 目录一键初始化 Git 仓库并创建基础提交与忽略规则（实现在 git_service）。"""
        return git_service.git_init(self.agents, data)
