"""models 领域 AppState mixin（模型能力探测 / 拉取 / 测试 / 提交说明 / 浏览器探测）。"""

from __future__ import annotations

import json
import os

from orcsy.llm import LLMError, list_models, test_connection
from orcsy.web.common import log


class WebStateModelsMixin:
    """AppState 的模型与 LLM 接口方法集；由 web.state.AppState 继承组合。"""

    @staticmethod
    def _clean_tier_capability(raw: object) -> dict | None:
        if not isinstance(raw, dict):
            return None
        values = raw.get("values")
        if not isinstance(values, list):
            values = []
        vals: list[str] = []
        seen: set[str] = set()
        for item in values[:64]:
            text = str(item or "").strip().lower()
            if text and text not in seen:
                seen.add(text)
                vals.append(text)
        supported = bool(raw.get("supported")) and bool(vals)
        return {
            "supported": supported,
            "param": str(raw.get("param") or "").strip(),
            "values": vals if supported else [],
            "needs_thinking": bool(raw.get("needs_thinking")),
            "source": str(raw.get("source") or "").strip(),
        }

    def _load_model_caps(self) -> dict[str, dict]:
        try:
            raw = json.loads(self._model_caps_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        out: dict[str, dict] = {}
        for key, value in raw.items():
            cap = self._clean_tier_capability(value)
            if cap is not None:
                out[str(key)] = cap
        return out

    def _save_model_caps(self) -> None:
        try:
            self._model_caps_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._model_caps_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._model_caps, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, self._model_caps_path)
        except OSError as e:
            log.warning("模型档位能力缓存写入失败（忽略）：%s", e)

    def _remember_model_caps(self, provider: str, base_url: str,
                             models: list[dict]) -> None:
        from orcsy.runtime.model_tiers import capability_key
        for m in models:
            mid = str(m.get("id") or "").strip()
            if not mid:
                continue
            cap = self._clean_tier_capability(m.get("tier"))
            if cap is None:
                cap = {"supported": False, "param": "", "values": [],
                       "needs_thinking": False, "source": ""}
            key = capability_key(provider, base_url, mid)
            self._model_caps.pop(key, None)
            self._model_caps[key] = cap
        while len(self._model_caps) > 5000:
            self._model_caps.pop(next(iter(self._model_caps)), None)
        self._save_model_caps()

    def _configured_model_caps(self) -> dict[str, dict]:
        """当前配置实际引用到的模型 → 厂商回报的档位能力（state 只带这些）。"""
        try:
            from orcsy.config import resolve_llm, resolve_project_team_members, resolve_review_llm
            from orcsy.runtime.model_tiers import capability_key
            llms: list[object] = [self.config.llm]
            if self.config.review.llm is not None:
                llms.append(self.config.review.llm)
            for prof in self.config.agent_profiles.values():
                if prof.llm:
                    try:
                        llms.append(resolve_llm(
                            self.config.llm, prof.llm,
                            context=f"预设 {prof.id} 的 llm"))
                    except Exception:  # noqa: BLE001 — 单条异常不影响状态输出
                        pass
            for proj in self.config.projects:
                if proj.llm:
                    try:
                        llms.append(resolve_llm(
                            self.config.llm, proj.llm,
                            context=f"项目 {proj.name} 的 llm"))
                    except Exception:  # noqa: BLE001
                        pass
                if proj.review_llm:
                    try:
                        resolved_review = resolve_review_llm(
                            self.config.review, proj.review_llm,
                            context=f"项目 {proj.name} 的 review_llm")
                        if resolved_review is not None:
                            llms.append(resolved_review)
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    team = resolve_project_team_members(
                        proj, self.config.agent_profiles,
                        self.config.llm, self.config.tools)
                    for member in team.values():
                        llms.append(member.get("llm"))
                except Exception:  # noqa: BLE001
                    pass
            out: dict[str, dict] = {}
            for llm in llms:
                if llm is None:
                    continue
                key = capability_key(
                    getattr(llm, "provider", ""),
                    getattr(llm, "base_url", ""),
                    getattr(llm, "model", ""))
                cap = self._model_caps.get(key)
                if cap is not None:
                    out[key] = cap
            return out
        except Exception:  # noqa: BLE001 — 状态输出旁路
            return {}

    def fetch_models(self, data: dict) -> dict:
        """拉取大模型服务的模型列表（请求体缺省时回退到已保存的接入配置）。"""
        llm = self.config.llm
        provider = str(data.get("provider") or llm.provider).strip().lower()
        base_url = str(data.get("base_url") or llm.base_url).strip()
        api_key = str(data.get("api_key") or llm.api_key).strip()
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("API 地址必须以 http(s):// 开头")
        try:
            models = list_models(provider, base_url, api_key, llm.timeout_seconds)
        except LLMError as e:
            return {"ok": False, "message": str(e)}
        if not models:
            return {"ok": False, "message": "服务返回了空模型列表，请检查 API 地址与密钥"}
        # OpenAI 兼容服务通常不带窗口元数据，用内置规格表补全（未命中保持 None）
        from orcsy.llm import model_spec

        for m in models:
            if m["context_window"] is None or m["max_output_tokens"] is None:
                spec = model_spec(m["id"])
                if spec:
                    m["context_window"] = m["context_window"] or spec[0]
                    m["max_output_tokens"] = m["max_output_tokens"] or spec[1]
        # 缓存模型规格：保存配置时按模型上报值钳制/校验 max_tokens 与上下文窗口
        for m in models:
            if m["context_window"] is not None or m["max_output_tokens"] is not None:
                self._model_meta[str(m["id"])] = m
        # 缓存厂商回报的档位能力（仅这份列表里的模型会显示档位选择）
        self._remember_model_caps(provider, base_url, models)
        return {"ok": True, "models": models}

    def test_model(self, data: dict) -> dict:
        """测试大模型连通性（看板「测试连接」按钮）：一条极短对话验证网络/密钥/模型名。

        请求体缺省字段回退到已存配置（与 fetch_models 同模式），看板可用表单
        草稿值在保存前先行测试。
        """
        llm = self.config.llm
        provider = str(data.get("provider") or llm.provider).strip().lower()
        base_url = str(data.get("base_url") or llm.base_url).strip()
        api_key = str(data.get("api_key") or llm.api_key).strip()
        model = str(data.get("model") or llm.model).strip()
        if provider not in ("openai", "anthropic"):
            raise ValueError(f"provider 不合法：{provider}（openai / anthropic）")
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("API 地址必须以 http(s):// 开头")
        if not model:
            raise ValueError("model 不能为空")
        try:
            r = test_connection(provider, base_url, api_key, model, llm.timeout_seconds)
        except LLMError as e:
            return {"ok": False, "message": str(e)}
        reply = r["reply"]
        message = f"连接成功（{r['elapsed_seconds']}s）"
        if reply:
            message += f" · 模型回复：{reply}"
        else:
            message += " · 模型未返回正文（推理模型常见，连接本身正常）"
        log.info("Web 测试模型连通：model=%s %.1fs ok", model, r["elapsed_seconds"])
        return {"ok": True, "reply": reply,
                "elapsed_seconds": r["elapsed_seconds"], "message": message}

    def generate_commit_message(self, data: dict) -> dict:
        """人工把关提交页「AI 生成」：按项目生效模型读工作区 diff 生成提交说明。

        diff 来源与审查/台账一致（executor._workspace_diff：主仓库 + 嵌套子仓库），
        单轮无工具请求；模型取项目级 llm 覆盖（与任务执行同模型），请求失败返回
        ok:false + 原因（不打断页面）。exclude 与提交接口同格式（按仓库分组的
        排除项），传入时生成上下文跳过这些文件，避免把不提交的临时产物写进说明。
        """
        from orcsy.config import resolve_llm
        from orcsy.llm import LLMError, generate_commit_message

        name = str(data.get("name") or data.get("project") or "").strip()
        agent = self.agents.get(name)
        if agent is None:
            raise ValueError(f"未知项目：{name}")
        # 项目生效模型：项目级覆盖 > 全局（与任务执行一致）
        cfg = resolve_llm(self.config.llm, agent.project.llm, context="llm")
        exclude_raw = data.get("exclude")
        exclude = (exclude_raw if isinstance(exclude_raw, (dict, list, tuple, set))
                   else None)
        diff = (agent.executor._workspace_diff(exclude=exclude)
                if agent.executor.is_git_repo else "")
        if not diff.strip():
            return {"ok": False,
                    "message": "当前没有可分析的改动（工作区干净），无法生成提交说明"}
        try:
            gen_kwargs: dict = {
                "enable_thinking": cfg.enable_thinking,
                "max_tokens": cfg.max_tokens or 4096,
            }
            if cfg.reasoning_effort:
                gen_kwargs["reasoning_effort"] = cfg.reasoning_effort
            r = generate_commit_message(cfg.provider, cfg.base_url, cfg.api_key,
                                        cfg.model, diff, cfg.timeout_seconds,
                                        **gen_kwargs)
        except LLMError as e:
            log.warning("AI 生成提交说明失败（%s）：%s", name, e)
            return {"ok": False, "message": str(e)}
        log.info("Web AI 生成提交说明（%s）：%.1fs model=%s", name,
                 r["elapsed_seconds"], cfg.model)
        return {"ok": True, "message": r["message"],
                "elapsed_seconds": r["elapsed_seconds"]}

    def test_browser_api(self, data: dict) -> dict:
        """测试 Chrome / Edge 浏览器连通性与版本探测。"""
        engine = str(data.get("browser") or self.config.local_debug.browser or "auto").strip().lower()
        custom_path = str(data.get("browser_executable") or self.config.local_debug.browser_executable or "").strip()
        import httpx

        from orcsy.browser.discover import find_browser, launch_browser, terminate_browser
        try:
            exe_path, found_engine = find_browser(engine, custom_path)
            proc, port, ws_url, profile_dir = launch_browser(exe_path, headless=True)
            version_info = "未知版本"
            try:
                resp = httpx.get(f"http://127.0.0.1:{port}/json/version", timeout=3.0)
                if resp.status_code == 200:
                    v_data = resp.json()
                    version_info = v_data.get("Browser", v_data.get("product", "未知版本"))
            except Exception:
                pass
            finally:
                terminate_browser(proc, ws_url=ws_url, profile_dir=profile_dir)
            return {
                "ok": True,
                "engine": found_engine,
                "path": exe_path,
                "version": version_info,
                "message": f"探测成功：{found_engine} ({version_info})",
            }
        except Exception as e:
            return {"ok": False, "error": str(e), "message": f"浏览器探测失败：{e}"}
