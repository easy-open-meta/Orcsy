"""Azure DevOps 任务源适配器离线契约测试（M4）。

用替换 ``orcsy.task_sources.base.httpx.request`` 的方式模拟 ADO REST 响应，
不触网、不起服务；覆盖认证失败、分页、版本回退、WIQL 转义、字段映射、
关闭项过滤、HTML→Markdown、去重与勾选导入。

运行：uv run python tests/test_azure_devops.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest import mock

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

import orcsy.task_sources as TS  # noqa: E402
import orcsy.task_sources.azure_devops as ADO  # noqa: E402
import orcsy.task_sources.base as SB  # noqa: E402
from orcsy.task_sources.html_md import html_to_markdown  # noqa: E402

SOURCE_ID = "ado-main"
BASE = "https://dev.azure.com/org"
PAT = "pat-secret-123"


class FakeAdo:
    """模拟 ADO REST：projects / wiql / workitemsbatch。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.projects_page1: list[dict] = [
            {"id": "p-1", "name": "Project One"},
            {"id": "p-2", "name": "Project Two"},
        ]
        self.projects_page2: list[dict] | None = None
        self.wiql_ids: list[int] = []
        self.work_items: dict[int, dict] = {}
        self.fail_status: int | None = None
        self.only_version: str | None = None
        self.batch_fail_status: int | None = None

    def request(self, method: str, url: str, *, headers=None, params=None, json=None,
                content=None, auth=None, timeout=None, trust_env=None):
        q = dict(params or {})
        self.calls.append({"method": method, "url": url, "params": q,
                           "body": json, "auth": auth, "headers": dict(headers or {})})
        if self.fail_status:
            return httpx.Response(self.fail_status, json={"message": "fail"})
        version = str(q.get("api-version") or "")
        if self.only_version and version != self.only_version:
            return httpx.Response(
                400, json={"message": f"The requested API version '{version}' is not supported."})
        if url.endswith("/_apis/projects"):
            token = q.get("continuationToken")
            if token:
                items = self.projects_page2 or []
                return httpx.Response(200, json={"count": len(items), "value": items})
            hdr = {"x-ms-continuationtoken": "tok-page2"} if self.projects_page2 is not None else {}
            return httpx.Response(200, json={"count": len(self.projects_page1),
                                             "value": self.projects_page1}, headers=hdr)
        if "/_apis/wit/wiql" in url:
            return httpx.Response(200, json={"workItems": [{"id": i} for i in self.wiql_ids]})
        if url.endswith("/_apis/wit/workitemsbatch"):
            if self.batch_fail_status:
                return httpx.Response(self.batch_fail_status, json={"message": "batch fail"})
            ids = list((json or {}).get("ids") or [])
            vals = [{"id": i, "fields": self.work_items[i]} for i in ids if i in self.work_items]
            return httpx.Response(200, json={"count": len(vals), "value": vals})
        return httpx.Response(404, json={"message": "not found"})

    def last(self, fragment: str) -> dict:
        for call in reversed(self.calls):
            if fragment in call["url"]:
                return call
        raise AssertionError(f"未找到调用：{fragment}")


def _source(**extra) -> dict:
    base = {"id": SOURCE_ID, "type": "azure_devops", "base_url": BASE,
            "scope": {"project": "p-1"}}
    base.update(extra)
    return base


def _field_items() -> dict[int, dict]:
    return {
        101: {
            "System.Id": 101, "System.Title": "修复登录超时",
            "System.Description": "<p>登录页超时，<b>已定位</b>见 <a href=\"https://ex.com/d\">文档</a></p>",
            "System.State": "Active", "System.WorkItemType": "Bug",
            "System.Tags": "P1; 登录; 登录 ; ", "System.AssignedTo": {"displayName": "张三"},
            "Microsoft.VSTS.Common.Priority": "2",
            "Microsoft.VSTS.Common.AcceptanceCriteria": "<ul><li>超时后可重试</li></ul>",
            "System.ChangedDate": "2026-12-15T10:00:00Z",
        },
        102: {
            "System.Id": 102, "System.Title": "实现导出",
            "System.Description": "<div><script>alert(1)</script><p>导出 CSV</p></div>",
            "System.State": "New", "System.WorkItemType": "Task",
            "System.Tags": "", "System.AssignedTo": None,
            "Microsoft.VSTS.Common.Priority": "4",
            "Microsoft.VSTS.Common.AcceptanceCriteria": "",
            "System.ChangedDate": "2026-12-14T09:00:00Z",
        },
        103: {  # 关闭项：应被过滤
            "System.Id": 103, "System.Title": "已完成的事",
            "System.Description": "<p>done</p>", "System.State": "Closed",
            "System.WorkItemType": "Task", "System.Tags": "",
            "Microsoft.VSTS.Common.Priority": "1",
            "System.ChangedDate": "2026-12-13T09:00:00Z",
        },
    }


class _Patch:
    """把 base.http_json 用的 httpx.request 替换成 FakeAdo。"""

    def __init__(self, fake: FakeAdo) -> None:
        self.fake = fake

    def __enter__(self):
        self._orig = SB.httpx.request
        SB.httpx.request = self.fake.request
        return self.fake

    def __exit__(self, *exc):
        SB.httpx.request = self._orig
        return False


def _raises(fn, *args, needle: str = "", **kw) -> str:
    try:
        fn(*args, **kw)
    except TS.SourceError as e:
        assert needle in str(e), f"错误信息应含 {needle!r}：{e}"
        return str(e)
    raise AssertionError(f"应抛 SourceError（含 {needle!r}）")


# ---------- 1. base_url 形态与凭据 ----------

def check_base_urls_and_credential() -> None:
    for base, label in (("https://dev.azure.com/org", "org"),
                        ("https://org.visualstudio.com", "org"),
                        ("https://server.example/tfs/Collection", "server.example")):
        cfg = TS.normalize_task_source(_source(base_url=base))
        assert ADO.PROVIDER._org_label(cfg) == label, (base, ADO.PROVIDER._org_label(cfg))
    bad_base = TS.normalize_task_source(_source(base_url="https://dev.azure.com/"))
    _raises(ADO.PROVIDER.test, bad_base, PAT, needle="组织")
    cfg = TS.normalize_task_source(_source())
    _raises(ADO.PROVIDER.test, cfg, "", needle="个人访问令牌")
    # 未选项目时 fetch 给出可操作提示
    _raises(ADO.PROVIDER.fetch, cfg, PAT, {}, needle="未选择项目")
    print("① base_url 三种形态、空凭据拒绝、未选项目提示 ✅")


# ---------- 2. 测试连接与错误提示 ----------

def check_test_connection() -> None:
    fake = FakeAdo()
    fake.projects_page1 = fake.projects_page1[:1]
    cfg = TS.normalize_task_source(_source())
    with _Patch(fake):
        info = ADO.PROVIDER.test(cfg, PAT)
        assert "已连接 Azure DevOps" in info["message"] and "org" in info["message"], info
        call = fake.last("/_apis/projects")
        assert call["params"]["api-version"] == "7.1" and call["params"]["$top"] == 1
        assert call["auth"] == ("", PAT)
    # 401/403/404 给可操作提示
    for status, needle in ((401, "Personal Access Token"), (403, "Work Items: Read"),
                           (404, "base_url")):
        fake2 = FakeAdo()
        fake2.fail_status = status
        with _Patch(fake2):
            _raises(ADO.PROVIDER.test, cfg, PAT, needle=needle)
    print("② 测试连接：成功回显、401/403/404 可操作提示、Basic PAT 认证 ✅")


# ---------- 3. 项目列表分页 ----------

def check_list_scopes_pagination() -> None:
    fake = FakeAdo()
    fake.projects_page2 = [{"id": "p-3", "name": "Project Three"}]
    cfg = TS.normalize_task_source(_source())
    with _Patch(fake):
        scopes = ADO.PROVIDER.list_scopes(cfg, PAT)
    assert [(s.id, s.name) for s in scopes] == [
        ("p-1", "Project One"), ("p-2", "Project Two"), ("p-3", "Project Three")], scopes
    proj_calls = [c for c in fake.calls if c["url"].endswith("/_apis/projects")]
    assert len(proj_calls) == 2
    assert "continuationToken" in proj_calls[1]["params"]
    assert proj_calls[1]["params"]["continuationToken"] == "tok-page2"
    print("③ 项目列表：continuationToken 分页拼接正确 ✅")


# ---------- 4. 拉取与字段映射 ----------

def check_fetch_mapping() -> None:
    fake = FakeAdo()
    fake.wiql_ids = [101, 103, 102]
    fake.work_items = _field_items()
    cfg = TS.normalize_task_source(_source(filters={}, options={"api_version": "7.1"}))
    with _Patch(fake):
        tasks = ADO.PROVIDER.fetch(cfg, PAT, cfg["scope"])
    # 关闭项 103 被过滤，保持 WIQL 顺序
    assert [t.external_id for t in tasks] == ["101", "102"], [t.external_id for t in tasks]

    # WIQL 请求：项目路径 URL 编码 + 默认排除关闭状态
    wiql = fake.last("/_apis/wit/wiql")
    assert wiql["method"] == "POST" and "/p-1/_apis/wit/wiql" in wiql["url"]
    assert wiql["params"]["api-version"] == "7.1"
    query = wiql["body"]["query"]
    assert "[System.TeamProject] = @project" in query
    assert "[System.State] NOT IN ('Closed', 'Done', 'Removed')" in query

    # workitemsbatch 请求主体
    batch = fake.last("/_apis/wit/workitemsbatch")
    assert batch["body"]["ids"] == [101, 103, 102]
    assert "errorPolicy" in batch["body"] and batch["body"]["errorPolicy"] == "omit"
    assert "System.Description" in batch["body"]["fields"]

    by_id = {t.external_id: t for t in tasks}
    t101, t102 = by_id["101"], by_id["102"]
    # 映射：标题 / 正文（HTML→MD + 验收标准节）/ 标签 / 优先级（标签 P1 优先）
    assert t101.title == "修复登录超时"
    assert t101.labels == ["P1", "登录"], t101.labels
    assert t101.priority == "P1", "标签里的 P1 优先于 ADO Priority=2"
    assert "登录页超时，**已定位**见 [文档](https://ex.com/d)" in t101.body
    assert "## 验收标准" in t101.body and "- 超时后可重试" in t101.body
    assert t101.status == "Active" and t101.assigned_to == "张三"
    assert t101.updated_at == "2026-12-15T10:00:00Z"
    assert t101.url == "https://dev.azure.com/org/p-1/_workitems/edit/101"
    assert t101.provider == "ado" and t101.source_id == SOURCE_ID
    # 无标签优先级 → 按 ADO Priority 4 映射 P4；HTML 剥 script
    assert t102.priority == "P4", t102.priority
    assert t102.labels == [] and t102.assigned_to == ""
    assert "alert(1)" not in t102.body and "导出 CSV" in t102.body

    # 空列表
    fake2 = FakeAdo()
    fake2.wiql_ids = []
    with _Patch(fake2):
        assert ADO.PROVIDER.fetch(cfg, PAT, cfg["scope"]) == []
        assert not [c for c in fake2.calls if "workitemsbatch" in c["url"]], "空列表不调批量取详情"

    # 200 条上限 + 分批
    fake3 = FakeAdo()
    fake3.wiql_ids = list(range(1, 251))
    fake3.work_items = {i: {"System.Id": i, "System.Title": f"W{i}", "System.State": "New"}
                        for i in range(1, 251)}
    with _Patch(fake3):
        got = ADO.PROVIDER.fetch(cfg, PAT, cfg["scope"])
    assert len(got) == 200, len(got)
    batches = [c for c in fake3.calls if "workitemsbatch" in c["url"]]
    assert len(batches) >= 1 and all(len(c["body"]["ids"]) <= 200 for c in batches)
    print("④ 拉取映射：WIQL/workitemsbatch、HTML→MD、优先级标签优先、关闭项过滤、200 上限 ✅")


# ---------- 5. 过滤条件与 WIQL 转义 ----------

def check_filters_and_escaping() -> None:
    fake = FakeAdo()
    fake.wiql_ids = [1]
    fake.work_items = {1: {"System.Id": 1, "System.Title": "T", "System.State": "Active",
                           "System.WorkItemType": "Bug"}}
    cfg = TS.normalize_task_source(_source(filters={
        "statuses": ["Active", "O'Brien"], "types": ["Bug", "User Story"],
        "area_path": "Proj\\Area 1", "iteration_path": "Proj\\Sprint 1",
        "assigned_to": "a'b@ex.com"}))
    with _Patch(fake):
        tasks = ADO.PROVIDER.fetch(cfg, PAT, cfg["scope"])
    assert len(tasks) == 1
    query = fake.last("/_apis/wit/wiql")["body"]["query"]
    assert "[System.State] IN ('Active', 'O''Brien')" in query, query
    assert "[System.WorkItemType] IN ('Bug', 'User Story')" in query
    assert "[System.AreaPath] UNDER 'Proj\\Area 1'" in query
    assert "[System.IterationPath] UNDER 'Proj\\Sprint 1'" in query
    assert "[System.AssignedTo] = 'a''b@ex.com'" in query
    assert "NOT IN" not in query, "显式白名单时不再叠加默认 NOT IN"
    # assigned_to=@Me 走宏，不加引号
    cfg2 = TS.normalize_task_source(_source(filters={"assigned_to": "@Me"}))
    with _Patch(fake):
        ADO.PROVIDER.fetch(cfg2, PAT, cfg2["scope"])
    assert "[System.AssignedTo] = @Me" in fake.last("/_apis/wit/wiql")["body"]["query"]
    # 状态白名单下，客户端二次过滤掉不在白名单里的项
    fake2 = FakeAdo()
    fake2.wiql_ids = [1, 2]
    fake2.work_items = {
        1: {"System.Id": 1, "System.Title": "A", "System.State": "Active",
            "System.WorkItemType": "Bug"},
        2: {"System.Id": 2, "System.Title": "B", "System.State": "New",
            "System.WorkItemType": "Bug"},
    }
    with _Patch(fake2):
        got = ADO.PROVIDER.fetch(cfg, PAT, cfg["scope"])
    assert [t.external_id for t in got] == ["1"], [t.external_id for t in got]
    # 过滤值为空 / 控制字符被清洗（不产生裸引号注入）
    cfg3 = TS.normalize_task_source(_source(filters={"statuses": ["Active\n); DROP TABLE x;--"]}))
    with _Patch(fake):
        ADO.PROVIDER.fetch(cfg3, PAT, cfg3["scope"])
    q3 = fake.last("/_apis/wit/wiql")["body"]["query"]
    assert "\n" not in q3 and "Active ); DROP TABLE x;--" in q3
    print("⑤ 过滤条件：WIQL 种引号加倍转义、控制字符清洗、@Me 宏、白名单二次过滤 ✅")


# ---------- 6. api-version 回退 ----------

def check_version_fallback() -> None:
    fake = FakeAdo()
    fake.only_version = "6.0"
    fake.wiql_ids = [101]
    fake.work_items = _field_items()
    cfg = TS.normalize_task_source(_source())   # 缺省 7.1
    with _Patch(fake):
        info = ADO.PROVIDER.test(cfg, PAT)
        assert "已连接" in info["message"]
    vers = [c["params"]["api-version"] for c in fake.calls
            if c["url"].endswith("/_apis/projects")]
    assert vers == ["7.1", "6.0"], vers
    # fetch 同样回退
    fake.calls.clear()
    with _Patch(fake):
        tasks = ADO.PROVIDER.fetch(cfg, PAT, cfg["scope"])
    assert [t.external_id for t in tasks] == ["101"]
    wiql_vers = [c["params"]["api-version"] for c in fake.calls if "wiql" in c["url"]]
    assert wiql_vers == ["7.1", "6.0"], wiql_vers
    # 显式配 6.0：只发一次 6.0
    fake2 = FakeAdo()
    fake2.only_version = "6.0"
    cfg2 = TS.normalize_task_source(_source(options={"api_version": "6.0"}))
    with _Patch(fake2):
        ADO.PROVIDER.test(cfg2, PAT)
    assert [c["params"]["api-version"] for c in fake2.calls if c["url"].endswith("/_apis/projects")] == ["6.0"]
    # 配置里的非法 api_version 被忽略、回落缺省
    cfg3 = TS.normalize_task_source(_source(options={"api_version": "bad version'} OR 1=1"}))
    assert ADO.PROVIDER._api_version(cfg3) == "7.1"
    print("⑥ api-version：缺省 7.1、400 自动回退 6.0、显式配置生效、非法值忽略 ✅")


# ---------- 7. 同步去重全流程 ----------

def check_sync_flow_and_dedup() -> None:
    fake = FakeAdo()
    fake.wiql_ids = [101, 102]
    fake.work_items = _field_items()
    source = TS.normalize_task_source(_source())
    with tempfile.TemporaryDirectory() as td:
        tasks_dir = Path(td) / "tasks"
        with _Patch(fake):
            # preview：不落盘，标出已导出的 exists
            p = TS.sync_task_source("demo", source, tasks_dir, credential=PAT, preview=True)
            assert p["preview"] is True and p["total"] == 2
            assert [i["exists"] for i in p["items"]] == [False, False]
            assert not tasks_dir.exists(), "preview 不应写任何文件"
            # 首次同步：全部导入
            r = TS.sync_task_source("demo", source, tasks_dir, credential=PAT)
            assert (r["imported"], r["skipped"], r["failed"]) == (2, 0, 0), r
            files = sorted(p.name for p in tasks_dir.glob("*.md"))
            assert files == ["ado-ado-main-101.md", "ado-ado-main-102.md"], files
            body = (tasks_dir / "ado-ado-main-101.md").read_text(encoding="utf-8")
            meta = yaml.safe_load(body.split("---")[1])
            assert meta["title"] == "修复登录超时" and meta["priority"] == "P1"
            assert meta["source_key"] == "ado-ado-main-101"
            assert meta["source_url"] == "https://dev.azure.com/org/p-1/_workitems/edit/101"
            assert meta["external_status"] == "Active"
            assert "## 验收标准" in body
            # 二次同步：全部去重跳过
            r2 = TS.sync_task_source("demo", source, tasks_dir, credential=PAT)
            assert (r2["imported"], r2["skipped"]) == (0, 2), r2
            # 预览此时标 exists
            p2 = TS.sync_task_source("demo", source, tasks_dir, credential=PAT, preview=True)
            assert [i["exists"] for i in p2["items"]] == [True, True]
        # 测试连接 + 列项目 走同一 provider
        with _Patch(fake):
            assert "已连接" in TS.test_source(source, PAT)["message"]
            scopes = TS.list_scopes(source, PAT)
            assert [s["id"] for s in scopes] == ["p-1", "p-2"]
        types = TS.provider_types()
        assert any(t["type"] == "azure_devops" for t in types)
    print("⑦ 同步全流程：预览/导入/去重/文件映射；test_source/list_scopes 协议打通 ✅")


# ---------- 8. HTML→Markdown ----------

def check_html_md() -> None:
    md = html_to_markdown(
        "<h2>标题</h2><p>第一段<br>第二行 &amp; 实体</p>"
        "<ol><li>一</li><li>二<ul><li>子项</li></ul></li></ol>"
        "<p><code>inline</code> 与 <a href='javascript:alert(1)'>坏链接</a></p>"
        "<pre><code>x = 1\ny = 2</code></pre>"
        "<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>a|b</td></tr></table>")
    assert "## 标题" in md and "第一段  \n第二行 & 实体".replace("  ", "") in md.replace("  ", "")
    assert "1. 一" in md and "2. 二" in md and "  - 子项" in md
    assert "`inline`" in md and "坏链接" in md and "javascript:" not in md
    assert "```\nx = 1\ny = 2\n```" in md
    assert "| A | B |" in md and "| 1 | a\\|b |" in md
    # 危险与无关标签整体丢弃
    assert html_to_markdown("<style>p{color:red}</style><script>x()</script><p>ok</p>") == "ok"
    # 空 / 纯文本 / 坏输入不崩
    assert html_to_markdown(None) == "" and html_to_markdown("  ") == ""
    assert html_to_markdown("纯文本 < 3") == "纯文本 < 3"
    assert "x" in html_to_markdown("<div><p>未闭合 x")
    print("⑧ HTML→Markdown：标题/段落/实体/嵌套列表/链接过滤/代码块/表格/剥离 script ✅")


def main() -> int:
    check_base_urls_and_credential()
    check_test_connection()
    check_list_scopes_pagination()
    check_fetch_mapping()
    check_filters_and_escaping()
    check_version_fallback()
    check_sync_flow_and_dedup()
    check_html_md()
    print("\nAzure DevOps 适配器 + HTML→Markdown 全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
