"""SecretStore：把 LLM/审查密钥从 config.yaml 移到 OS 凭据库。

后端优先级：

1. Windows Credential Manager / macOS Keychain / Linux Secret Service（keyring）
2. 显式环境变量（ORCSY_SECRET_BACKEND=env）
3. 0600 文件 `<data_dir>/secrets.json`（headless/Docker 降级，明确告警）

keyring 后端按 OS 用户全局存放，所以条目名带数据目录作用域：同一用户下的不同数据
目录（正式实例、demo、测试实例）各存各的 Key，互不可见也互不覆盖。

`auto` 探测在数据目录位于系统临时目录下时直接选 0600 文件：测试、e2e、一次性 demo
不进 OS 凭据库（显式 ORCSY_SECRET_BACKEND 仍然优先）。

这只解决“Key 不以明文写 config.yaml / 备份”的静态泄露问题；不替代 Runner：
同一 OS 用户的命令执行仍可调用凭据库或读取文件。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from orcsy.runtime.logging_setup import get_logger

log = get_logger("secret_store")

REF_PREFIX = "secret://"
LLM_SECRET_REF = "secret://orcsy/llm/default"
REVIEW_SECRET_REF = "secret://orcsy/review/default"
# 外部告警通道的凭据（SMTP 密码 / Webhook HMAC 密钥）
ALERT_SMTP_SECRET_REF = "secret://orcsy/alerts/smtp"
ALERT_WEBHOOK_SECRET_REF = "secret://orcsy/alerts/webhook"
SECRETS_FILENAME = "secrets.json"
# keyring 条目 = (service, username)。username 是 `<ref 键>@<数据目录作用域>`；
# 不带作用域的 `<ref 键>` 是旧版本写入的全局条目：只在读取时认领，不再写入。
_SERVICE = "orcsy"
_ISOLATION_HINT = (
    "凭据库条目按数据目录隔离，不随 config.yaml 走：从别处复制/移动来的配置、"
    "或换机恢复后，需重新填写 Key（看板「设置」，或把 config.yaml 里的 api_key_ref 换回 api_key）")


class SecretStoreError(ValueError):
    pass


def _key(ref: str) -> str:
    raw = str(ref or "").strip()
    if raw.startswith(REF_PREFIX):
        raw = raw[len(REF_PREFIX):]
    if not raw or "/" not in raw:
        raise SecretStoreError(f"非法 secret ref：{ref!r}")
    return raw


def make_ref(scope: str, *parts: str) -> str:
    """Build a stable, human-readable ref for an override slot."""
    raw = "/".join(str(p or "") for p in parts)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]
    head = str(parts[0] if parts else scope)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", head).strip("-")[:40] or "item"
    return f"{REF_PREFIX}orcsy/{scope}/{safe}-{digest}"


def _scope_for(data_dir: Path) -> str:
    """数据目录的稳定短标识，用作 keyring 条目的作用域。

    解析符号链接并统一大小写：同一个目录的不同写法（盘符大小写、正反斜杠、
    相对路径）必须落到同一作用域，否则重启后读不到自己的 Key。
    """
    try:
        resolved = data_dir.resolve()
    except OSError:
        resolved = data_dir
    return hashlib.sha256(os.path.normcase(str(resolved)).encode("utf-8")).hexdigest()[:12]


def _is_ephemeral(data_dir: Path) -> bool:
    """数据目录在系统临时目录下：测试、e2e、一次性 demo 都落在这样的目录里。"""
    try:
        return data_dir.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    except OSError:
        return False


def missing_ref_message(ref: str, store: SecretStore, kind: str = "凭据引用") -> str:
    """引用在凭据库里解析不到时的报错文案；keyring 后端附上按数据目录隔离的说明。"""
    msg = f"{kind} {ref} 在 {store.backend} 中不存在"
    if store.backend == "keyring":
        msg += f"。{_ISOLATION_HINT}"
    return msg


class SecretStore:
    """Small keyring + 0600-file fallback store.

    The file backend is a deliberate headless fallback, not encryption: it keeps
    the key out of `config.yaml`/backups and relies on 0600 permissions.
    """

    def __init__(self, data_dir: Path | str,
                 backend: str | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / SECRETS_FILENAME
        self.scope = _scope_for(self.data_dir)
        # 已查过旧版全局条目的 ref 键：每个键只探测一次，免得每次读取多打一次 keyring
        self._legacy_probed: set[str] = set()
        self.backend = (backend or os.environ.get("ORCSY_SECRET_BACKEND", "auto")).strip().lower()
        self._file: dict[str, str] = self._load_file()
        self._tx_local = threading.local()
        if self.backend == "auto":
            self.backend = self._detect_backend()

    def _detect_backend(self) -> str:
        # 临时目录下的数据目录是一次性的：不进 OS 凭据库。否则开发机上每跑一次测试都往
        # 真实凭据库写一批假 Key；用随目录一起清理的 0600 文件就够
        if _is_ephemeral(self.data_dir):
            return "file"
        try:
            import keyring
            kr = keyring.get_keyring()
            module = type(kr).__module__
            if "fail" in module.lower() or "null" in module.lower():
                return "file"
            return "keyring"
        except Exception:  # noqa: BLE001
            return "file"

    def _load_file(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items() if str(v)}

    def _save_file(self) -> None:
        if not self._file:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            fd, raw_path = tempfile.mkstemp(
                prefix=".secrets-", suffix=".tmp", dir=self.data_dir)
            tmp_path = Path(raw_path)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._file, fh, ensure_ascii=False, indent=2)
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
            os.replace(tmp_path, self.path)
        except OSError as e:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise SecretStoreError(f"凭据文件写入失败：{e}") from e

    def get(self, ref: str) -> str | None:
        key = _key(ref)
        if self.backend == "env":
            env_key = "ORCSY_SECRET_" + key.replace("/", "_").replace("-", "_").upper()
            return os.environ.get(env_key) or None
        if self.backend == "keyring":
            try:
                value = self._keyring_get(key)
                if value:
                    return value
            except Exception as e:  # noqa: BLE001 — headless Secret Service
                log.warning("keyring 读取失败，回退 0600 文件：%s", e)
                self.backend = "file"
        return self._file.get(key)

    def _scoped(self, key: str) -> str:
        return f"{key}@{self.scope}"

    def _keyring_get(self, key: str) -> str | None:
        """读本数据目录的条目；没有时认领一次旧版本写入的全局条目。

        旧条目不区分数据目录，升级前同一 OS 用户下的多个实例共用一份。第一个读到
        它的实例把它搬进自己的作用域并删掉旧条目：之后别的数据目录读到的是「不存在」
        （明确报错、重新填写），而不是一份可能早已轮换的旧 Key。
        """
        import keyring
        value = keyring.get_password(_SERVICE, self._scoped(key))
        if value or key in self._legacy_probed:
            return value
        legacy = keyring.get_password(_SERVICE, key)
        if not legacy:
            self._legacy_probed.add(key)
            return None
        try:
            keyring.set_password(_SERVICE, self._scoped(key), legacy)
        except Exception as e:  # noqa: BLE001
            # 已经读到的 Key 不能因为搬不动而丢：照旧返回旧条目，且不记入「已探测」，
            # 下次读取重试接管
            log.warning("旧版全局凭据条目接管失败，下次读取重试：%s", e)
            return legacy
        self._legacy_probed.add(key)
        try:
            keyring.delete_password(_SERVICE, key)
        except keyring.errors.PasswordDeleteError:  # pyright: ignore[reportAttributeAccessIssue] — keyring 运行时暴露 errors 子模块，类型桩未声明
            pass  # 同时启动的另一个实例刚接管过，两边各持一份作用域副本
        except Exception as e:  # noqa: BLE001
            log.warning("旧版全局凭据条目删除失败，可在系统凭据管理器中手动删除：%s", e)
        log.info("凭据条目已从旧版全局条目接管到数据目录 %s（作用域 %s）",
                 self.data_dir, self.scope)
        return legacy

    @property
    def _tx(self) -> list[tuple[str, bool, str]] | None:
        return getattr(self._tx_local, "records", None)

    def _set_tx(self, value: list[tuple[str, bool, str]] | None) -> None:
        self._tx_local.records = value

    def begin_transaction(self) -> None:
        """Start recording old secrets so a rejected dashboard save can roll back."""
        self._set_tx([])

    def commit_transaction(self) -> None:
        self._set_tx(None)

    def rollback_transaction(self) -> None:
        tx = self._tx
        self._set_tx(None)
        if not tx:
            return
        for key, existed, old in reversed(tx):
            try:
                if existed:
                    self._set_key(key, old)
                else:
                    self._delete_key(key)
            except Exception as e:  # noqa: BLE001 — 回滚尽力而为
                log.warning("凭据回滚失败 %s：%s", key, e)

    def _record(self, key: str) -> None:
        tx = self._tx
        if tx is None:
            return
        old = self.get(f"{REF_PREFIX}{key}")
        tx.append((key, old is not None, old or ""))

    def set(self, ref: str, value: str) -> None:
        key = _key(ref)
        value = str(value or "")
        if not value:
            self.delete(ref)
            return
        self._record(key)
        self._set_key(key, value)

    def _set_key(self, key: str, value: str) -> None:
        if self.backend == "env":
            raise SecretStoreError(
                "env 后端只读，不能写入凭据；请直接设置 ORCSY_SECRET_* 环境变量")
        if self.backend == "keyring":
            try:
                import keyring
                # 只写本数据目录的条目：另一个数据目录（demo/测试实例）拿着明文 Key
                # 启动时，迁移写的是它自己的作用域，碰不到正式实例的 Key
                keyring.set_password(_SERVICE, self._scoped(key), value)
                # keyring 成功后清掉历史文件副本，避免回退时读到旧值
                if key in self._file:
                    self._file.pop(key, None)
                    self._save_file()
                return
            except Exception as e:  # noqa: BLE001
                log.warning("keyring 写入失败，回退 0600 文件：%s", e)
                self.backend = "file"
        self._file[key] = value
        self._save_file()

    def delete(self, ref: str) -> None:
        key = _key(ref)
        self._record(key)
        self._delete_key(key)

    def _delete_key(self, key: str) -> None:
        if self.backend == "keyring":
            import keyring
            # 作用域条目和旧版全局条目一起删：只删前者的话，下次读取会把还没认领的
            # 旧条目捡回来，用户刚清掉的 Key 又「复活」
            for username in (self._scoped(key), key):
                try:
                    keyring.delete_password(_SERVICE, username)
                except Exception:  # noqa: BLE001
                    pass
        if key in self._file:
            self._file.pop(key, None)
            self._save_file()

    def status(self) -> dict:
        mode = ""
        try:
            mode = oct(self.path.stat().st_mode & 0o777)
        except OSError:
            pass
        return {
            "backend": self.backend,
            "scope": self.scope,
            "file": str(self.path),
            "file_secret": self.path.exists(),
            "file_mode": mode,
            "secure_backend": self.backend == "keyring",
            "read_only": self.backend == "env",
        }


_STORE: SecretStore | None = None
_FILE_WARNED = False


def configure_secret_store(data_dir: Path | str | None = None) -> SecretStore | None:
    global _STORE, _FILE_WARNED
    if data_dir is None:
        return _STORE
    _STORE = SecretStore(data_dir)
    if _STORE.backend == "file" and not _FILE_WARNED:
        _FILE_WARNED = True
        msg = (f"SecretStore 使用 0600 文件降级（{_STORE.path}）：Key 不写入 config.yaml，"
               "但不防同一 OS 用户进程读取")
        log.warning(msg)
        # load_config 可能早于 setup_logging：同时打到 stderr，保证容器/CLI 可见
        print("警告：" + msg, file=sys.stderr)
    return _STORE


def get_secret_store() -> SecretStore | None:
    return _STORE


def resolve_llm_secret(llm: Any, store: SecretStore | None = None) -> Any:
    """Resolve llm.api_key_ref into llm.api_key in memory."""
    if llm is None:
        return llm
    ref = str(getattr(llm, "api_key_ref", "") or "").strip()
    if not ref or getattr(llm, "api_key", ""):
        return llm
    store = store or get_secret_store()
    if store is None:
        raise SecretStoreError(f"密钥引用 {ref} 无法解析：SecretStore 未初始化")
    value = store.get(ref)
    if not value:
        raise SecretStoreError(missing_ref_message(ref, store, "密钥引用"))
    llm.api_key = value
    # 标记来源：启动迁移不能把「从 ref 解析出来的运行时 Key」误判为 config 明文
    llm._api_key_from_ref = True
    return llm


def migrate_llm_secret(llm: Any, ref: str,
                       store: SecretStore | None = None) -> bool:
    """Move an in-memory plaintext key into SecretStore; return changed."""
    if llm is None:
        return False
    store = store or get_secret_store()
    if store is None:
        return False
    current_ref = str(getattr(llm, "api_key_ref", "") or "").strip()
    key = str(getattr(llm, "api_key", "") or "").strip()
    if current_ref:
        # 新格式里若同时残留 config 明文，以明文为当前值写回 ref；
        # 但 resolve_llm_secret 解析出来的运行时 Key 不算明文，避免每次启动重写。
        if key and not getattr(llm, "_api_key_from_ref", False):
            store.set(current_ref, key)
            llm._api_key_from_ref = True
            return True
        return False
    if not key:
        return False
    store.set(ref, key)
    llm.api_key_ref = ref
    llm._api_key_from_ref = True
    return True


def resolve_repo_token(repo: dict[str, Any] | None,
                       store: SecretStore | None = None) -> dict[str, Any] | None:
    """返回带明文 token 的仓库绑定**副本**（token_ref 运行时解析，不回写配置字典）。

    没有 token_ref 或已有明文 token 时原样返回；引用无法解析时抛 SecretStoreError，
    由 Issues 同步的调用方转成用户可读错误。
    """
    if not isinstance(repo, dict):
        return repo
    ref = str(repo.get("token_ref") or "").strip()
    if not ref or repo.get("token"):
        return repo
    store = store or get_secret_store()
    if store is None:
        raise SecretStoreError(f"凭据引用 {ref} 无法解析：SecretStore 未初始化")
    value = store.get(ref)
    if not value:
        raise SecretStoreError(missing_ref_message(ref, store))
    return {**repo, "token": value}


def migrate_repo_token(project: Any, store: SecretStore | None = None) -> bool:
    """项目 repo 的明文 token → SecretStore 引用（task_sources 决策 4 的顺带迁移）。

    已有 token_ref 但残留明文（手改配置）时以明文为当前值写回引用；两种情况都清掉
    明文键，config.yaml 只留引用。返回是否发生变更。
    """
    repo = getattr(project, "repo", None)
    if not isinstance(repo, dict):
        return False
    store = store or get_secret_store()
    if store is None:
        return False
    token = str(repo.get("token") or "").strip()
    if not token:
        return False
    ref = str(repo.get("token_ref") or "").strip()
    if ref:
        store.set(ref, token)
    else:
        ref = make_ref("project", project.name, "repo")
        store.set(ref, token)
        repo["token_ref"] = ref
    repo.pop("token", None)
    return True


def migrate_llm_mapping(data: dict[str, Any] | None, ref: str,
                        store: SecretStore | None = None) -> bool:
    """Migrate a raw override dict (``api_key``) to a ref; return changed."""
    if not isinstance(data, dict):
        return False
    store = store or get_secret_store()
    if store is None:
        return False
    current_ref = str(data.get("api_key_ref") or "").strip()
    key = str(data.get("api_key") or "").strip()
    if current_ref:
        if key:
            store.set(current_ref, key)
            data.pop("api_key", None)
            return True
        return False
    if not key:
        return False
    store.set(ref, key)
    data.pop("api_key", None)
    data["api_key_ref"] = ref
    return True


def prepare_llm_mapping(data: dict[str, Any], ref: str,
                        fallback: dict[str, Any] | None = None,
                        store: SecretStore | None = None) -> dict[str, Any]:
    """Normalize a dashboard override dict before validation/persisting.

    Three-state semantics (same as the existing UI contract):

    - ``api_key`` 缺失：保持 fallback 的 ref/key；
    - ``api_key`` 为空串：清除密钥；
    - ``api_key`` 非空：写入 SecretStore，只保留 ref。
    """
    out = dict(data)
    store = store or get_secret_store()
    old_ref = str((fallback or {}).get("api_key_ref") or "").strip()
    if "api_key" in out:
        entered = str(out.pop("api_key") or "").strip()
        if entered:
            target = str(out.get("api_key_ref") or "").strip() or ref
            if store is not None:
                store.set(target, entered)
                if old_ref and old_ref != target:
                    store.delete(old_ref)
                out["api_key_ref"] = target
            else:
                # 兼容未初始化 SecretStore 的嵌入式/测试调用：退回旧行为。
                out.pop("api_key_ref", None)
                out["api_key"] = entered
        else:
            for stale in {old_ref, str(out.get("api_key_ref") or "").strip()}:
                if stale and store is not None:
                    store.delete(stale)
            out.pop("api_key_ref", None)
        return out
    if "api_key_ref" in out:
        if not str(out.get("api_key_ref") or "").strip():
            out.pop("api_key_ref", None)
        return out
    if fallback:
        old_ref = str(fallback.get("api_key_ref") or "").strip()
        old_key = str(fallback.get("api_key") or "").strip()
        if old_ref:
            out["api_key_ref"] = old_ref
        elif old_key:
            if store is not None:
                store.set(ref, old_key)
                out["api_key_ref"] = ref
            else:
                out["api_key"] = old_key
    return out


def _resolve_or_none(fn: Any) -> bool:
    try:
        return bool(fn())
    except SecretStoreError as e:
        log.warning("凭据迁移跳过：%s", e)
        return False


def migrate_config_secrets(cfg: Any, store: SecretStore | None = None) -> bool:
    """Migrate global/review/project/profile/team plaintext keys; return changed."""
    store = store or get_secret_store()
    if store is None or store.backend == "env":
        return False
    changed = _resolve_or_none(lambda: migrate_llm_secret(
        getattr(cfg, "llm", None), LLM_SECRET_REF, store))
    review = getattr(cfg, "review", None)
    if review is not None and getattr(review, "llm", None) is not None:
        changed = _resolve_or_none(lambda: migrate_llm_secret(
            review.llm, REVIEW_SECRET_REF, store)) or changed

    for pid, prof in (getattr(cfg, "agent_profiles", {}) or {}).items():
        changed = _resolve_or_none(lambda p=prof, i=pid: migrate_llm_mapping(
            getattr(p, "llm", None), make_ref("profile", i, "llm"), store)) or changed

    for project in (getattr(cfg, "projects", []) or []):
        name = project.name
        changed = _resolve_or_none(lambda p=project, n=name: migrate_llm_mapping(
            p.llm, make_ref("project", n, "llm"), store)) or changed
        changed = _resolve_or_none(lambda p=project, n=name: migrate_llm_mapping(
            p.review_llm, make_ref("project", n, "review"), store)) or changed
        team = getattr(project, "team", None)
        for member in (getattr(team, "members", []) or []):
            changed = _resolve_or_none(
                lambda p=project, m=member, n=name: migrate_llm_mapping(
                    m.llm, make_ref("project", n, "member", m.id, "llm"), store)
            ) or changed
        # repo 明文 token 顺带迁移（2026-12-15 拍板）：config.yaml 只留 token_ref
        changed = _resolve_or_none(lambda p=project: migrate_repo_token(p, store)) or changed
    if changed:
        log.info("已将明文 LLM/审查密钥迁移到 SecretStore")
    return changed


def redact_ref(ref: str) -> str:
    raw = str(ref or "")
    return raw if raw.startswith(REF_PREFIX) else "secret://***"
