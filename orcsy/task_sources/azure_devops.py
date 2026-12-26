"""Azure DevOps 任务源适配器（首个落地适配器，design-task-sources.md §5.2）。

- 认证：个人访问令牌（PAT），HTTP Basic ``":" + PAT``；只需 Work Items: Read。
- 面板：``GET /_apis/projects``（带 continuationToken 分页）→ 项目列表。
- 拉取：WIQL ``POST /{project}/_apis/wit/wiql`` 取 ID（状态/类型白名单，最多 200 条），
  再 ``POST /_apis/wit/workitemsbatch`` 批量取字段。
- 兼容：``dev.azure.com/{org}``、``{org}.visualstudio.com``、on-prem
  ``https://server/tfs/Collection``；``api-version`` 可在 ``options.api_version`` 配，
  缺省 7.1，返回 400/404 时自动回退 6.0。
- 安全：WIQL 值一律经白名单式转义（单引号加倍、剥控制字符）；错误信息只出现脱敏 URL；
  PAT 只在请求头里出现，不进日志/错误。
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urlparse

from .base import (
    MAX_BODY_CHARS,
    MAX_LABELS,
    MAX_TASKS_PER_SYNC,
    ExternalTask,
    Scope,
    SourceError,
    http_json,
)
from .html_md import html_to_markdown

DEFAULT_API_VERSION = "7.1"
FALLBACK_API_VERSION = "6.0"
_API_VERSION_RE = re.compile(r"^[0-9]+(\.[0-9]+){1,3}(-preview(\.[0-9]+)?)?$")
# 未显式配置状态白名单时视为「已关闭」的状态（各流程模板通用名）
_CLOSED_STATES = {"closed", "done", "removed"}
_BATCH_SIZE = 200
_FIELDS = [
    "System.Id", "System.Title", "System.Description", "System.State",
    "System.Tags", "System.AssignedTo", "System.WorkItemType",
    "Microsoft.VSTS.Common.Priority", "Microsoft.VSTS.Common.AcceptanceCriteria",
    "System.ChangedDate",
]


def _wiql_str(value: Any) -> str:
    """WIQL 字面量：拒绝空值与控制字符，单引号加倍转义，整体单引号包裹。"""
    s = str(value if value is not None else "").strip()
    if not s:
        raise SourceError("过滤条件值不能为空")
    s = re.sub(r"[\x00-\x1f]", " ", s)
    return "'" + s.replace("'", "''") + "'"


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    s = str(value).strip()
    return [s] if s else []


class AzureDevOpsProvider:
    type = "azure_devops"
    key = "ado"
    label = "Azure DevOps"

    # ---- 基础 ----

    def _api_version(self, cfg: dict[str, Any]) -> str:
        opts = cfg.get("options") or {}
        v = str(opts.get("api_version") or "").strip()
        if v and _API_VERSION_RE.match(v):
            return v
        return DEFAULT_API_VERSION

    def _auth(self, credential: str) -> tuple[str, str]:
        pat = str(credential or "").strip()
        if not pat:
            raise SourceError("Azure DevOps 需要个人访问令牌（PAT）：请在凭据栏填写，"
                              "生成时勾选 Work Items: Read 与 Project and Team: Read")
        return ("", pat)

    def _base(self, cfg: dict[str, Any]) -> str:
        base = str(cfg.get("base_url") or "").strip().rstrip("/")
        host = (urlparse(base).hostname or "").lower()
        if host == "dev.azure.com":
            path = urlparse(base).path.strip("/")
            if not path:
                raise SourceError("base_url 应为 https://dev.azure.com/{组织}")
        elif host.endswith(".visualstudio.com"):
            org = host.split(".")[0]
            if not org:
                raise SourceError("base_url 应为 https://{组织}.visualstudio.com")
        return base

    def _org_label(self, cfg: dict[str, Any]) -> str:
        base = self._base(cfg)
        p = urlparse(base)
        host = (p.hostname or "").lower()
        if host == "dev.azure.com":
            return p.path.strip("/").split("/")[0] or "dev.azure.com"
        if host.endswith(".visualstudio.com"):
            return host.split(".")[0]
        return host or base

    def _request(self, cfg: dict[str, Any], credential: str, method: str, path: str, *,
                 params: dict[str, Any] | None = None, body: Any = None,
                 with_headers: bool = False) -> Any:
        """带 api-version 回退的请求：默认版本 400/404 时自动换 6.0 重试一次。"""
        base = self._base(cfg)
        url = base + path
        version = self._api_version(cfg)
        auth = self._auth(credential)
        query = dict(params or {})

        def _call(v: str) -> Any:
            q = dict(query)
            q["api-version"] = v
            return http_json(method, url, params=q, json_body=body, auth=auth,
                             with_headers=with_headers)

        try:
            return _call(version)
        except SourceError as e:
            # 旧版 Server 不支持新 api-version（400/404）：回退 6.0 再试
            if e.status in (400, 404) and version != FALLBACK_API_VERSION:
                try:
                    return _call(FALLBACK_API_VERSION)
                except SourceError as e2:
                    if e2.status in (400, 404):
                        raise self._friendly_error(cfg, e2) from e2
                    raise self._friendly_error(cfg, e2) from e2
            raise self._friendly_error(cfg, e) from e

    def _friendly_error(self, cfg: dict[str, Any], e: SourceError) -> SourceError:
        if e.status == 401:
            return SourceError("Azure DevOps 认证失败（401）：PAT 缺失、过期或无效；"
                               "请重新在 Azure DevOps 生成 Personal Access Token"
                               "（勾选 Work Items: Read 与 Project and Team: Read）",
                               status=401)
        if e.status == 403:
            return SourceError("Azure DevOps 拒绝访问（403）：PAT 权限不足；"
                               "请确认已勾选 Work Items: Read 与 Project and Team: Read"
                               "（访问私有项目还需对应项目权限）", status=403)
        if e.status == 404:
            return SourceError("Azure DevOps 地址不存在（404）：请检查 base_url——"
                               "云端如 https://dev.azure.com/组织 或 https://组织.visualstudio.com，"
                               "on-prem 如 https://服务器/tfs/集合", status=404)
        return e

    # ---- Provider 协议 ----

    def test(self, cfg: dict[str, Any], credential: str) -> dict[str, Any]:
        """鉴权 + 连通性：列 1 个项目探测。"""
        data = self._request(cfg, credential, "GET", "/_apis/projects", params={"$top": 1})
        count = data.get("count") if isinstance(data, dict) else None
        label = self._org_label(cfg)
        suffix = f"可见 {count} 个项目" if isinstance(count, (int, float)) else "连接成功"
        return {"message": f"已连接 Azure DevOps：{label}（{suffix}）", "org": label}

    def list_scopes(self, cfg: dict[str, Any], credential: str) -> list[Scope]:
        """项目列表（带 continuationToken 分页）。"""
        scopes: list[Scope] = []
        params: dict[str, Any] = {"$top": 100}
        seen_tokens: set[str] = set()
        for _ in range(50):
            data, headers = self._request(cfg, credential, "GET", "/_apis/projects",
                                          params=params, with_headers=True)
            for item in (data.get("value") if isinstance(data, dict) else None) or []:
                if not isinstance(item, dict):
                    continue
                pid = str(item.get("id") or "").strip() or str(item.get("name") or "").strip()
                name = str(item.get("name") or "").strip() or pid
                if pid:
                    scopes.append(Scope(id=pid, name=name))
            token = str(headers.get("x-ms-continuationtoken") or "").strip()
            if not token or token in seen_tokens:
                break
            seen_tokens.add(token)
            params = {"$top": 100, "continuationToken": token}
        return scopes

    def fetch(self, cfg: dict[str, Any], credential: str,
              scope: dict[str, Any]) -> list[ExternalTask]:
        """WIQL 取 ID → workitemsbatch 取字段 → 映射为 ExternalTask。"""
        project = str((scope or {}).get("project") or "").strip()
        if not project:
            raise SourceError("未选择项目：请在来源的 scope.project 里填写 Azure DevOps 项目名或 ID"
                              "（可先「测试连接」并列出项目）")
        filters = cfg.get("filters") or {}
        statuses = _as_list(filters.get("statuses"))
        types = _as_list(filters.get("types") or filters.get("work_item_types"))
        wiql = self._build_wiql(filters, statuses, types)
        path = f"/{quote(project, safe='')}/_apis/wit/wiql"
        data = self._request(cfg, credential, "POST", path, body={"query": wiql})
        work_items = data.get("workItems") if isinstance(data, dict) else None
        ids: list[int] = []
        for it in work_items or []:
            if not isinstance(it, dict):
                continue
            try:
                ids.append(int(it.get("id")))
            except (TypeError, ValueError):
                continue
        ids = ids[:MAX_TASKS_PER_SYNC]
        if not ids:
            return []
        fields_by_id: dict[int, dict[str, Any]] = {}
        for start in range(0, len(ids), _BATCH_SIZE):
            chunk = ids[start:start + _BATCH_SIZE]
            resp = self._request(cfg, credential, "POST", "/_apis/wit/workitemsbatch",
                                 body={"ids": chunk, "fields": _FIELDS, "errorPolicy": "omit"})
            for wi in (resp.get("value") if isinstance(resp, dict) else None) or []:
                if not isinstance(wi, dict):
                    continue
                try:
                    wid = int(wi.get("id"))
                except (TypeError, ValueError):
                    continue
                f = wi.get("fields")
                if isinstance(f, dict):
                    fields_by_id[wid] = f
        base = self._base(cfg)
        tasks: list[ExternalTask] = []
        for wid in ids:  # 保持 WIQL 的排序（ChangedDate 倒序）
            fields = fields_by_id.get(wid)
            if not fields:
                continue
            state = str(fields.get("System.State") or "").strip()
            if statuses:
                if state.lower() not in {s.lower() for s in statuses}:
                    continue
            elif state.lower() in _CLOSED_STATES:
                continue  # 默认过滤关闭项
            if types:
                wtype = str(fields.get("System.WorkItemType") or "").strip()
                if wtype.lower() not in {t.lower() for t in types}:
                    continue
            tasks.append(self._to_task(wid, fields, cfg, base, project))
        return tasks

    def _build_wiql(self, filters: dict[str, Any], statuses: list[str],
                    types: list[str]) -> str:
        clauses = ["[System.TeamProject] = @project"]
        if statuses:
            clauses.append("[System.State] IN (" + ", ".join(_wiql_str(s) for s in statuses) + ")")
        else:
            clauses.append("[System.State] NOT IN ('Closed', 'Done', 'Removed')")
        if types:
            clauses.append("[System.WorkItemType] IN ("
                           + ", ".join(_wiql_str(t) for t in types) + ")")
        area = str(filters.get("area_path") or "").strip()
        if area:
            clauses.append(f"[System.AreaPath] UNDER {_wiql_str(area)}")
        iteration = str(filters.get("iteration_path") or "").strip()
        if iteration:
            clauses.append(f"[System.IterationPath] UNDER {_wiql_str(iteration)}")
        assigned = str(filters.get("assigned_to") or "").strip()
        if assigned:
            if assigned.lower() == "@me":
                clauses.append("[System.AssignedTo] = @Me")
            else:
                clauses.append(f"[System.AssignedTo] = {_wiql_str(assigned)}")
        return ("SELECT [System.Id] FROM WorkItems WHERE " + " AND ".join(clauses)
                + " ORDER BY [System.ChangedDate] DESC")

    def _priority(self, cfg: dict[str, Any], labels: list[str], raw: Any) -> str:
        """标签里的 P0~P4 优先；其次 mapping.priority；否则 ADO Priority 1~4 → P1~P4。"""
        for lab in labels:
            m = re.fullmatch(r"[Pp]([0-4])", str(lab).strip())
            if m:
                return f"P{m.group(1)}"
        mapping = (cfg.get("mapping") or {}).get("priority")
        key = str(raw).strip() if raw is not None else ""
        if isinstance(mapping, dict) and key in mapping:
            return str(mapping[key])
        try:
            p = int(float(raw))
            if 1 <= p <= 4:
                return f"P{p}"
        except (TypeError, ValueError, OverflowError):
            pass
        return "P2"

    def _to_task(self, wid: int, fields: dict[str, Any], cfg: dict[str, Any],
                 base: str, project: str) -> ExternalTask:
        title = str(fields.get("System.Title") or "").strip()
        desc = html_to_markdown(fields.get("System.Description"))
        ac = html_to_markdown(fields.get("Microsoft.VSTS.Common.AcceptanceCriteria"))
        if ac:
            body = f"{desc}\n\n## 验收标准\n\n{ac}" if desc else f"## 验收标准\n\n{ac}"
        else:
            body = desc
        body = body[:MAX_BODY_CHARS]
        tags_raw = fields.get("System.Tags") or ""
        labels = [t.strip() for t in str(tags_raw).split(";") if t.strip()]
        labels = list(dict.fromkeys(labels))[:MAX_LABELS]
        assigned = fields.get("System.AssignedTo")
        if isinstance(assigned, dict):
            assigned = assigned.get("displayName") or assigned.get("uniqueName") or ""
        url = f"{base}/{quote(project, safe='')}/_workitems/edit/{wid}"
        return ExternalTask(
            provider=self.key, source_id=str(cfg.get("id") or ""),
            external_id=str(wid), title=title or f"#{wid}", body=body,
            labels=labels, priority=self._priority(cfg, labels,
                                                  fields.get("Microsoft.VSTS.Common.Priority")),
            url=url, status=str(fields.get("System.State") or "").strip(),
            assigned_to=str(assigned or "").strip(),
            updated_at=str(fields.get("System.ChangedDate") or "").strip())


PROVIDER = AzureDevOpsProvider()

__all__ = ["AzureDevOpsProvider", "PROVIDER"]
