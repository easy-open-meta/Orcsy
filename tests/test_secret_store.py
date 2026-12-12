"""SecretStore / api_key_ref 迁移回归。

覆盖：0600 文件后端、env 只读后端、keyring 失败降级、全局/审查/项目/
预设/小组成员的明文 Key 迁移、config.yaml 不落明文、ref 解析优先级。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orcsy.config import (
    LLMConfig,
    AgentProfileConfig,
    AppConfig,
    ProjectConfig,
    ProjectTeamConfig,
    ReviewConfig,
    TeamMemberConfig,
    load_config,
    resolve_llm,
    resolve_review_llm,
    save_config,
)
from orcsy.secret_store import (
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
    from orcsy.scheduler import Scheduler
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
    print("\nSecretStore 自检全部通过 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
