"""禅道（ZenTaoPMS）任务源适配器离线契约测试（M3）。

用替换 ``orcsy.task_sources.base.httpx.request`` 的方式模拟禅道 REST API v1，
不触网、不起服务；覆盖两种凭据、Token 缓存/失效重登、版本提示、scope 列表、
任务/需求/Bug 拉取映射、状态与负责人过滤、分页、HTML→Markdown、同步去重。

运行：uv run python tests/test_zentao.py
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

import orcsy.task_sources as TS  # noqa: E402
import orcsy.task_sources.base as SB  # noqa: E402
import orcsy.task_sources.zentao as ZT  # noqa: E402

SOURCE_ID = "zt-main"
BASE = "https://zentao.example.com/zentao"
TOKEN = "at_valid_token"
PASSWORD = "s3cret"
CREDENTIAL = f"admin:{PASSWORD}"


class FakeZenTao:
    """模拟禅道 /api.php/v1：tokens / user / projects / executions / tasks /
    products / stories / bugs 与需求详情。分页按 page/limit 切片。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.valid_tokens: set[str] = {TOKEN}
        self.login_tokens: list[str] = ["at_login_1", "at_login_2"]
        self.login_count = 0
        self.fail_status: int | None = None
        self.raw_response: httpx.Response | None = None
        self.profile: dict = {"id": 1, "account": "admin", "realname": "管理员"}
        self.projects: list[dict] = []
        self.products: list[dict] = []
        self.executions: dict[str, list[dict]] = {}
        self.forbidden_exec_projects: set[str] = set()
        self.execution_details: dict[str, dict] = {}
        self.linked_products: dict[str, list[dict]] = {}
        self.tasks: dict[str, list[dict]] = {}
        self.misroute_execs: dict[str, str] = {}
        self.stories: dict[str, list[dict]] = {}
        self.story_details: dict[str, dict] = {}
        self.bugs: dict[str, list[dict]] = {}

    def _paged(self, items: list[dict], q: dict, key: str) -> httpx.Response:
        page = max(1, int(q.get("page", 1) or 1))
        limit = max(1, int(q.get("limit", 20) or 20))
        start = (page - 1) * limit
        return httpx.Response(200, json={
            "page": page, "total": len(items), "limit": limit,
            key: items[start:start + limit]})

    def request(self, method: str, url: str, *, headers=None, params=None, json=None,
                content=None, auth=None, timeout=None, trust_env=None):
        q = dict(params or {})
        self.calls.append({"method": method, "url": url, "params": q,
                           "body": json, "headers": dict(headers or {})})
        if self.raw_response is not None:
            return self.raw_response
        if self.fail_status:
            return httpx.Response(self.fail_status, json={"error": "模拟故障"})
        if isinstance(params, dict) is False and params:
            q.update({k: v[0] for k, v in parse_qs(str(params)).items()})
        path = urlparse(url).path
        marker = "/api.php/v1"
        if marker not in path:
            return httpx.Response(404, json={"error": "Entry not found"})
        sub = path.split(marker, 1)[1]
        hdrs = dict(headers or {})
        if sub == "/tokens" and method == "POST":
            self.login_count += 1
            body = json or {}
            if body.get("account") != "admin" or body.get("password") != PASSWORD:
                return httpx.Response(400, json={"error": "登录失败，请检查用户名或密码。"})
            idx = min(self.login_count - 1, len(self.login_tokens) - 1)
            token = self.login_tokens[idx]
            self.valid_tokens.add(token)
            return httpx.Response(200, json={"token": token})
        token = hdrs.get("Token", "")
        if not token or token not in self.valid_tokens:
            return httpx.Response(401, json={"error": "Unauthorized"})
        if sub == "/user" and method == "GET":
            return httpx.Response(200, json={"profile": self.profile})
        if sub == "/projects" and method == "GET":
            return self._paged(self.projects, q, "projects")
        if sub == "/products" and method == "GET":
            if q.get("project"):
                items = self.linked_products.get(str(q["project"]), [])
                return httpx.Response(200, json={"page": 1, "total": len(items),
                                                 "limit": len(items) or 20,
                                                 "products": items})
            return self._paged(self.products, q, "products")
        m = re.fullmatch(r"/projects/([^/]+)/executions", sub)
        if m and method == "GET":
            if m.group(1) in self.forbidden_exec_projects:
                return httpx.Response(403, json={"error": "forbidden"})
            return self._paged(self.executions.get(m.group(1), []), q, "executions")
        m = re.fullmatch(r"/executions/([^/]+)/tasks", sub)
        if m and method == "GET":
            actual = self.misroute_execs.get(m.group(1), m.group(1))
            items = [{**dict(it), "execution": it.get("execution", _id)} for it, _id in
                     ((x, actual) for x in self.tasks.get(actual, []))]
            return self._paged(items, q, "tasks")
        if sub == "/tasks" and method == "GET":
            items = []
            for key, rows in self.tasks.items():
                for row in rows:
                    items.append({**dict(row), "execution": row.get("execution", key)})
            items.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
            return self._paged(items, q, "tasks")
        m = re.fullmatch(r"/executions/([^/]+)", sub)
        if m and method == "GET":
            detail = self.execution_details.get(m.group(1))
            if detail is not None:
                return httpx.Response(200, json=detail)
            return httpx.Response(404, json={"error": "对象不存在"})
        m = re.fullmatch(r"/products/([^/]+)/stories", sub)
        if m and method == "GET":
            return self._paged(self.stories.get(m.group(1), []), q, "stories")
        m = re.fullmatch(r"/products/([^/]+)/bugs", sub)
        if m and method == "GET":
            return self._paged(self.bugs.get(m.group(1), []), q, "bugs")
        m = re.fullmatch(r"/stories/([^/]+)", sub)
        if m and method == "GET":
            detail = self.story_details.get(m.group(1))
            if detail is not None:
                return httpx.Response(200, json=detail)
            return httpx.Response(400, json={"error": "抱歉，您访问的对象不存在！"})
        return httpx.Response(404, json={"error": "Entry not found"})

    def last(self, fragment: str) -> dict:
        for call in reversed(self.calls):
            if fragment in call["url"]:
                return call
        raise AssertionError(f"未找到调用：{fragment}")


class _Patch:
    def __init__(self, fake: FakeZenTao) -> None:
        self.fake = fake

    def __enter__(self):
        self._orig = SB.httpx.request
        SB.httpx.request = self.fake.request
        return self.fake

    def __exit__(self, *exc):
        SB.httpx.request = self._orig
        return False


def _source(**extra) -> dict:
    base = {"id": SOURCE_ID, "type": "zentao", "base_url": BASE,
            "scope": {"execution_id": "4", "object": "task"}}
    base.update(extra)
    return base


def _raises(fn, *args, needle: str = "", **kw) -> str:
    try:
        fn(*args, **kw)
    except TS.SourceError as e:
        assert needle in str(e), f"错误信息应含 {needle!r}：{e}"
        return str(e)
    raise AssertionError(f"应抛 SourceError（含 {needle!r}）")


def _task(tid: int, name: str, status: str = "wait", pri: int = 2, **extra) -> dict:
    item = {
        "id": tid, "name": name, "status": status, "pri": pri,
        "desc": f"<p><strong>{name}</strong>描述</p><ul><li>步骤一</li></ul>",
        "assignedTo": {"id": 1, "account": "admin", "realname": "管理员"},
        "openedDate": "2026-12-15T10:00:00Z", "lastEditedDate": None,
    }
    item.update(extra)
    return item


# ---------- 1. 凭据与认证 ----------

def check_credentials_and_login() -> None:
    ZT.clear_token_cache()
    fake = FakeZenTao()
    fake.projects = [{"id": 1, "name": "项目一"}]
    cfg = TS.normalize_task_source(_source())
    # 裸 Token 直接走 Token 头，不调 /tokens
    with _Patch(fake):
        info = ZT.PROVIDER.test(cfg, TOKEN)
        assert "已连接禅道" in info["message"] and "admin" in info["account"], info
        assert fake.last("/user")["headers"]["Token"] == TOKEN
        assert fake.login_count == 0
    # 账号:密码 → 登录换 Token，并内存缓存（第二次不再登录）
    ZT.clear_token_cache()
    fake2 = FakeZenTao()
    with _Patch(fake2):
        ZT.PROVIDER.test(cfg, CREDENTIAL)
        ZT.PROVIDER.test(cfg, CREDENTIAL)
        login = fake2.last("/api.php/v1/tokens")
        assert fake2.login_count == 1, fake2.login_count
        assert login["body"] == {"account": "admin", "password": PASSWORD}
        user = fake2.last("/api.php/v1/user")
        assert user["headers"]["Token"] == "at_login_1"
    # 缓存 Token 失效 → 401 自动重登一次并重试
    fake3 = FakeZenTao()
    with _Patch(fake3):
        ZT.PROVIDER.test(cfg, CREDENTIAL)  # 缓存 at_login_1
        fake3.valid_tokens = {"at_login_2"}  # 旧 Token 失效，重登应发 at_login_2
        info = ZT.PROVIDER.test(cfg, CREDENTIAL)
        assert "已连接禅道" in info["message"]
        assert fake3.login_count == 2, fake3.login_count
        assert fake3.last("/api.php/v1/user")["headers"]["Token"] == "at_login_2"
    # 错误密码 / 空凭据 / 格式错误
    ZT.clear_token_cache()
    fake4 = FakeZenTao()
    with _Patch(fake4):
        msg = _raises(ZT.PROVIDER.test, cfg, "admin:wrong", needle="账号或密码错误")
        assert "账号:密码" in msg
        _raises(ZT.PROVIDER.test, cfg, "", needle="凭据")
        _raises(ZT.PROVIDER.test, cfg, ":secret", needle="账号:密码")
        _raises(ZT.PROVIDER.test, cfg, "token:", needle="不能为空")
        # token: 前缀可强制当作 Token（即使内容含冒号）
        fake4.valid_tokens.add("at:colon")
        with _Patch(fake4):
            ZT.PROVIDER.test(cfg, "token:at:colon")
    # 没有 Token / 无效 Token 的 401 提示
    fake5 = FakeZenTao()
    with _Patch(fake5):
        msg = _raises(ZT.PROVIDER.test, cfg, "bad-token", needle="401")
        assert "Token" in msg
    print("① 凭据：Token 直连、账号:密码登录换 Token 并缓存、401 自动重登、坏凭据提示 ✅")


# ---------- 2. 基础配置与版本提示 ----------

def check_base_url_and_errors() -> None:
    ZT.clear_token_cache()
    fake = FakeZenTao()
    fake.projects = [{"id": 1, "name": "项目一"}]
    # base_url 带 index.php/api.php 后缀自动剥离；保留子路径
    for base in (BASE + "/", BASE + "/index.php", BASE + "/api.php"):
        cfg = TS.normalize_task_source(_source(base_url=base))
        fake.calls.clear()
        with _Patch(fake):
            ZT.PROVIDER.test(cfg, TOKEN)
        assert fake.last("/user")["url"] == BASE + "/api.php/v1/user"
    # scope.object 非法（仅 fetch 校验；test / scopes 可用草稿占位）
    cfg = TS.normalize_task_source(_source(scope={"execution_id": "4", "object": "epic"}))
    with _Patch(fake):
        ZT.PROVIDER.test(cfg, TOKEN)
        _raises(ZT.PROVIDER.fetch, cfg, TOKEN, cfg["scope"], needle="scope.object")
    # 404 / 非 JSON → 版本与 base_url 提示
    cfg_task = TS.normalize_task_source(_source())
    fake2 = FakeZenTao()
    fake2.fail_status = 404
    with _Patch(fake2):
        msg = _raises(ZT.PROVIDER.test, cfg_task, TOKEN, needle="18.x")
        assert "base_url" in msg
    fake3 = FakeZenTao()
    fake3.raw_response = httpx.Response(200, text="<html>welcome</html>")
    with _Patch(fake3):
        msg = _raises(ZT.PROVIDER.test, cfg_task, TOKEN, needle="REST API")
        assert "18.x" in msg
    # 400 服务端错误信息透传（需求详情不存在）
    fake4 = FakeZenTao()
    fake4.stories = {"1": [{"id": 999, "title": "坏需求", "status": "active", "pri": 2}]}
    cfg_story = TS.normalize_task_source(_source(scope={"product_id": "1", "object": "story"}))
    with _Patch(fake4):
        msg = _raises(ZT.PROVIDER.fetch, cfg_story, TOKEN, cfg_story["scope"],
                      needle="对象不存在")
        assert "详情" in msg
    print("② base_url 子路径/后缀、scope.object 校验、404/非 JSON/400 错误提示 ✅")


# ---------- 3. 列面板/产品 ----------

def check_list_scopes() -> None:
    ZT.clear_token_cache()
    fake = FakeZenTao()
    fake.projects = [{"id": 1, "name": "项目一"}, {"id": 2, "name": "项目二"}]
    fake.executions = {"1": [{"id": 11, "name": "Sprint A"}],
                       "2": [{"id": 21, "name": "Sprint B"}, {"id": 22, "name": "Sprint C"}]}
    fake.products = [{"id": 3, "name": "产品甲"}, {"id": 4, "name": "产品乙"}]
    cfg = TS.normalize_task_source(_source())
    with _Patch(fake):
        scopes = ZT.PROVIDER.list_scopes(cfg, TOKEN)
    assert [(s.id, s.name, s.parent) for s in scopes] == [
        ("11", "Sprint A", "项目一"),
        ("21", "Sprint B", "项目二"),
        ("22", "Sprint C", "项目二")], scopes
    # story/bug 对象 → 产品列表
    for obj in ("story", "bug"):
        cfg2 = TS.normalize_task_source(_source(scope={"object": obj}))
        with _Patch(fake):
            scopes2 = ZT.PROVIDER.list_scopes(cfg2, TOKEN)
        assert [(s.id, s.name) for s in scopes2] == [("3", "产品甲"), ("4", "产品乙")]
    # 分页：>100 个项目 → 发两页
    fake2 = FakeZenTao()
    fake2.projects = [{"id": i, "name": f"P{i}"} for i in range(1, 106)]
    fake2.executions = {}
    cfg3 = TS.normalize_task_source(_source())
    with _Patch(fake2):
        got = ZT.PROVIDER.list_scopes(cfg3, TOKEN)
    assert got == []
    proj_calls = [c for c in fake2.calls if c["url"].endswith("/projects")]
    assert [c["params"]["page"] for c in proj_calls] == [1, 2], proj_calls
    # 某个项目取执行失败（403）跳过，不拖垮其余项目
    fake3 = FakeZenTao()
    fake3.projects = [{"id": 1, "name": "P1"}, {"id": 2, "name": "P2"}]
    fake3.executions = {"2": [{"id": 21, "name": "S2"}]}
    fake3.forbidden_exec_projects = {"1"}
    with _Patch(fake3):
        got3 = ZT.PROVIDER.list_scopes(cfg, TOKEN)
    assert [(s.id, s.parent) for s in got3] == [("21", "P2")], got3
    print("③ list_scopes：task→执行（带项目名）、story/bug→产品、分页、单项目失败跳过 ✅")


# ---------- 4. 任务拉取映射与过滤 ----------

def check_fetch_tasks() -> None:
    ZT.clear_token_cache()
    fake = FakeZenTao()
    fake.tasks = {"4": [
        _task(1, "修复登录超时", "wait", 1),
        _task(2, "补充导出说明", "doing", 3,
              desc="<script>alert(1)</script><p>导出 CSV 时补充列说明。</p>"),
        _task(3, "已完成任务", "done", 2),
        _task(4, "关闭任务", "closed", 2),
        _task(5, "暂停任务", "pause", 2),
        _task(6, "取消任务", "cancel", 2),
        _task(7, "无负责人任务", "wait", 4,
              assignedTo={"id": 2, "account": "bob", "realname": "Bob"},
              lastEditedDate="2026-12-16T08:00:00Z", desc=""),
    ]}
    cfg = TS.normalize_task_source(_source())
    with _Patch(fake):
        tasks = ZT.PROVIDER.fetch(cfg, TOKEN, cfg["scope"])
    # 默认只拉 wait/doing
    assert [t.external_id for t in tasks] == ["1", "2", "7"], [t.external_id for t in tasks]
    by_id = {t.external_id: t for t in tasks}
    t1 = by_id["1"]
    assert t1.title == "修复登录超时" and t1.provider == "zt"
    assert t1.source_id == SOURCE_ID and t1.status == "wait"
    assert t1.priority == "P1", t1.priority
    assert t1.assigned_to == "管理员"
    assert "**修复登录超时**描述" in t1.body and "- 步骤一" in t1.body
    assert t1.url == BASE + "/index.php?m=task&f=view&taskID=1"
    assert t1.updated_at == "2026-12-15T10:00:00Z"
    t2 = by_id["2"]
    assert t2.priority == "P3" and "alert(1)" not in t2.body and "导出 CSV" in t2.body
    t7 = by_id["7"]
    assert t7.priority == "P4" and t7.assigned_to == "Bob"
    assert t7.updated_at == "2026-12-16T08:00:00Z"
    assert t7.body == ""  # desc 为空由 importer 兜底成标题
    # 显式状态白名单 / 大小写不敏感 / 优先级映射覆盖
    cfg2 = TS.normalize_task_source(_source(
        filters={"statuses": ["DONE", "closed"]},
        mapping={"priority": {"2": "P0"}}))
    with _Patch(fake):
        done = ZT.PROVIDER.fetch(cfg2, TOKEN, cfg2["scope"])
    assert [t.external_id for t in done] == ["3", "4"], [t.external_id for t in done]
    assert all(t.priority == "P0" for t in done)
    # 负责人过滤：账号/姓名/@me
    cfg3 = TS.normalize_task_source(_source(filters={"assigned_to": "bob"}))
    with _Patch(fake):
        bob = ZT.PROVIDER.fetch(cfg3, TOKEN, cfg3["scope"])
    assert [t.external_id for t in bob] == ["7"]
    cfg4 = TS.normalize_task_source(_source(filters={"assigned_to": "@me"}))
    with _Patch(fake):
        mine = ZT.PROVIDER.fetch(cfg4, TOKEN, cfg4["scope"])
    assert [t.external_id for t in mine] == ["1", "2"], [t.external_id for t in mine]
    assert fake.last("/user")["method"] == "GET"
    # 未填 execution_id：project_id 唯一执行自动解析；多执行报错；无提示
    cfg5 = TS.normalize_task_source(_source(scope={"project_id": "9", "object": "task"}))
    fake.executions = {"9": [{"id": "4", "name": "Sprint 1"}]}
    with _Patch(fake):
        got = ZT.PROVIDER.fetch(cfg5, TOKEN, cfg5["scope"])
    assert len(got) == 3
    fake.executions = {"9": [{"id": "4", "name": "S"}, {"id": "5", "name": "S2"}]}
    cfg6 = TS.normalize_task_source(_source(scope={"project_id": "9", "object": "task"}))
    with _Patch(fake):
        _raises(ZT.PROVIDER.fetch, cfg6, TOKEN, cfg6["scope"], needle="多个执行")
    cfg7 = TS.normalize_task_source(_source(scope={"project_id": "8", "object": "task"}))
    fake.executions = {}
    with _Patch(fake):
        _raises(ZT.PROVIDER.fetch, cfg7, TOKEN, cfg7["scope"], needle="没有执行")
    cfg8 = TS.normalize_task_source(_source(scope={"object": "task"}))
    with _Patch(fake):
        _raises(ZT.PROVIDER.fetch, cfg8, TOKEN, cfg8["scope"], needle="execution_id")
    # 分页 + 200 上限
    fake2 = FakeZenTao()
    fake2.tasks = {"4": [_task(i, f"T{i}", "wait", 2) for i in range(1, 106)]}
    cfg9 = TS.normalize_task_source(_source())
    with _Patch(fake2):
        many = ZT.PROVIDER.fetch(cfg9, TOKEN, cfg9["scope"])
    assert len(many) == 105
    pages = [c["params"]["page"] for c in fake2.calls if "/tasks" in c["url"]]
    assert pages == [1, 2], pages
    fake3 = FakeZenTao()
    fake3.tasks = {"4": [_task(i, f"T{i}", "wait", 2) for i in range(1, 251)]}
    with _Patch(fake3):
        capped = ZT.PROVIDER.fetch(cfg9, TOKEN, cfg9["scope"])
    assert len(capped) == 200
    # 单执行项目：/executions/{id}/tasks 返回了别的执行任务 → 回落 /tasks?search=1 按执行过滤
    fake4 = FakeZenTao()
    fake4.tasks = {
        "2": [_task(11, "单执行项目任务", "wait", 1)],
        "4": [_task(21, "别的执行任务", "doing", 2)],
    }
    fake4.misroute_execs = {"2": "4"}
    cfg_single = TS.normalize_task_source(_source(scope={"execution_id": "2", "object": "task"}))
    with _Patch(fake4):
        single = ZT.PROVIDER.fetch(cfg_single, TOKEN, cfg_single["scope"])
    assert [t.external_id for t in single] == ["11"], [t.external_id for t in single]
    search_call = fake4.last("/api.php/v1/tasks")
    assert search_call["params"].get("search") == 1
    assert search_call["params"].get("status") == "doing,wait", search_call["params"]
    # 正常执行无任务时读执行详情成功 → 不回落搜索
    fake5 = FakeZenTao()
    fake5.execution_details = {"4": {"id": 4, "name": "Sprint 1"}}
    with _Patch(fake5):
        assert ZT.PROVIDER.fetch(cfg9, TOKEN, cfg9["scope"]) == []
        assert not [c for c in fake5.calls if c["url"].endswith("/api.php/v1/tasks")]
    print("④ 任务拉取：状态默认 wait/doing、优先级/映射、HTML→MD、负责人过滤、execution 解析、单执行回落、分页与 200 上限 ✅")


# ---------- 5. 需求与 Bug 拉取 ----------

def check_fetch_stories_and_bugs() -> None:
    ZT.clear_token_cache()
    fake = FakeZenTao()
    fake.products = [{"id": 1, "name": "产品甲"}]
    fake.stories = {"1": [
        {"id": 101, "title": "登录优化", "status": "reviewing", "pri": 1,
         "assignedTo": {"account": "admin", "realname": "管理员"},
         "openedDate": "2026-12-15T10:00:00Z"},
        {"id": 102, "title": "已关闭需求", "status": "closed", "pri": 2},
        {"id": 103, "title": "无验收标准", "status": "active", "pri": 2},
    ]}
    fake.story_details = {
        "101": {"id": 101, "title": "登录优化", "status": "reviewing", "pri": 1,
                "spec": "<p>支持<strong>记住登录</strong></p><ul><li>勾选项</li></ul>",
                "verify": "<p>30 天内免登录。</p>"},
        "102": {"id": 102, "title": "已关闭需求", "status": "closed", "pri": 2,
                "spec": "<p>已完成</p>", "verify": ""},
        "103": {"id": 103, "title": "无验收标准", "status": "active", "pri": 2,
                "spec": "纯文本说明", "verify": ""},
    }
    fake.bugs = {"1": [
        {"id": 201, "title": "导出乱码", "status": "active", "pri": 2,
         "steps": "<p>1. 打开导出</p><p>2. 用 Excel 打开</p>",
         "assignedTo": {"account": "admin", "realname": "管理员"},
         "openedDate": "2026-12-15T11:00:00Z"},
        {"id": 202, "title": "已解决 Bug", "status": "resolved", "pri": 3,
         "steps": "<p>修复说明</p>"},
        {"id": 203, "title": "已关闭 Bug", "status": "closed", "pri": 1},
    ]}
    cfg = TS.normalize_task_source(_source(scope={"product_id": "1", "object": "story"}))
    with _Patch(fake):
        stories = ZT.PROVIDER.fetch(cfg, TOKEN, cfg["scope"])
    assert [t.external_id for t in stories] == ["101", "103"], [t.external_id for t in stories]
    s101, s103 = stories
    assert s101.title == "登录优化" and s101.status == "reviewing" and s101.priority == "P1"
    assert "**记住登录**" in s101.body and "- 勾选项" in s101.body
    assert "## 验收标准" in s101.body and "30 天内免登录" in s101.body
    assert s101.url == BASE + "/index.php?m=story&f=view&storyID=101"
    assert s101.assigned_to == "管理员"
    assert s103.body == "纯文本说明" and "## 验收标准" not in s103.body
    assert fake.last("/stories/101")["method"] == "GET"
    # 显式状态过滤
    cfg_closed = TS.normalize_task_source(_source(
        scope={"product_id": "1", "object": "story"}, filters={"statuses": ["closed"]}))
    with _Patch(fake):
        closed_stories = ZT.PROVIDER.fetch(cfg_closed, TOKEN, cfg_closed["scope"])
    assert [t.external_id for t in closed_stories] == ["102"]
    # Bug：默认排除 closed（保留 active/resolved）
    cfg_bug = TS.normalize_task_source(_source(scope={"product_id": "1", "object": "bug"}))
    with _Patch(fake):
        bugs = ZT.PROVIDER.fetch(cfg_bug, TOKEN, cfg_bug["scope"])
    assert [t.external_id for t in bugs] == ["201", "202"], [t.external_id for t in bugs]
    b201, b202 = bugs
    assert b201.title == "导出乱码" and b201.priority == "P2"
    assert "1. 打开导出" in b201.body and "用 Excel 打开" in b201.body
    assert b201.url == BASE + "/index.php?m=bug&f=view&bugID=201"
    assert b201.assigned_to == "管理员"
    assert b202.status == "resolved" and b202.priority == "P3"
    # project_id / execution_id 自动推导唯一产品
    fake.linked_products = {"3": [{"id": 1, "name": "产品甲"}]}
    fake.execution_details = {"4": {"id": 4, "project": 3,
                                    "products": [{"id": 1, "name": "产品甲"}]}}
    for scope in ({"project_id": "3", "object": "story"},
                  {"execution_id": "4", "object": "bug"}):
        cfg_auto = TS.normalize_task_source(_source(scope=scope))
        with _Patch(fake):
            got = ZT.PROVIDER.fetch(cfg_auto, TOKEN, cfg_auto["scope"])
        assert len(got) >= 2, got
    # 多个产品未指定 product_id → 报错
    fake.execution_details = {"4": {"id": 4, "project": 3,
                                    "products": [{"id": 1}, {"id": 2}]}}
    cfg_multi = TS.normalize_task_source(_source(scope={"execution_id": "4", "object": "story"}))
    with _Patch(fake):
        _raises(ZT.PROVIDER.fetch, cfg_multi, TOKEN, cfg_multi["scope"],
                needle="product_id")
    # 需求详情读取失败 → 明确报错
    fake.story_details = {}
    cfg_bad = TS.normalize_task_source(_source(scope={"product_id": "1", "object": "story"}))
    with _Patch(fake):
        _raises(ZT.PROVIDER.fetch, cfg_bad, TOKEN, cfg_bad["scope"], needle="详情")
    print("⑤ 需求/Bug：spec+verify→验收标准节、steps HTML→MD、默认排除 closed、产品推导与缺 product_id 提示 ✅")


# ---------- 6. 同步去重全流程 ----------

def check_sync_flow() -> None:
    ZT.clear_token_cache()
    fake = FakeZenTao()
    fake.tasks = {"4": [_task(2, "修复登录超时", "wait", 1),
                        _task(3, "补充导出说明", "doing", 3)]}
    source = TS.normalize_task_source(_source(id="main"))
    with tempfile.TemporaryDirectory() as td:
        tasks_dir = Path(td) / "tasks"
        with _Patch(fake):
            p = TS.sync_task_source("demo", source, tasks_dir, credential=TOKEN, preview=True)
            assert p["preview"] is True and p["total"] == 2
            assert [i["exists"] for i in p["items"]] == [False, False]
            assert not tasks_dir.exists(), "preview 不应写任何文件"
            r = TS.sync_task_source("demo", source, tasks_dir, credential=TOKEN)
            assert (r["imported"], r["skipped"], r["failed"]) == (2, 0, 0), r
            files = sorted(p.name for p in tasks_dir.glob("*.md"))
            assert files == ["zt-main-2.md", "zt-main-3.md"], files
            body = (tasks_dir / "zt-main-2.md").read_text(encoding="utf-8")
            meta = yaml.safe_load(body.split("---")[1])
            assert meta["title"] == "修复登录超时" and meta["priority"] == "P1"
            assert meta["source_key"] == "zt-main-2"
            assert meta["source_url"] == BASE + "/index.php?m=task&f=view&taskID=2"
            assert meta["external_status"] == "wait"
            r2 = TS.sync_task_source("demo", source, tasks_dir, credential=TOKEN)
            assert (r2["imported"], r2["skipped"]) == (0, 2), r2
            p2 = TS.sync_task_source("demo", source, tasks_dir, credential=TOKEN, preview=True)
            assert [i["exists"] for i in p2["items"]] == [True, True]
        with _Patch(fake):
            assert "已连接禅道" in TS.test_source(source, TOKEN)["message"]
            scopes = TS.list_scopes(source, TOKEN)
        assert any(t["type"] == "zentao" and t["key"] == "zt" for t in TS.provider_types())
        # 未捕获 _raises 辅助（仅占位避免静态警告）
    print("⑥ 同步全流程：预览/导入/去重/文件名与来源元数据、provider_types 注册 ✅")


# ---------- 7. 凭据格式边界 ----------

def check_credential_parsing() -> None:
    assert ZT.PROVIDER._credential_parts("at_x")[0] == "at_x"
    assert ZT.PROVIDER._credential_parts("token:a:b")[0] == "a:b"
    token, account, password = ZT.PROVIDER._credential_parts("admin:p:a:s:s")
    assert token == "" and account == "admin" and password == "p:a:s:s"
    _raises(ZT.PROVIDER._credential_parts, "", needle="凭据")
    print("⑦ 凭据解析：Token/前缀/账号:密码（密码含冒号）边界 ✅")


def main() -> int:
    check_credentials_and_login()
    check_base_url_and_errors()
    check_list_scopes()
    check_fetch_tasks()
    check_fetch_stories_and_bugs()
    check_sync_flow()
    check_credential_parsing()
    print("\n禅道适配器全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
