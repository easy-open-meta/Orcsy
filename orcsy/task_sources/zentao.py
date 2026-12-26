"""禅道（ZenTaoPMS）任务源适配器（M3，design-task-sources.md §5.1）。

- 认证：API Token（``at_`` 开头）直接放 ``Token`` 头；或凭据填 ``账号:密码``，
  调 ``POST /api.php/v1/tokens`` 换 Token（内存缓存、不落盘，401 时自动重登一次）。
- 面板：``task`` 对象按执行（execution）拉取；``story`` / ``bug`` 按产品（product）拉取。
  ``list_scopes`` 按 ``scope.object`` 返回执行（parent=项目名）或产品列表。
- 拉取：``GET /executions/{id}/tasks``、``GET /products/{id}/stories|bugs``，
  统一 ``status=all`` 拉回后在客户端按状态白名单过滤；任务默认只拉 ``wait/doing``，
  需求/Bug 默认排除 ``closed``。需求列表不含 spec/verify，逐条取详情补齐。
- 兼容：仅 REST API v1（18.x+），不兼容旧版 ``?m=...&f=json``；``base_url`` 可带
  子路径，末尾 ``/index.php`` / ``/api.php`` 自动剥离；404/非 JSON 给出明确版本提示。
- 安全：Token 只出现在请求头；错误信息只出现脱敏 URL；HTML 正文走内置 HTML→MD
  （剥离 script/style 等）。
"""

from __future__ import annotations

import hashlib
import html as _html
import time
from typing import Any
from urllib.parse import quote, urlparse

from .base import (
    MAX_BODY_CHARS,
    MAX_TASKS_PER_SYNC,
    ExternalTask,
    Scope,
    SourceError,
    http_json,
)
from .html_md import html_to_markdown

_OBJECTS = ("task", "story", "bug")
_TASK_STATUSES = {"wait", "doing", "done", "pause", "cancel", "closed"}
_OBJECT_LABEL = {"task": "任务", "story": "需求", "bug": "Bug"}
_PAGE_LIMIT = 100
_MAX_PAGES = 20
_TOKEN_TTL = 1800.0
# 禅道新装实例的 default->lang 可能为空；带 Accept-Language 可避免语言包加载失败
_ACCEPT_LANG = "zh-CN,zh;q=0.9,en;q=0.6"
_TOKEN_CACHE: dict[str, tuple[str, float]] = {}


def clear_token_cache() -> None:
    """清空内存 Token 缓存（测试隔离用；生产无调用）。"""
    _TOKEN_CACHE.clear()


def _str(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    return str(value).strip() if isinstance(value, str) else ""


def _int_or_none(value: Any) -> int | None:
    try:
        if isinstance(value, bool) or value is None:
            return None
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


class ZenTaoProvider:
    type = "zentao"
    key = "zt"
    label = "禅道"

    # ---- 基础 ----

    def _base(self, cfg: dict[str, Any]) -> str:
        base = str(cfg.get("base_url") or "").strip().rstrip("/")
        for suffix in ("/api.php", "/index.php"):
            if base.endswith(suffix):
                base = base[:-len(suffix)].rstrip("/")
                break
        return base

    def _api(self, cfg: dict[str, Any], path: str) -> str:
        return self._base(cfg) + "/api.php/v1" + path

    def _scope(self, cfg: dict[str, Any]) -> tuple[dict[str, Any], str]:
        scope = cfg.get("scope")
        if not isinstance(scope, dict):
            scope = {}
        obj = _str(scope.get("object")).lower() or "task"
        if obj not in _OBJECTS:
            raise SourceError("禅道 scope.object 必须是 task / story / bug")
        return scope, obj

    @staticmethod
    def _scope_value(scope: dict[str, Any], *keys: str) -> str:
        for key in keys:
            value = _str(scope.get(key))
            if value:
                return value
        return ""

    @staticmethod
    def _credential_parts(credential: str) -> tuple[str, str, str]:
        """凭据：``token:<token>`` / ``账号:密码`` / 裸 Token（at_...）。"""
        raw = str(credential or "").strip()
        if not raw:
            raise SourceError("禅道需要凭据：API Token（at_ 开头）或 账号:密码（在凭据栏填写）")
        if raw.startswith("token:"):
            token = raw[len("token:"):].strip()
            if not token:
                raise SourceError("禅道的 token: 前缀后不能为空")
            return token, "", ""
        if ":" in raw and not raw.startswith("at_"):
            account, password = raw.split(":", 1)
            account = account.strip()
            if not account or not password:
                raise SourceError("禅道凭据格式应为 账号:密码（或直接填写 API Token）")
            return "", account, password
        return raw, "", ""

    def _token(self, cfg: dict[str, Any], credential: str, *,
               force: bool = False) -> tuple[str, bool]:
        """返回 (Token, 是否支持 401 后自动重登)。"""
        token, account, password = self._credential_parts(credential)
        if not account:
            return token, False
        base = self._base(cfg)
        # 仅用于内存 Token 缓存键；PBKDF2 派生避免明文/快速哈希入键
        cache_key = hashlib.pbkdf2_hmac(
            "sha256", f"{base}\0{account}\0{password}".encode(),
            b"orcsy-zentao-token-cache", 1000).hex()
        now = time.time()
        cached = _TOKEN_CACHE.get(cache_key)
        if not force and cached and cached[1] > now:
            return cached[0], True
        try:
            data = http_json("POST", self._api(cfg, "/tokens"),
                             headers={"Accept-Language": _ACCEPT_LANG},
                             json_body={"account": account, "password": password})
        except SourceError as e:
            if e.status == 400:
                raise SourceError(
                    "禅道登录失败（400）：账号或密码错误，请检查凭据格式「账号:密码」"
                    "（也可改用 API Token）", status=400) from e
            raise self._friendly_error(e) from e
        token = _str(data.get("token")) if isinstance(data, dict) else ""
        if not token:
            raise SourceError("禅道登录失败：响应中缺少 token")
        _TOKEN_CACHE[cache_key] = (token, now + _TOKEN_TTL)
        return token, True

    def _friendly_error(self, e: SourceError) -> SourceError:
        if e.status == 401:
            return SourceError(
                "禅道认证失败（401）：API Token 无效或已过期，或账号密码错误；"
                "请重新生成 Token（推荐），或凭据改用「账号:密码」格式", status=401)
        if e.status == 403:
            return SourceError("禅道拒绝访问（403）：当前账号无权访问该项目/执行/产品",
                               status=403)
        if e.status == 404:
            return SourceError(
                "禅道 REST API 不存在（404）：请确认 base_url 指向禅道根地址"
                "（可带子路径，如 https://zentao.example.com/zentao），且禅道版本为 18.x+"
                "（REST API v1，/api.php/v1）", status=404)
        if "不是 JSON" in str(e):
            return SourceError(
                "禅道 REST API（v1）不可用：请确认 base_url 指向禅道根地址，"
                "且禅道版本为 18.x+（不支持旧版 ?m=task&f=json 接口）")
        if e.status == 400:
            return e
        return e

    def _request(self, cfg: dict[str, Any], credential: str, method: str, path: str, *,
                 params: dict[str, Any] | None = None,
                 json_body: Any = None) -> Any:
        url = self._api(cfg, path)
        token, can_relogin = self._token(cfg, credential)

        def call(tok: str) -> Any:
            return http_json(method, url,
                             headers={"Token": tok, "Accept-Language": _ACCEPT_LANG},
                             params=params, json_body=json_body)

        try:
            return call(token)
        except SourceError as e:
            if e.status == 401 and can_relogin:
                new_token, _ = self._token(cfg, credential, force=True)
                try:
                    return call(new_token)
                except SourceError as e2:
                    raise self._friendly_error(e2) from e2
            raise self._friendly_error(e) from e

    def _list_pages(self, cfg: dict[str, Any], credential: str, path: str,
                    item_key: str, *, params_extra: dict[str, Any] | None = None,
                    limit: int = _PAGE_LIMIT) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        extra = dict(params_extra or {})
        for page in range(1, _MAX_PAGES + 1):
            params = dict(extra)
            params["limit"] = limit
            params["page"] = page
            data = self._request(cfg, credential, "GET", path, params=params)
            if not isinstance(data, dict):
                raise SourceError(f"禅道返回了非预期响应：{path}")
            items = data.get(item_key)
            if not isinstance(items, list):
                items = []
            out.extend(x for x in items if isinstance(x, dict))
            total = _int_or_none(data.get("total"))
            if total is not None and len(out) >= total:
                break
            if len(items) < limit:
                break
        return out

    def _resolve_product(self, cfg: dict[str, Any], credential: str,
                         scope: dict[str, Any], obj: str) -> str:
        pid = self._scope_value(scope, "product_id", "product")
        if pid:
            return pid
        exec_id = self._scope_value(scope, "execution_id", "execution")
        project_id = self._scope_value(scope, "project_id", "project")
        products: list[dict[str, Any]] = []
        if exec_id:
            detail = self._request(cfg, credential, "GET",
                                   f"/executions/{quote(exec_id, safe='')}")
            if isinstance(detail, dict):
                products = [x for x in (detail.get("products") or []) if isinstance(x, dict)]
        if not products and project_id:
            products = self._list_pages(cfg, credential, "/products", "products",
                                        params_extra={"project": project_id, "status": "all"})
        if len(products) == 1:
            resolved = _str(products[0].get("id"))
            if resolved:
                return resolved
        if len(products) > 1:
            raise SourceError(
                f"禅道项目/执行关联了多个产品，请在 scope.product_id 指定产品"
                f"（{_OBJECT_LABEL.get(obj, obj)}拉取需要唯一产品）")
        raise SourceError(
            f"禅道{_OBJECT_LABEL.get(obj, obj)}拉取需要 scope.product_id"
            "（可先点「列出」选择产品）")

    # ---- Provider 协议 ----

    def test(self, cfg: dict[str, Any], credential: str) -> dict[str, Any]:
        data = self._request(cfg, credential, "GET", "/user")
        profile = data.get("profile") if isinstance(data, dict) else None
        if not isinstance(profile, dict):
            raise SourceError(
                "禅道返回了非预期响应：请确认 base_url 指向禅道根路径且版本为 18.x+"
                "（REST API v1）")
        account = _str(profile.get("account"))
        realname = _str(profile.get("realname"))
        name = realname or account or "当前用户"
        if account and realname and account != realname:
            name = f"{realname}（{account}）"
        host = urlparse(self._base(cfg)).hostname or self._base(cfg)
        return {"message": f"已连接禅道：{name}（{host}）", "account": account,
                "site": host}

    def list_scopes(self, cfg: dict[str, Any], credential: str) -> list[Scope]:
        _scope, obj = self._scope(cfg)
        out: list[Scope] = []
        if obj == "task":
            projects = self._list_pages(cfg, credential, "/projects", "projects",
                                        params_extra={"status": "all"})
            for project in projects:
                pid = _str(project.get("id"))
                if not pid:
                    continue
                pname = _str(project.get("name")) or f"#{pid}"
                try:
                    executions = self._list_pages(
                        cfg, credential, f"/projects/{quote(pid, safe='')}/executions",
                        "executions", params_extra={"status": "all"})
                except SourceError as e:
                    if e.status in (400, 403, 404):
                        continue
                    raise
                for ex in executions:
                    eid = _str(ex.get("id"))
                    if not eid:
                        continue
                    out.append(Scope(id=eid, name=_str(ex.get("name")) or f"#{eid}",
                                     parent=pname))
            return out
        products = self._list_pages(cfg, credential, "/products", "products",
                                    params_extra={"status": "all"})
        for product in products:
            pid = _str(product.get("id"))
            if not pid:
                continue
            out.append(Scope(id=pid, name=_str(product.get("name")) or f"#{pid}"))
        return out

    def _statuses(self, cfg: dict[str, Any], obj: str) -> set[str] | None:
        raw = (cfg.get("filters") or {}).get("statuses")
        values: list[str] = []
        if isinstance(raw, list):
            values = [_str(x).lower() for x in raw if _str(x)]
        elif isinstance(raw, str) and raw.strip():
            values = [x.strip().lower() for x in raw.replace("，", ",").split(",")
                      if x.strip()]
        if values:
            return set(values)
        if obj == "task":
            return {"wait", "doing"}
        return None  # 需求 / Bug 默认排除 closed

    @staticmethod
    def _match_status(item: dict[str, Any], statuses: set[str] | None) -> bool:
        status = _str(item.get("status")).lower()
        if statuses is None:
            return status != "closed"
        return status in statuses

    def _assigned_filter(self, cfg: dict[str, Any], credential: str) -> str:
        raw = _str((cfg.get("filters") or {}).get("assigned_to"))
        if not raw:
            return ""
        if raw.lower() == "@me":
            try:
                data = self._request(cfg, credential, "GET", "/user")
                profile = data.get("profile") if isinstance(data, dict) else None
                if isinstance(profile, dict):
                    return _str(profile.get("account")).lower()
            except SourceError:
                return "@me"
        return raw.lower()

    @staticmethod
    def _assigned_parts(item: dict[str, Any]) -> tuple[str, str]:
        raw = item.get("assignedTo")
        if isinstance(raw, dict):
            account = _str(raw.get("account"))
            realname = _str(raw.get("realname"))
            return realname or account, f"{account}\n{realname}".lower()
        text = _str(raw)
        return text, text.lower()

    def _match_assigned(self, item: dict[str, Any], wanted: str) -> bool:
        if not wanted:
            return True
        _display, haystack = self._assigned_parts(item)
        return wanted in {x.strip() for x in haystack.split("\n") if x.strip()}

    def _fetch_rows(self, cfg: dict[str, Any], credential: str, path: str,
                    item_key: str, obj: str, assigned: str, *,
                    extra_params: dict[str, Any] | None = None,
                    row_match: Any = None) -> list[dict[str, Any]]:
        statuses = self._statuses(cfg, obj)
        matched: list[dict[str, Any]] = []
        for page in range(1, _MAX_PAGES + 1):
            params = {"status": "all", "limit": _PAGE_LIMIT, "page": page}
            params.update(extra_params or {})
            data = self._request(cfg, credential, "GET", path, params=params)
            if not isinstance(data, dict):
                raise SourceError(f"禅道返回了非预期响应：{path}")
            items = data.get(item_key)
            if not isinstance(items, list):
                items = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                if row_match is not None and not row_match(item):
                    continue
                if not self._match_status(item, statuses):
                    continue
                if not self._match_assigned(item, assigned):
                    continue
                matched.append(item)
                if len(matched) >= MAX_TASKS_PER_SYNC:
                    return matched
            if len(items) < _PAGE_LIMIT:
                break
            total = _int_or_none(data.get("total"))
            if total is not None and page * _PAGE_LIMIT >= total:
                break
        return matched

    def _task_rows(self, cfg: dict[str, Any], credential: str, exec_id: str,
                   assigned: str) -> list[dict[str, Any]]:
        """按执行拉任务。

        ZenTao 23.0 对「单执行项目」的 ``/executions/{id}/tasks`` 会返回其它执行的
        任务（或重定向），这里校验返回项的 ``execution`` 字段；不匹配时回落到
        ``/tasks?search=1`` 全量搜索并按 ``execution`` 过滤。
        """
        def _same_exec(row: dict[str, Any]) -> bool:
            got = _str(row.get("execution"))
            return not got or got == exec_id

        rows = self._fetch_rows(
            cfg, credential, f"/executions/{quote(exec_id, safe='')}/tasks",
            "tasks", "task", assigned)
        if rows:
            if all(not _same_exec(r) for r in rows):
                rows = []
            elif any(not _same_exec(r) for r in rows):
                rows = [r for r in rows if _same_exec(r)]
            else:
                return rows
        else:
            # 空结果：确认执行详情是否可读；单执行项目通常读不到详情，需回落搜索
            try:
                detail = self._request(
                    cfg, credential, "GET", f"/executions/{quote(exec_id, safe='')}")
            except SourceError:
                detail = {}
            if isinstance(detail, dict) and _str(detail.get("id")) == exec_id:
                return []
        statuses = self._statuses(cfg, "task")
        extra: dict[str, Any] = {"search": 1}
        if statuses and statuses <= _TASK_STATUSES:
            extra["status"] = ",".join(sorted(statuses))

        def _match(row: dict[str, Any]) -> bool:
            return _str(row.get("execution")) == exec_id

        return self._fetch_rows(cfg, credential, "/tasks", "tasks", "task",
                                assigned, extra_params=extra, row_match=_match)

    def _priority(self, cfg: dict[str, Any], raw: Any) -> str:
        mapping = (cfg.get("mapping") or {}).get("priority")
        key = _str(raw)
        if isinstance(mapping, dict) and key in mapping:
            return str(mapping[key])
        try:
            pri = int(float(raw))
            if 1 <= pri <= 4:
                return f"P{pri}"
        except (TypeError, ValueError, OverflowError):
            pass
        return "P2"

    @staticmethod
    def _updated(item: dict[str, Any]) -> str:
        return _str(item.get("lastEditedDate")) or _str(item.get("openedDate"))

    @staticmethod
    def _title(item: dict[str, Any], obj: str) -> str:
        text = _html.unescape(_str(item.get("title") if obj != "task" else item.get("name")))
        return text

    def _task_item(self, cfg: dict[str, Any], item: dict[str, Any], base: str,
                   exec_id: str) -> ExternalTask:
        wid = _str(item.get("id"))
        title = self._title(item, "task") or f"#{wid}"
        body = html_to_markdown(item.get("desc"))[:MAX_BODY_CHARS]
        assigned, _ = self._assigned_parts(item)
        return ExternalTask(
            provider=self.key, source_id=_str(cfg.get("id")), external_id=wid,
            title=title, body=body, labels=[],
            priority=self._priority(cfg, item.get("pri")),
            url=f"{base}/index.php?m=task&f=view&taskID={wid}",
            status=_str(item.get("status")), assigned_to=assigned,
            updated_at=self._updated(item))

    def _story_item(self, cfg: dict[str, Any], credential: str, item: dict[str, Any],
                    base: str) -> ExternalTask:
        wid = _str(item.get("id"))
        detail: dict[str, Any] = {}
        if wid:
            try:
                resp = self._request(cfg, credential, "GET",
                                     f"/stories/{quote(wid, safe='')}")
            except SourceError as e:
                raise SourceError(f"读取禅道需求 #{wid} 详情失败：{e}", status=e.status) from e
            if isinstance(resp, dict):
                detail = resp
        merged = {**item, **{k: v for k, v in detail.items() if v not in (None, "")}}
        title = self._title(merged, "story") or f"#{wid}"
        spec = html_to_markdown(merged.get("spec"))
        verify = html_to_markdown(merged.get("verify"))
        if verify:
            body = f"{spec}\n\n## 验收标准\n\n{verify}" if spec else f"## 验收标准\n\n{verify}"
        else:
            body = spec
        assigned, _ = self._assigned_parts(merged)
        return ExternalTask(
            provider=self.key, source_id=_str(cfg.get("id")), external_id=wid,
            title=title, body=body[:MAX_BODY_CHARS], labels=[],
            priority=self._priority(cfg, merged.get("pri")),
            url=f"{base}/index.php?m=story&f=view&storyID={wid}",
            status=_str(merged.get("status")), assigned_to=assigned,
            updated_at=self._updated(merged))

    def _bug_item(self, cfg: dict[str, Any], item: dict[str, Any],
                  base: str) -> ExternalTask:
        wid = _str(item.get("id"))
        title = self._title(item, "bug") or f"#{wid}"
        body = html_to_markdown(item.get("steps"))[:MAX_BODY_CHARS]
        assigned, _ = self._assigned_parts(item)
        return ExternalTask(
            provider=self.key, source_id=_str(cfg.get("id")), external_id=wid,
            title=title, body=body, labels=[],
            priority=self._priority(cfg, item.get("pri")),
            url=f"{base}/index.php?m=bug&f=view&bugID={wid}",
            status=_str(item.get("status")), assigned_to=assigned,
            updated_at=self._updated(item))

    def fetch(self, cfg: dict[str, Any], credential: str,
              scope: dict[str, Any]) -> list[ExternalTask]:
        scope = scope if isinstance(scope, dict) else {}
        cfg_with_scope = dict(cfg)
        cfg_with_scope["scope"] = scope
        _scope_cfg, obj = self._scope(cfg_with_scope)
        base = self._base(cfg)
        assigned = self._assigned_filter(cfg_with_scope, credential)

        if obj == "task":
            exec_id = self._scope_value(scope, "execution_id", "execution")
            if not exec_id:
                project_id = self._scope_value(scope, "project_id", "project")
                if project_id:
                    executions = self._list_pages(
                        cfg_with_scope, credential,
                        f"/projects/{quote(project_id, safe='')}/executions",
                        "executions", params_extra={"status": "all"})
                    if len(executions) == 1:
                        exec_id = _str(executions[0].get("id"))
                    elif not executions:
                        raise SourceError(f"禅道项目 #{project_id} 下没有执行（execution）")
                    else:
                        raise SourceError(
                            "scope 缺少 execution_id：该项目有多个执行，请选择具体执行")
            if not exec_id:
                raise SourceError(
                    "禅道任务拉取需要 scope.execution_id（请先点「列出」选择执行）")
            rows = self._task_rows(cfg_with_scope, credential, exec_id, assigned)
            return [self._task_item(cfg_with_scope, row, base, exec_id) for row in rows]

        product_id = self._resolve_product(cfg_with_scope, credential, scope, obj)
        if obj == "story":
            rows = self._fetch_rows(
                cfg_with_scope, credential,
                f"/products/{quote(product_id, safe='')}/stories", "stories",
                obj, assigned)
            return [self._story_item(cfg_with_scope, credential, row, base)
                    for row in rows]
        rows = self._fetch_rows(
            cfg_with_scope, credential,
            f"/products/{quote(product_id, safe='')}/bugs", "bugs", obj, assigned)
        return [self._bug_item(cfg_with_scope, row, base) for row in rows]


PROVIDER = ZenTaoProvider()

__all__ = ["ZenTaoProvider", "PROVIDER", "clear_token_cache"]
