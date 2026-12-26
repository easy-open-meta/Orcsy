"""SecretStore / api_key_ref 迁移回归。

覆盖：0600 文件后端、env 只读后端、keyring 失败降级、全局/审查/项目/
预设/小组成员的明文 Key 迁移、config.yaml 不落明文、ref 解析优先级；
keyring 条目按数据目录隔离（demo/测试实例覆盖不了正式实例的 Key）、旧版
全局条目的认领、引用悬空时的报错与「Key 可选」入口的降级启动。
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import (
    AgentProfileConfig,
    AppConfig,
    LLMConfig,
    ProjectConfig,
    ProjectTeamConfig,
    ReviewConfig,
    TeamMemberConfig,
    load_config,
    resolve_llm,
    resolve_review_llm,
    save_config,
)
from orcsy.security.secret_store import (
    LLM_SECRET_REF,
    SECRETS_FILENAME,
    SecretStore,
    SecretStoreError,
    configure_secret_store,
    get_secret_store,
    make_ref,
    migrate_config_secrets,
    prepare_llm_mapping,
)


def check_file_backend() -> None:
    td = Path(tempfile.mkdtemp(prefix="orcsy-secret-"))
    try:
        store = SecretStore(td, backend="file")
        assert store.get(LLM_SECRET_REF) is None
        store.set(LLM_SECRET_REF, "sk-file")
        assert store.get(LLM_SECRET_REF) == "sk-file"
        path = td / SECRETS_FILENAME
        assert path.is_file(), path
        if os.name != "nt":
            assert (path.stat().st_mode & 0o777) == 0o600, oct(path.stat().st_mode)
        status = store.status()
        assert status["backend"] == "file" and status["file_secret"] is True, status
        assert status["secure_backend"] is False
        store.delete(LLM_SECRET_REF)
        assert store.get(LLM_SECRET_REF) is None
        assert not path.exists(), "删除最后一个密钥后应移除文件"
    finally:
        import shutil
        shutil.rmtree(td, ignore_errors=True)
    print("ok: 0600 文件后端 CRUD/状态")


def check_keyring_fallback() -> None:
    import keyring
    td = Path(tempfile.mkdtemp(prefix="orcsy-secret-"))
    old_set, old_get = keyring.set_password, keyring.get_password

    def boom(*_a, **_k):
        raise RuntimeError("no secret service")

    keyring.set_password = boom
    keyring.get_password = boom
    try:
        store = SecretStore(td, backend="keyring")
        store.set(LLM_SECRET_REF, "sk-fallback")
        assert store.backend == "file", store.backend
        assert store.get(LLM_SECRET_REF) == "sk-fallback"
    finally:
        keyring.set_password = old_set
        keyring.get_password = old_get
        import shutil
        shutil.rmtree(td, ignore_errors=True)
    print("ok: keyring 不可用时降级 0600 文件")


def check_env_backend() -> None:
    td = Path(tempfile.mkdtemp(prefix="orcsy-secret-"))
    env_key = "ORCSY_SECRET_ORCSY_LLM_DEFAULT"
    old = os.environ.get(env_key)
    os.environ[env_key] = "sk-env"
    try:
        store = SecretStore(td, backend="env")
        assert store.get(LLM_SECRET_REF) == "sk-env"
        try:
            store.set(LLM_SECRET_REF, "sk-new")
            raise AssertionError("env 后端应拒绝写入")
        except SecretStoreError:
            pass
    finally:
        if old is None:
            os.environ.pop(env_key, None)
        else:
            os.environ[env_key] = old
        import shutil
        shutil.rmtree(td, ignore_errors=True)
    print("ok: env 后端只读")


def check_ref_precedence() -> None:
    td = Path(tempfile.mkdtemp(prefix="orcsy-secret-"))
    configure_secret_store(td)
    store = get_secret_store()
    assert store is not None
    try:
        proj_ref = make_ref("project", "demo", "llm")
        store.set(proj_ref, "sk-project")
        global_llm = LLMConfig(api_key="sk-global", model="global")
        eff = resolve_llm(global_llm, {"api_key_ref": proj_ref, "model": "proj"})
        assert eff.api_key == "sk-project", eff.api_key
        assert eff.api_key_ref == proj_ref
        assert eff.model == "proj"
        # 只给明文 api_key 时不继承全局 ref
        rev = resolve_review_llm(
            ReviewConfig(llm=LLMConfig(api_key_ref=LLM_SECRET_REF)),
            {"api_key": "sk-review", "model": "reviewer"})
        assert rev is not None and rev.api_key == "sk-review" and not rev.api_key_ref
    finally:
        configure_secret_store(Path(tempfile.mkdtemp(prefix="orcsy-secret-reset-")))
        import shutil
        shutil.rmtree(td, ignore_errors=True)
    print("ok: 项目 ref 不继承全局明文 Key")


def check_three_state_mapping() -> None:
    td = Path(tempfile.mkdtemp(prefix="orcsy-secret-"))
    store = SecretStore(td, backend="file")
    try:
        ref = make_ref("project", "demo", "llm")
        first = prepare_llm_mapping({"api_key": "sk-new", "model": "m"},
                                    ref, store=store)
        assert first == {"model": "m", "api_key_ref": ref}, first
        assert store.get(ref) == "sk-new"
        keep = prepare_llm_mapping({"model": "m2"}, ref,
                                   fallback={"api_key_ref": ref}, store=store)
        assert keep["api_key_ref"] == ref, keep
        clear = prepare_llm_mapping({"api_key": ""}, ref,
                                    fallback={"api_key_ref": ref}, store=store)
        assert "api_key_ref" not in clear and "api_key" not in clear, clear
    finally:
        import shutil
        shutil.rmtree(td, ignore_errors=True)
    print("ok: 看板三态映射（换新/保持/清除）")


def check_config_migration_roundtrip() -> None:
    td = Path(tempfile.mkdtemp(prefix="orcsy-secret-"))
    store = SecretStore(td, backend="file")
    configure_secret_store(td)
    cfg_path = td / "config.yaml"
    try:
        cfg = AppConfig(
            llm=LLMConfig(api_key="sk-global-plain", model="worker"),
            review=ReviewConfig(llm=LLMConfig(api_key="sk-review-plain",
                                              model="reviewer")))
        cfg.agent_profiles["pm"] = AgentProfileConfig(
            id="pm", name="PM", llm={"api_key": "sk-profile-plain", "model": "pm"})
        project = ProjectConfig(name="demo", path=td / "demo")
        project.llm = {"api_key": "sk-project-plain", "model": "proj"}
        project.review_llm = {"api_key": "sk-project-review", "model": "proj-review"}
        project.team = ProjectTeamConfig(members=[
            TeamMemberConfig(id="be", llm={"api_key": "sk-member-plain", "model": "be"}),
        ])
        cfg.projects = [project]
        cfg.source_path = cfg_path

        assert migrate_config_secrets(cfg, store=store)
        assert cfg.llm.api_key_ref == LLM_SECRET_REF
        assert cfg.review.llm is not None and cfg.review.llm.api_key_ref
        assert "api_key" not in project.llm and project.llm["api_key_ref"]
        assert "api_key" not in project.review_llm
        assert "api_key" not in cfg.agent_profiles["pm"].llm
        assert "api_key" not in project.team.members[0].llm

        save_config(cfg)
        text = cfg_path.read_text(encoding="utf-8")
        for plain in ("sk-global-plain", "sk-review-plain", "sk-profile-plain",
                      "sk-project-plain", "sk-project-review", "sk-member-plain"):
            assert plain not in text, f"config.yaml 仍含明文：{plain}"
        raw = yaml.safe_load(text)
        assert "api_key" not in raw["llm"] and raw["llm"]["api_key_ref"]
        assert raw["projects"][0]["llm"]["api_key_ref"]

        configure_secret_store(td)  # 模拟重启：重新从文件后端读
        cfg2 = load_config(cfg_path)
        assert cfg2.llm.api_key == "sk-global-plain"
        assert resolve_llm(cfg2.llm, cfg2.projects[0].llm).api_key == "sk-project-plain"
        assert resolve_llm(cfg2.llm, cfg2.agent_profiles["pm"].llm).api_key == "sk-profile-plain"
        assert resolve_llm(
            cfg2.llm, cfg2.projects[0].team.members[0].llm).api_key == "sk-member-plain"
        assert resolve_review_llm(
            cfg2.review, cfg2.projects[0].review_llm).api_key == "sk-project-review"
        assert (td / SECRETS_FILENAME).is_file()
        assert store.status()["file_secret"] is True
        # 二次启动：ref 已存在且 Key 是运行时解析值，不应再次迁移/重写配置
        assert migrate_config_secrets(cfg2) is False
    finally:
        import shutil
        shutil.rmtree(td, ignore_errors=True)
    print("ok: 全局/审查/项目/预设/成员迁移与重启解析")


def check_dashboard_save() -> None:
    from orcsy.config import UpdateConfig
    from orcsy.runtime.scheduler import Scheduler
    from orcsy.web import AppState

    td = Path(tempfile.mkdtemp(prefix="orcsy-secret-"))
    configure_secret_store(td)
    cfg_path = td / "config.yaml"
    try:
        initial = AppConfig(
            llm=LLMConfig(api_key="sk-dashboard-old", base_url="http://localhost:9", model="m1"),
            update=UpdateConfig(auto_check=False), source_path=cfg_path)
        save_config(initial)
        cfg = load_config(cfg_path)
        state = AppState(cfg, Scheduler(cfg))
        state.save_settings({"llm": {"api_key": "sk-dashboard-new",
                                       "base_url": "http://localhost:9", "model": "m2"}})
        text = cfg_path.read_text(encoding="utf-8")
        assert "sk-dashboard-new" not in text and "sk-dashboard-old" not in text, text
        raw = yaml.safe_load(text)
        assert raw["llm"]["api_key_ref"] and "api_key" not in raw["llm"], raw["llm"]
        configure_secret_store(td)
        reloaded = load_config(cfg_path)
        assert reloaded.llm.api_key == "sk-dashboard-new"
        assert reloaded.llm.model == "m2"
        # 同一次保存里更换 Key 但其他字段校验失败：配置与 SecretStore 都回滚
        try:
            state.save_settings({"llm": {
                "api_key": "sk-should-rollback", "base_url": "http://localhost:9",
                "model": "m3", "max_tokens": 999999}})
            raise AssertionError("非法 max_tokens 应拒绝")
        except ValueError:
            pass
        assert get_secret_store().get(LLM_SECRET_REF) == "sk-dashboard-new"
        assert state.config.llm.api_key == "sk-dashboard-new"
    finally:
        import shutil
        shutil.rmtree(td, ignore_errors=True)
    print("ok: 看板保存 Key 直接写 SecretStore")


def check_transaction_rollback() -> None:
    td = Path(tempfile.mkdtemp(prefix="orcsy-secret-"))
    store = SecretStore(td, backend="file")
    try:
        store.set(LLM_SECRET_REF, "sk-old")
        store.begin_transaction()
        store.set(LLM_SECRET_REF, "sk-new")
        store.delete(LLM_SECRET_REF)
        store.rollback_transaction()
        assert store.get(LLM_SECRET_REF) == "sk-old", store.get(LLM_SECRET_REF)
        store.begin_transaction()
        store.set(LLM_SECRET_REF, "sk-new")
        store.commit_transaction()
        assert store.get(LLM_SECRET_REF) == "sk-new"
    finally:
        import shutil
        shutil.rmtree(td, ignore_errors=True)
    print("ok: 保存失败回滚 SecretStore")


# ---- keyring 后端：条目按数据目录隔离 ----

SERVICE = "orcsy"
LEGACY_KEY = "orcsy/llm/default"  # 旧版本写入的全局条目名（不带作用域）


class _FakeKeyring:
    """内存 keyring：条目按 (service, username) 存放，是真实 OS 凭据库的替身。"""

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], str] = {}
        self.calls: list[str] = []
        self.fail_set = False

    def get_password(self, service: str, username: str) -> str | None:
        self.calls.append(f"get {username}")
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.calls.append(f"set {username}")
        if self.fail_set:
            raise RuntimeError("keyring busy")
        self.entries[(service, username)] = value

    def delete_password(self, service: str, username: str, text: str | None = None) -> None:
        self.calls.append(f"delete {username}")
        from keyring.errors import PasswordDeleteError
        if (service, username) not in self.entries:
            raise PasswordDeleteError()
        del self.entries[(service, username)]

    def usernames(self) -> set[str]:
        return {username for _, username in self.entries}


@contextlib.contextmanager
def fake_keyring(legacy: dict[str, str] | None = None) -> Iterator[_FakeKeyring]:
    """把 keyring 的三个入口换成内存实现；真实凭据库全程不被触碰。"""
    import keyring

    fake = _FakeKeyring()
    for username, value in (legacy or {}).items():
        fake.entries[(SERVICE, username)] = value
    saved = (keyring.get_password, keyring.set_password, keyring.delete_password)
    keyring.get_password = fake.get_password
    keyring.set_password = fake.set_password
    keyring.delete_password = fake.delete_password
    try:
        yield fake
    finally:
        keyring.get_password, keyring.set_password, keyring.delete_password = saved


@contextlib.contextmanager
def secret_backend(name: str) -> Iterator[None]:
    old = os.environ.get("ORCSY_SECRET_BACKEND")
    os.environ["ORCSY_SECRET_BACKEND"] = name
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("ORCSY_SECRET_BACKEND", None)
        else:
            os.environ["ORCSY_SECRET_BACKEND"] = old


@contextlib.contextmanager
def scratch_dir(prefix: str) -> Iterator[Path]:
    root = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check_keyring_isolated_per_data_dir() -> None:
    """复现原问题：demo/测试实例带着明文 Key 启动，覆盖了正式实例的 Key。"""
    with (scratch_dir("orcsy-secret-prod-") as prod,
          scratch_dir("orcsy-secret-demo-") as demo,
          fake_keyring() as kr):
        prod_store = SecretStore(prod, backend="keyring")
        prod_cfg = AppConfig(llm=LLMConfig(api_key="sk-real", model="m"))
        assert migrate_config_secrets(prod_cfg, store=prod_store)
        assert prod_store.get(LLM_SECRET_REF) == "sk-real"

        # README 的 5 分钟 demo：另一个数据目录 + 它自己的明文 Key
        demo_store = SecretStore(demo, backend="keyring")
        demo_cfg = AppConfig(llm=LLMConfig(api_key="sk-demo", model="m"))
        assert migrate_config_secrets(demo_cfg, store=demo_store)
        assert demo_store.get(LLM_SECRET_REF) == "sk-demo"
        assert prod_store.get(LLM_SECRET_REF) == "sk-real", "demo 实例覆盖了正式实例的 Key"

        # 把正式实例的 config.yaml 复制走再手改明文 Key：同样只写到自己目录
        copy_store = SecretStore(prod / "copy", backend="keyring")
        copy_cfg = AppConfig(llm=LLMConfig(api_key="sk-edited", api_key_ref=LLM_SECRET_REF,
                                           model="m"))
        assert migrate_config_secrets(copy_cfg, store=copy_store)
        assert prod_store.get(LLM_SECRET_REF) == "sk-real"
        assert copy_store.get(LLM_SECRET_REF) == "sk-edited"

        # 同名项目的预设/成员/仓库 token 引用只差一个固定哈希，同样被隔离
        token_ref = make_ref("project", "demo-calc", "repo")
        assert prod_store.get(token_ref) is None
        demo_store.set(token_ref, "ghp_demo")
        assert prod_store.get(token_ref) is None
        assert demo_store.get(token_ref) == "ghp_demo"

        assert kr.usernames() == {
            f"{LEGACY_KEY}@{prod_store.scope}", f"{LEGACY_KEY}@{demo_store.scope}",
            f"{LEGACY_KEY}@{copy_store.scope}",
            f"{token_ref[len('secret://'):]}@{demo_store.scope}"}, kr.usernames()
        assert LEGACY_KEY not in kr.usernames(), "不得再写入不带作用域的全局条目"
    print("ok: keyring 条目按数据目录隔离，demo/复制的配置覆盖不了正式实例的 Key")


def check_keyring_adopts_legacy_entry() -> None:
    """升级前写入的全局条目：第一个读到它的数据目录接管，其他数据目录读到「不存在」。"""
    with (scratch_dir("orcsy-secret-first-") as first,
          scratch_dir("orcsy-secret-second-") as second,
          fake_keyring({LEGACY_KEY: "sk-legacy"}) as kr):
        first_store = SecretStore(first, backend="keyring")
        assert first_store.get(LLM_SECRET_REF) == "sk-legacy", "升级后首个启动的实例应照常工作"
        assert kr.entries == {(SERVICE, f"{LEGACY_KEY}@{first_store.scope}"): "sk-legacy"}, kr.entries

        # 旧条目处理完后每个引用只探测一次：之后的读取不再多打一次 keyring
        kr.calls.clear()
        assert first_store.get(LLM_SECRET_REF) == "sk-legacy"
        assert kr.calls == [f"get {LEGACY_KEY}@{first_store.scope}"], kr.calls

        second_store = SecretStore(second, backend="keyring")
        assert second_store.get(LLM_SECRET_REF) is None, "另一个数据目录不得捡到旧 Key"
        assert first_store.get(LLM_SECRET_REF) == "sk-legacy"
        # 它重新填写一次之后各用各的
        second_store.set(LLM_SECRET_REF, "sk-second")
        assert second_store.get(LLM_SECRET_REF) == "sk-second"
        assert first_store.get(LLM_SECRET_REF) == "sk-legacy"
    print("ok: 旧版全局条目由首个启动的实例接管，其他数据目录需重新填写")


def check_keyring_adopt_failure_keeps_legacy() -> None:
    """接管时写不进作用域：已经读到的 Key 不能丢，旧条目原样留着下次重试。"""
    with scratch_dir("orcsy-secret-adopt-") as td, fake_keyring({LEGACY_KEY: "sk-legacy"}) as kr:
        store = SecretStore(td, backend="keyring")
        kr.fail_set = True
        try:
            assert store.get(LLM_SECRET_REF) == "sk-legacy"
            assert store.backend == "keyring"
            assert kr.entries == {(SERVICE, LEGACY_KEY): "sk-legacy"}, kr.entries
        finally:
            kr.fail_set = False
        assert store.get(LLM_SECRET_REF) == "sk-legacy"
        assert kr.entries == {(SERVICE, f"{LEGACY_KEY}@{store.scope}"): "sk-legacy"}, kr.entries
    print("ok: 接管旧条目失败时保留旧条目并在下次读取重试")


def check_keyring_delete_clears_both_entries() -> None:
    with scratch_dir("orcsy-secret-del-") as td, fake_keyring({LEGACY_KEY: "sk-legacy"}) as kr:
        store = SecretStore(td, backend="keyring")
        # 事务里的第一次写入会先记录旧值（顺带接管旧条目），回滚应还原成接管后的值
        store.begin_transaction()
        store.set(LLM_SECRET_REF, "sk-new")
        assert store.get(LLM_SECRET_REF) == "sk-new"
        store.rollback_transaction()
        assert store.get(LLM_SECRET_REF) == "sk-legacy"
        assert kr.entries == {(SERVICE, f"{LEGACY_KEY}@{store.scope}"): "sk-legacy"}, kr.entries

        store.delete(LLM_SECRET_REF)
        assert kr.entries == {}, "显式删除后作用域条目不得残留"

    with scratch_dir("orcsy-secret-del2-") as td, fake_keyring({LEGACY_KEY: "sk-legacy"}) as kr:
        # 告警密码、仓库 token 这类引用到用的时候才解析：还没读过就删，旧条目也得清掉，
        # 否则下次读取会把用户刚删掉的 Key 捡回来
        SecretStore(td, backend="keyring").delete(LLM_SECRET_REF)
        assert kr.entries == {}, kr.entries
        assert SecretStore(td, backend="keyring").get(LLM_SECRET_REF) is None, "删掉的 Key 被旧条目复活"
    print("ok: keyring 后端的事务回滚与显式删除（作用域条目 + 旧版全局条目）")


def check_scope_follows_data_dir_spelling() -> None:
    with scratch_dir("orcsy-secret-scope-") as td:
        expected = SecretStore(td, backend="file").scope
        spellings = [Path(td.as_posix()), Path(str(td) + os.sep)]
        if os.path.splitdrive(td)[0].lower() == os.path.splitdrive(os.getcwd())[0].lower():
            spellings.append(Path(os.path.relpath(td)))
        if os.name == "nt":  # Windows 路径不区分大小写；POSIX 上改大小写就是另一个目录
            spellings.append(Path(str(td).upper()))
        for spelling in spellings:
            assert SecretStore(spelling, backend="file").scope == expected, spelling
        assert SecretStore(td / "demo-run", backend="file").scope != expected
        assert SecretStore(td, backend="file").status()["scope"] == expected
    print("ok: 数据目录作用域对同一目录的不同写法稳定")


def check_dangling_ref_in_key_optional_mode() -> None:
    """引用在当前凭据库里不存在：没接管到旧条目的实例、移动/复制来的配置。"""
    with (scratch_dir("orcsy-secret-dangling-") as td,
          fake_keyring() as kr, secret_backend("keyring")):
        try:
            cfg_path = td / "config.yaml"
            save_config(AppConfig(llm=LLMConfig(api_key_ref=LLM_SECRET_REF, model="m"),
                                  source_path=cfg_path))
            try:
                load_config(cfg_path)
                raise AssertionError("调度/校验入口：引用解析失败必须报错")
            except SecretStoreError as e:
                assert "按数据目录隔离" in str(e) and "重新填写" in str(e), e

            # 看板/备份/重置密码（Key 可选）：按「尚未配置」启动，ref 原样留在配置里
            cfg = load_config(cfg_path, require_api_key=False)
            assert cfg.llm.api_key == "" and cfg.llm.api_key_ref == LLM_SECRET_REF
            save_config(cfg)
            raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
            assert raw["llm"]["api_key_ref"] == LLM_SECRET_REF, raw["llm"]
            assert "api_key" not in raw["llm"], raw["llm"]

            # 看板里重新填写：写进本数据目录的作用域，之后严格入口也恢复
            store = get_secret_store()
            assert store is not None and store.backend == "keyring", store
            prepare_llm_mapping({"api_key": "sk-reentered", "model": "m2"}, LLM_SECRET_REF,
                                fallback={"api_key_ref": LLM_SECRET_REF}, store=store)
            assert load_config(cfg_path).llm.api_key == "sk-reentered"
            assert kr.usernames() == {f"{LEGACY_KEY}@{store.scope}"}, kr.usernames()
        finally:
            configure_secret_store(Path(tempfile.mkdtemp(prefix="orcsy-secret-reset-")))
    print("ok: 悬空引用——调度/校验明确报错，看板等 Key 可选入口按「尚未配置」启动")


def check_temp_dir_stays_out_of_keyring() -> None:
    """临时目录下的数据目录是一次性的（测试/e2e/demo）：auto 不探测 keyring，直接用 0600 文件。

    回归背景：tests/test_single_instance_shutdown.py 用明文 api_key 起 `orcsy web`，开发机上
    auto 探测到 keyring，启动迁移把假 Key 写进了真实凭据库。
    """
    with scratch_dir("orcsy-secret-ephemeral-") as td, \
            fake_keyring() as kr, secret_backend("auto"):
        # scratch_dir 就在系统临时目录下
        store = SecretStore(td)
        assert store.backend == "file", store.backend
        store.set(LLM_SECRET_REF, "sk-ephemeral")
        assert store.get(LLM_SECRET_REF) == "sk-ephemeral"
        assert (td / SECRETS_FILENAME).is_file()
        assert kr.calls == [] and kr.entries == {}, "临时目录的数据目录不得触碰 keyring"
        # 显式指定后端仍然优先于这条规则
        assert SecretStore(td, backend="keyring").backend == "keyring"
    print("ok: 临时目录下的数据目录不进 OS 凭据库（测试/e2e/demo 不再写真实凭据库）")


def main() -> int:
    _stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(_stdout_reconfigure):
        _stdout_reconfigure(encoding="utf-8", errors="replace")
    # 测试固定文件后端：避免开发机的真实 OS 凭据库被写入/读取
    os.environ["ORCSY_SECRET_BACKEND"] = "file"
    check_file_backend()
    check_keyring_fallback()
    check_env_backend()
    check_ref_precedence()
    check_three_state_mapping()
    check_config_migration_roundtrip()
    check_dashboard_save()
    check_transaction_rollback()
    check_keyring_isolated_per_data_dir()
    check_keyring_adopts_legacy_entry()
    check_keyring_adopt_failure_keeps_legacy()
    check_keyring_delete_clears_both_entries()
    check_scope_follows_data_dir_spelling()
    check_dangling_ref_in_key_optional_mode()
    check_temp_dir_stays_out_of_keyring()
    print("\nSecretStore 自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
