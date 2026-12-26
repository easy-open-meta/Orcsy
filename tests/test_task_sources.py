"""任务源（Task Source）内核（M2）自检：配置清洗与往返、注册表、导入器、
repo token 明文迁移、出网白名单派生、调度循环、Web 端点。

运行：uv run python tests/test_task_sources.py
设计：docs/design-task-sources.md
"""

from __future__ import annotations

import sys
import tempfile
import time
import types
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_stdout_reconfigure):
    _stdout_reconfigure(encoding="utf-8", errors="replace")

import orcsy.security.secret_store as secret_store  # noqa: E402
from orcsy.config import AppConfig, ProjectConfig, load_config, save_config  # noqa: E402
from orcsy.integrations.issues import normalize_repo  # noqa: E402
from orcsy.runtime.scheduler import Scheduler  # noqa: E402
from orcsy.security.egress import _collect_urls  # noqa: E402
from orcsy.security.secret_store import migrate_config_secrets, migrate_repo_token, resolve_repo_token  # noqa: E402
from orcsy.task_sources import (  # noqa: E402
    ExternalTask,
    Scope,
    SourceError,
    get_provider,
    list_scopes,
    normalize_task_sources,
    provider_types,
    register_provider,
    resolve_credential,
    test_source,
)
from orcsy.task_sources.importer import build_task_file, import_external_tasks, preview_items, task_stem  # noqa: E402


class FakeStore:
    """内存 SecretStore 替身：只需 get/set/delete/backend。"""

    backend = "memory"

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get(self, ref: str) -> str | None:
        return self.data.get(ref)

    def set(self, ref: str, value: str) -> None:
        self.data[ref] = value

    def delete(self, ref: str) -> None:
        self.data.pop(ref, None)


class FakeProvider:
    """测试用适配器：记录调用、可注入任务/失败。"""

    type = "fake_board"
    key = "fake"
    label = "假面板"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.tasks: list[ExternalTask] = []
        self.fail = False

    def test(self, cfg: dict, credential: str) -> dict:
        return {"message": f"已连接 {cfg['base_url']}（{'凭据' if credential else '匿名'}）"}

    def list_scopes(self, cfg: dict, credential: str) -> list[Scope]:
        return [Scope("p1", "Project 1", "Org"), Scope("p2", "Project 2", "Org")]

    def fetch(self, cfg: dict, credential: str, scope: dict) -> list[ExternalTask]:
        if self.fail:
            raise SourceError("模拟平台故障")
        self.calls.append((cfg["id"], credential, dict(scope)))
        return [t for t in self.tasks if t.source_id == cfg["id"]]


_PROVIDER = FakeProvider()
try:
    register_provider(_PROVIDER)
except SourceError:  # 重复运行时幂等
    pass


def _source(sid: str = "fake-main", **extra) -> dict:
    return {"id": sid, "type": "fake_board", "label": "测试面板",
            "base_url": "https://board.example", "scope": {"project": "p1"}, **extra}


def _task(n: int, sid: str = "fake-main", **kw) -> ExternalTask:
    fields = {"provider": "fake", "source_id": sid, "external_id": str(n),
              "title": f"任务 {n}", "body": f"正文 {n}", "labels": ["web"],
              "priority": "P2", "url": f"https://board.example/wi/{n}",
              "status": "Doing", "assigned_to": "zhang", "updated_at": "2026-12-15"}
    fields.update(kw)
    return ExternalTask(**fields)


def _expect_error(fn, *args, needle: str = "", **kw) -> str:
    """断言 fn 抛错且信息含 needle；needle 缺省取最后一个位置参数（便于 `_expect_error(f, x, "提示")`）。"""
    args = list(args)
    if not needle and len(args) >= 2 and isinstance(args[-1], str):
        needle = args.pop()
    assert needle, "_expect_error 需要断言关键字"
    try:
        fn(*args, **kw)
    except (SourceError, ValueError) as e:
        assert needle in str(e), f"错误信息应含 {needle!r}：{e}"
        return str(e)
    raise AssertionError(f"应被拒绝：{needle}")


def _tmp_config(td: str) -> tuple[Path, AppConfig]:
    path = Path(td) / "config.yaml"
    path.write_text(yaml.safe_dump({
        "llm": {"provider": "openai", "api_key": "sk-x",
                "base_url": "https://a.example/v1", "model": "m"},
    }), encoding="utf-8")
    cfg = load_config(path, require_api_key=False)
    cfg.source_path = path
    return path, cfg


# ---------- 1. 配置清洗 ----------

def check_normalize() -> None:
    out = normalize_task_sources([_source(pull={"interval_seconds": 30, "limit": 500})])
    s = out[0]
    assert s["id"] == "fake-main" and s["label"] == "测试面板" and s["enabled"] is True
    assert s["base_url"] == "https://board.example" and s["scope"] == {"project": "p1"}
    assert s["pull"] == {"interval_seconds": 60, "limit": 200}, "interval 钳到 60、limit 封顶 200"
    assert normalize_task_sources(None) == []
    assert normalize_task_sources([]) == []
    # label 缺省回落 id；enabled 缺省 True
    bare = normalize_task_sources([{"id": "b1", "type": "fake_board",
                                   "base_url": "https://b.example", "scope": {"a": 1}}])[0]
    assert bare["label"] == "b1" and bare["enabled"] is True
    # 未知键被丢弃（往返字节稳定），嵌套对象被拒
    dropped = normalize_task_sources([_source(extra_key="x")])[0]
    assert "extra_key" not in dropped
    _expect_error(normalize_task_sources, [_source(scope={"a": {"b": 1}})], "必须是标量")
    # id / type 规则
    _expect_error(normalize_task_sources, [{"id": "-bad", "type": "fake_board",
                                            "base_url": "https://x.example", "scope": {"a": 1}}], "id 必须是")
    _expect_error(normalize_task_sources, [_source(type="Bad-Type")], "type 必须是")
    # base_url：只收 http(s)，拒绝带用户名密码
    _expect_error(normalize_task_sources, [_source(base_url="ftp://board.example")], "http(s)")
    _expect_error(normalize_task_sources, [_source(base_url="https://user:pw@board.example")], "用户名密码")
    _expect_error(normalize_task_sources, [_source(base_url="")], "不能为空")
    # scope 必填、credential_ref 只认 secret://
    _expect_error(normalize_task_sources, [{"id": "a", "type": "fake_board",
                                            "base_url": "https://x.example"}], "scope 不能为空")
    _expect_error(normalize_task_sources, [_source(credential_ref="plain-text")], "secret://")
    ok_ref = normalize_task_sources([_source(credential_ref="secret://p/a/task_source/x-1")])[0]
    assert ok_ref["credential_ref"].startswith("secret://"), "合法引用原样保留"
    # id 唯一；类型非法
    _expect_error(normalize_task_sources, [_source(), _source()], "重复的来源 id")
    _expect_error(normalize_task_sources, {"id": "x"}, "必须是列表")
    _expect_error(normalize_task_sources, [_source(enabled="yes")], "布尔值")
    print("① 配置清洗：id/type/base_url/scope/pull 钳制与拒绝规则 ✅")


# ---------- 2. 配置往返（字节级） ----------

def check_roundtrip() -> None:
    with tempfile.TemporaryDirectory() as td:
        path, cfg = _tmp_config(td)
        path.write_text(yaml.safe_dump({
            "llm": {"provider": "openai", "api_key": "sk-x",
                    "base_url": "https://a.example/v1", "model": "m"},
            "projects": [
                {"name": "demo", "path": td,
                 "task_sources": [_source(credential_ref="secret://orcsy/project/demo/task_source/fake-main-abc"),
                                  _source("no-interval", pull={"limit": 5})]},
                {"name": "no-key", "path": td},
                {"name": "empty-list", "path": td, "task_sources": []},
            ],
        }), encoding="utf-8")
        cfg = load_config(path, require_api_key=False)
        cfg.source_path = path
        save_config(cfg)
        first = path.read_text(encoding="utf-8")
        cfg2 = load_config(path, require_api_key=False)
        cfg2.source_path = path
        save_config(cfg2)
        assert path.read_text(encoding="utf-8") == first, "两次保存应字节一致"
        # None = 配置未写该键（不落盘）；[] = 显式空列表（保留）
        assert cfg.projects[0].task_sources[0]["credential_ref"].startswith("secret://")
        assert cfg.projects[1].task_sources is None
        assert cfg.projects[2].task_sources == []
        docs = yaml.safe_load(first)
        assert "task_sources" not in docs["projects"][1]
        assert docs["projects"][2]["task_sources"] == []
        # 明文凭据不得出现在配置文件里
        assert "fake-main-abc" in first and "credential:" not in first
        # 加载期拒绝非法配置
        path.write_text(yaml.safe_dump({
            "llm": {"provider": "openai", "api_key": "sk-x",
                    "base_url": "https://a.example/v1", "model": "m"},
            "projects": [{"name": "demo", "path": td,
                          "task_sources": [_source(base_url="https://u:p@x.example")]}],
        }), encoding="utf-8")
        try:
            load_config(path, require_api_key=False)
        except ValueError as e:
            assert "用户名密码" in str(e)
        else:
            raise AssertionError("加载期应拒绝带用户名密码的 base_url")
    print("② 配置往返：字节级一致、None/[] 语义、零明文凭据 ✅")


# ---------- 3. 注册表与测试连接/选面板 ----------

def check_registry_and_endpoints() -> None:
    types = provider_types()
    assert any(t["type"] == "fake_board" for t in types)
    assert get_provider("fake_board") is _PROVIDER
    _expect_error(get_provider, "nope", "未注册")
    # 测试连接/选面板不要求 scope（用户尚未选面板）
    info = test_source(_source() | {"scope": {}}, "pat-123")
    assert info["message"].startswith("已连接")
    scopes = list_scopes({"id": "x", "type": "fake_board",
                          "base_url": "https://board.example"}, "")
    assert [s["id"] for s in scopes] == ["p1", "p2"]
    _expect_error(test_source, {"id": "x", "type": "ghost",
                               "base_url": "https://x.example"}, "", "未注册")
    print("③ 注册表：注册/查询/未注册拒绝、测试连接与选面板免 scope ✅")


# ---------- 4. 导入器 ----------

def check_importer() -> None:
    src = normalize_task_sources([_source(mapping={"require_human_approval": True})])[0]
    task = _task(7, priority="P9", labels=["web", "web", "", "api"], body="x" * 25000,
                 title="标题\n带换行")
    name, content = build_task_file(task, src)
    assert name == "fake-fake-main-7.md", name
    assert task_stem(task) == "fake-fake-main-7"
    meta = yaml.safe_load(content.split("---")[1])
    assert meta["priority"] == "P2", "非法优先级回落 P2"
    assert meta["status"] == "open" and meta["requires_human_approval"] is True
    assert meta["labels"] == ["web", "api"], "去重去空"
    assert meta["source_key"] == "fake-fake-main-7" and meta["external_status"] == "Doing"
    assert meta["title"] == "标题 带换行", "标题换行压成空格"
    assert len(content) < 21000, "正文截断 ≤20k"
    assert "来自 测试面板 · #7 · 负责人 zhang · 更新于 2026-12-15" in content
    assert "https://board.example/wi/7" in content
    # 标签 ≤10、空标题回落、长标题截断
    many = _task(8, labels=[f"l{i}" for i in range(15)], title="", )
    _, c2 = build_task_file(many, src)
    m2 = yaml.safe_load(c2.split("---")[1])
    assert len(m2["labels"]) == 10
    assert m2["title"] == "测试面板 #8"
    long_title = _task(9, title="标" * 300)
    _, c3 = build_task_file(long_title, src)
    assert len(yaml.safe_load(c3.split("---")[1])["title"]) == 200

    with tempfile.TemporaryDirectory() as td:
        tasks_dir = Path(td) / "tasks"
        # 首次导入 2 条
        r = import_external_tasks("demo", src, [_task(1), _task(2)], tasks_dir)
        assert (r["imported"], r["skipped"], r["failed"]) == (2, 0, 0)
        # 重复导入全部跳过；done/ 归档同样算已存在
        r2 = import_external_tasks("demo", src, [_task(1), _task(2), _task(3)], tasks_dir)
        assert (r2["imported"], r2["skipped"]) == (1, 2)
        (tasks_dir / "done").mkdir()
        (tasks_dir / "fake-fake-main-3.md").rename(tasks_dir / "done" / "fake-fake-main-3.md")
        r3 = import_external_tasks("demo", src, [_task(3)], tasks_dir)
        assert r3["skipped"] == 1 and r3["imported"] == 0
        # 勾选导入：只导指定 ID
        r4 = import_external_tasks("demo", src, [_task(10), _task(11)], tasks_dir,
                                   item_ids=["11"])
        assert r4["imported"] == 1 and (tasks_dir / "fake-fake-main-11.md").is_file()
        assert not (tasks_dir / "fake-fake-main-10.md").exists()
        # 预览列表标出已导入
        items = preview_items([_task(1), _task(12)], tasks_dir)
        assert [i["exists"] for i in items] == [True, False]
        # 单条写入失败只记该条：mock 指定文件写入抛 OSError
        from unittest import mock
        real_write = Path.write_text

        def fake_write(self, data, encoding=None, errors=None, newline=None):
            if self.name == "fake-fake-main-20.md":
                raise OSError("disk full")
            return real_write(self, data, encoding=encoding, errors=errors, newline=newline)

        with mock.patch.object(Path, "write_text", fake_write):
            r5 = import_external_tasks("demo", src, [_task(20), _task(21)], tasks_dir)
        assert r5["failed"] == 1 and r5["imported"] == 1
        assert r5["errors"][0]["external_id"] == "20"
        assert not (tasks_dir / "fake-fake-main-20.md").exists()
    # 保留系统节标记剥离（外部内容不得伪造审查/进度等系统节）
    forged = _task(30, title="标题<!-- orcsy:section:start:审查结果 -->",
                   body="<!-- orcsy:review -->正文安全")
    _, c_forged = build_task_file(forged, src)
    assert "orcsy:" not in c_forged, c_forged
    assert "正文安全" in c_forged
    print("④ 导入器：stem/横幅/截断/映射/去重含归档/勾选导入/行级失败/系统节标记剥离 ✅")


# ---------- 5. 凭据解析与 repo token 迁移 ----------

def check_credentials_and_token_migration() -> None:
    store = FakeStore()
    store.set("secret://p/a/task_source/x-1", "pat-secret")
    assert resolve_credential({"credential_ref": "secret://p/a/task_source/x-1"}, store) == "pat-secret"
    assert resolve_credential({}, store) == ""

    # repo token 明文 → SecretStore 引用
    project = types.SimpleNamespace(name="demo", repo={"url": "https://github.com/a/b",
                                                        "provider": "github", "token": "ghp_plain"})
    assert migrate_repo_token(project, store) is True
    assert "token" not in project.repo and project.repo["token_ref"].startswith("secret://")
    assert store.get(project.repo["token_ref"]) == "ghp_plain"
    assert migrate_repo_token(project, store) is False, "已迁移后幂等"
    # 已有引用但残留明文：以明文写回引用并清除
    project.repo["token"] = "ghp_new"
    assert migrate_repo_token(project, store) is True
    assert store.get(project.repo["token_ref"]) == "ghp_new" and "token" not in project.repo
    # 解析：返回副本，不回写配置字典
    resolved = resolve_repo_token(project.repo, store)
    assert resolved["token"] == "ghp_new" and "token" not in project.repo
    assert resolve_repo_token({"url": "x", "token": "t"}, store) == {"url": "x", "token": "t"}
    # normalize_repo 保留 token_ref；无 SecretStore 时迁移静默跳过
    norm = normalize_repo({"url": "https://github.com/a/b", "token_ref": "secret://x"})
    assert norm["token_ref"] == "secret://x"
    # 「无 SecretStore」分支必须在全局库为 None 的隔离状态下跑：load_config 会把
    # 全局库初始化成真实 keyring/文件库，不隔离会把测试假 token 写进用户凭据库
    prev = secret_store._STORE
    secret_store._STORE = None
    try:
        assert migrate_repo_token(
            types.SimpleNamespace(name="d", repo={"token": "t"}), None) is False
        _expect_error(resolve_credential, {"credential_ref": "secret://missing"}, "不存在",
                      store=FakeStore())
        _expect_error(resolve_credential, {"credential_ref": "secret://p/a/task_source/x-1"}, "未初始化")
    finally:
        secret_store._STORE = prev
    # 启动迁移入口：migrate_config_secrets 一并迁移 repo token
    real = ProjectConfig(name="demo", path="/tmp/x",
                         repo={"url": "https://github.com/a/b", "provider": "github",
                               "token": "ghp_z"})
    cfg = types.SimpleNamespace(llm=None, review=None, agent_profiles={}, projects=[real])
    prev = secret_store._STORE
    secret_store._STORE = store
    try:
        assert migrate_config_secrets(cfg, store) is True
        assert "token" not in real.repo and real.repo["token_ref"]
        assert store.get(real.repo["token_ref"]) == "ghp_z"
    finally:
        secret_store._STORE = prev
    print("⑤ 凭据：引用解析/缺失报错、repo token 迁移幂等、运行时副本解析 ✅")


# ---------- 6. 出网白名单派生 ----------

def check_egress_derivation() -> None:
    cfg = types.SimpleNamespace(
        llm=None, review=None, agent_profiles={}, update=None, alerts=None,
        projects=[types.SimpleNamespace(
            llm=None, team=None,
            repo={"url": "https://github.com/a/b"},
            task_sources=[_source("s1", base_url="https://boards.example/org"),
                          _source("s2", base_url="https://ado.example")])])
    urls = _collect_urls(cfg)
    urlset = {str(u).rstrip("/") for u in urls}
    assert {"https://boards.example/org", "https://ado.example"} <= urlset
    assert "https://github.com/a/b" in urlset, "repo 规则不变"
    print("⑥ 出网白名单：task_sources 的 base_url 与 repo 同规则进推导 ✅")


# ---------- 7. 调度循环 ----------

def check_scheduler_loop() -> None:
    with tempfile.TemporaryDirectory() as td:
        _, cfg = _tmp_config(td)
        sched = Scheduler(cfg)
        tasks_dir = Path(td) / "tasks"
        src_ok = normalize_task_sources([_source("ok", pull={"interval_seconds": 60})])[0]
        src_off = normalize_task_sources([_source("off", enabled=False, pull={"interval_seconds": 60})])[0]
        src_manual = normalize_task_sources([_source("manual")])[0]
        src_bad = normalize_task_sources([_source("bad", pull={"interval_seconds": 60})])[0]
        project = ProjectConfig(name="demo", path=td,
                                task_sources=[src_ok, src_off, src_manual, src_bad])
        log = types.SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None)
        agent = types.SimpleNamespace(project=project, tasks_dir=tasks_dir, log=log)
        sched.agents.append(agent)
        _PROVIDER.tasks = [_task(1, "ok"), _task(2, "ok"), _task(1, "bad")]
        _PROVIDER.fail = False
        _PROVIDER.calls.clear()

        def _run_for(source_id: str, fail: bool) -> None:
            _PROVIDER.fail = fail
            sched._source_timers[("demo", source_id)] = 0  # 强制该来源到期
            sched._pull_due_task_sources()
            _PROVIDER.fail = False

        _run_for("ok", False)
        st = sched.task_source_status[("demo", "ok")]
        assert st["imported"] == 2 and st["last_error"] == "" and st["last_run_at"]
        called = [c[0] for c in _PROVIDER.calls]
        assert "ok" in called and "bad" in called, "启用且配了间隔的来源首轮都到期"
        assert "off" not in called and "manual" not in called, "禁用/仅手动的来源不拉"
        # 未到期间隔内不重复拉取
        sched._pull_due_task_sources()
        assert [c[0] for c in _PROVIDER.calls].count("ok") == 1
        # 失败 → 记状态 + 退避（首次失败等待 = 间隔）
        _run_for("bad", True)
        st_bad = sched.task_source_status[("demo", "bad")]
        assert "模拟平台故障" in st_bad["last_error"] and st_bad["backoff"] == 1
        # 第二次失败 → 退避翻倍（间隔 60 → 120）
        _run_for("bad", True)
        assert sched.task_source_status[("demo", "bad")]["backoff"] == 2
        assert sched._source_timers[("demo", "bad")] - time.monotonic() > 100
        # 成功复位退避计数（任务首轮已落盘，重跑为跳过）
        _run_for("bad", False)
        final = sched.task_source_status[("demo", "bad")]
        assert "backoff" not in final and final["last_error"] == ""
        assert final["total"] == 1 and final["imported"] == 0 and final["skipped"] == 1
    print("⑦ 调度循环：到期同步、禁用/仅手动跳过、失败退避与成功复位 ✅")


# ---------- 8. Web 端点 ----------

def check_web_endpoints() -> None:
    from orcsy.web import AppState
    with tempfile.TemporaryDirectory() as td:
        path, cfg = _tmp_config(td)
        sched = Scheduler(cfg)
        state = AppState(cfg, sched)
        store = FakeStore()
        store.set("secret://p/demo/task_source/web-1", "pat-web")
        prev = secret_store._STORE
        secret_store._STORE = store
        try:
            src = normalize_task_sources(
                [_source("web", credential_ref="secret://p/demo/task_source/web-1",
                         pull={"interval_seconds": 60})])[0]
            tasks_dir = Path(td) / "tasks"
            project = ProjectConfig(name="demo", path=td, task_sources=[src])
            state.agents["demo"] = types.SimpleNamespace(
                project=project, tasks_dir=tasks_dir,
                log=types.SimpleNamespace(info=lambda *a, **k: None,
                                          warning=lambda *a, **k: None))
            _PROVIDER.tasks = [_task(1, "web"), _task(2, "web")]
            # 测试连接 / 选面板：草稿凭据
            r = state.task_sources_test({"project": "demo", "source": _source("web"),
                                         "credential": "draft-pat"})
            assert r["ok"] and "已连接" in r["message"]
            r = state.task_sources_scopes({"project": "demo", "source": _source("web")})
            assert [s["id"] for s in r["scopes"]] == ["p1", "p2"]
            # 预览不落盘
            r = state.task_sources_sync({"project": "demo", "source_id": "web", "preview": True})
            assert r["preview"] and r["total"] == 2 and not tasks_dir.exists()
            # 同步：凭据从 SecretStore 解析，落盘并回写状态
            r = state.task_sources_sync({"project": "demo", "source_id": "web",
                                        "item_ids": ["2"]})
            assert r["imported"] == 1 and (tasks_dir / "fake-web-2.md").is_file()
            assert sched.task_source_status[("demo", "web")]["imported"] == 1
            assert _PROVIDER.calls[-1][1] == "pat-web", "凭据经 SecretStore 解析"
            # 项目隔离 / 未配置 / 禁用
            for body, needle in (({"project": "ghost", "source_id": "web"}, "项目不存在"),
                                ({"project": "demo", "source_id": "nope"}, "未配置任务源")):
                try:
                    state.task_sources_sync(body)
                except ValueError as e:
                    assert needle in str(e)
                else:
                    raise AssertionError(f"应拒绝：{needle}")
            # 外发形态零明文：不出 credential_ref，只出已配置标记
            public = state._task_sources_public(project, "demo")[0]
            assert "credential_ref" not in public and public["credential_configured"] is True
            assert "pat-web" not in str(public) and public["sync"]["imported"] == 1
        finally:
            secret_store._STORE = prev
    print("⑧ Web 端点：测试/选面板/预览/同步/隔离/状态，外发零明文 ✅")


# ---------- 9. 项目保存路径：凭据入库与引用沿用 ----------

def check_project_save_credentials() -> None:
    from orcsy.web import AppState
    with tempfile.TemporaryDirectory() as td:
        _, cfg = _tmp_config(td)
        state = AppState(cfg, Scheduler(cfg))
        store = FakeStore()
        prev = secret_store._STORE
        secret_store._STORE = store
        try:
            base = {"id": "ado-main", "type": "fake_board",
                    "base_url": "https://board.example", "scope": {"project": "p1"}}
            # 新建：明文凭据只进 SecretStore，config 只留引用
            p = state._project_payload({"name": "demo", "path": td,
                                        "task_sources": [{**base, "credential": "pat-plain"}]})
            ref = p.task_sources[0]["credential_ref"]
            assert ref.startswith("secret://") and store.get(ref) == "pat-plain"
            assert "credential" not in p.task_sources[0], "明文不得进入配置"
            state.config.projects.append(p)
            # 再保存：前端未回传 credential / credential_ref → 沿用已保存引用
            p2 = state._project_payload({"name": "demo", "path": td, "task_sources": [base]},
                                        original_name="demo")
            assert p2.task_sources[0]["credential_ref"] == ref
            # 凭据轮换：引用不变、值更新
            p3 = state._project_payload(
                {"name": "demo", "path": td,
                 "task_sources": [{**base, "credential": "pat-rotated"}]}, original_name="demo")
            assert p3.task_sources[0]["credential_ref"] == ref
            assert store.get(ref) == "pat-rotated"
            # 显式 [] 保留为空列表；未回传该键 → 清空（与 repo 字段同语义）
            assert state._project_payload(
                {"name": "demo", "path": td, "task_sources": []},
                original_name="demo").task_sources == []
            assert state._project_payload(
                {"name": "demo", "path": td}, original_name="demo").task_sources is None
            # 非法来源在保存期即被拒
            for bad, needle in (({"base_url": "ftp://x"}, "http(s)"),
                                ({"scope": {}}, "scope 不能为空")):
                try:
                    state._project_payload({"name": "demo", "path": td,
                                            "task_sources": [{**base, **bad}]})
                except ValueError as e:
                    assert needle in str(e), e
                else:
                    raise AssertionError(f"保存期应拒绝：{needle}")
            # credential_ref 只能由系统生成：手填/指向别处秘密的引用被拒绝
            try:
                state._project_payload(
                    {"name": "demo", "path": td,
                     "task_sources": [{**base,
                                       "credential_ref": "secret://orcsy/project/other/llm-x"}]},
                    original_name="demo")
            except ValueError as e:
                assert "只能由系统生成" in str(e), e
            else:
                raise AssertionError("应拒绝手填 credential_ref")
        finally:
            secret_store._STORE = prev
    print("⑨ 项目保存：凭据入库/引用沿用/轮换/清空语义/非法拒绝 ✅")


def main() -> int:
    check_normalize()
    check_roundtrip()
    check_registry_and_endpoints()
    check_importer()
    check_credentials_and_token_migration()
    check_egress_derivation()
    check_scheduler_loop()
    check_web_endpoints()
    check_project_save_credentials()
    print("\n任务源内核（M2）全部自检通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
