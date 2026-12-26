"""CLI 配置发现与迁移：数据目录、候选路径、旧版配置迁移（从 orcsy/__main__.py 拆出）。"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from orcsy.cli.defaults import CONFIG_EXAMPLE


def default_data_dir() -> Path:
    """默认数据目录：config.yaml / skills/ / logs/ 的家。

    刻意避开「文档」目录——它常被 OneDrive 重定向，云端占位文件在 OneDrive
    未就绪时读不了（EINVAL，开机自启的托盘尤其容易撞上）。%APPDATA%（Roaming）
    是 Windows 应用数据的标准位置：本地实体、始终可写、不受 OneDrive 干扰。
    环境变量 ORCSY_DATA_DIR 可整体改址（测试 / 便携 / 自定义用法）。
    """
    override = os.environ.get("ORCSY_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "Orcsy"
        return Path.home() / "AppData" / "Roaming" / "Orcsy"
    return Path.home() / ".orcsy"
def _candidate_config_dirs() -> list[Path]:
    """配置可能出现的目录：默认数据目录 > 安装器旧约定（文档目录，兼容待迁移）等。"""
    dirs: list[Path] = [default_data_dir()]
    docs = Path(os.path.expandvars(r"%USERPROFILE%\Documents"))
    # OneDrive 可能重定向"文档"（如 Z:\OneDrive\文档），注册表读真身
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as k:
                raw, _ = winreg.QueryValueEx(k, "Personal")
                docs = Path(os.path.expandvars(raw))
        except OSError:
            pass
    dirs.append(docs / "Orcsy")
    # 改名前的旧数据目录：0.9.0 起启动时自动迁移到默认数据目录，这里兜底兜旧
    dirs.append(docs / "TaskArranger")
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).parent)
    return dirs
def _readable_config(cand: Path) -> bool:
    """候选配置是否为「当场可读」的普通文件（探针读 1 字节暴露 EINVAL）。"""
    if not cand.is_file():
        return False
    try:
        with cand.open("rb") as f:
            f.read(1)
        return True
    except OSError:
        return False
def _migrate_legacy_config() -> None:
    """把旧「文档」目录的配置一次性迁移到默认数据目录（仅冻结版触发）。

    0.8.x 及更早版本把配置放在 文档\\Orcsy（更早为 文档\\TaskArranger），而
    「文档」常被 OneDrive 重定向，云端占位文件会让开机自启读配置失败。这里把
    旧配置**复制**（不删原件，留作备份）到 %APPDATA%\\Orcsy，此后候选顺序保证
    默认数据目录优先。已迁移过 / 无旧配置时为无操作。
    """
    target_cfg = default_data_dir() / "config.yaml"
    if _readable_config(target_cfg):
        return
    legacy = [d / "config.yaml" for d in _candidate_config_dirs()
              if d != default_data_dir()]
    src = next((c for c in legacy if _readable_config(c)), None)
    if src is None:
        return
    try:
        default_data_dir().mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target_cfg)
        # 技能库与配置同目录存放（0.8.0 起），一并迁移
        src_skills, dst_skills = src.parent / "skills", default_data_dir() / "skills"
        if src_skills.is_dir() and not dst_skills.exists():
            shutil.copytree(src_skills, dst_skills)
    except OSError as e:
        # 迁移失败不阻断启动：find_config 仍会按候选顺序用旧位置
        print(f"提示：旧配置迁移到 {target_cfg} 失败（{e}），暂继续使用 {src}")
        return
    print(f"已把配置迁移到 {target_cfg}\n（原文件保留未动：{src}）")
def _ensure_default_config() -> Path | None:
    """在默认数据目录生成一份模板 config.yaml（0.9.1 起配置不再依赖安装器初始化）。

    仅当**所有候选都不存在**时调用——已有候选只是暂时读不了（OneDrive 占位等）
    时不生成，否则新生成的空配置会遮蔽用户真实配置。生成失败返回 None。
    """
    target = default_data_dir() / "config.yaml"
    if target.exists():
        return None  # 存在但读不了：不覆盖，走失败提示
    try:
        default_data_dir().mkdir(parents=True, exist_ok=True)
        target.write_text(CONFIG_EXAMPLE, encoding="utf-8")
    except OSError as e:
        print(f"自动生成默认配置失败（{e}）。")
        return None
    print(f"已自动生成默认配置：{target}\n"
          f"首次使用请在看板「项目与设置」页填写 llm.api_key 等接入信息。")
    return target.resolve()
def find_config(explicit: str | None) -> Path:
    """配置查找顺序：显式路径 > [开发模式 ./config.yaml > ./run/config.yaml]
    > %APPDATA%\\Orcsy > 文档\\Orcsy > 文档\\TaskArranger（旧） > exe 目录（frozen）。

    只认普通文件且要求当场可读：配置若躺在 OneDrive「文档」目录，开机自启的
    托盘常抢在 OneDrive 就绪之前，云端占位文件 exists() 为真但读取报 EINVAL——
    此时记下原因换下一个候选，而不是带着裸 OSError 崩掉。
    安装版（frozen）不按 CWD 找配置：托盘/快捷方式启动时 CWD 不可控（System32、
    安装目录等），误绑到无关 config.yaml 反而是坑；开发模式保留 CWD 候选。
    所有候选都不存在时，在默认数据目录自动生成模板配置（零配置开箱即用）。
    """
    if getattr(sys, "frozen", False) and not explicit:
        _migrate_legacy_config()  # 一次性把旧「文档」配置迁到 %APPDATA%（已迁移则无操作）
    if explicit:
        p = Path(explicit).resolve()
        if not p.is_file():
            print(f"配置文件不存在或不可读：{p}")
            raise SystemExit(1)
        return p
    candidates: list[Path] = []
    if not getattr(sys, "frozen", False):
        candidates += [Path("config.yaml"), Path("run/config.yaml")]
    candidates += [d / "config.yaml" for d in _candidate_config_dirs()]
    failures: list[str] = []
    any_file = False
    for cand in candidates:
        if not cand.is_file():
            continue
        any_file = True
        try:
            with cand.open("rb") as f:
                f.read(1)  # 探针读一字节：暴露 EINVAL / 触发 OneDrive 水合
        except OSError as e:
            failures.append(f"{cand}：{e}")
            continue
        return cand.resolve()
    if not any_file:
        created = _ensure_default_config()
        if created is not None:
            return created
    searched = "、".join(str(c) for c in candidates)
    print(f"未找到可读取的 config.yaml（已尝试：{searched}）。")
    for f in failures:
        print(f"  读取失败 —— {f}")
    if failures:
        print("若配置位于 OneDrive「文档」目录：请确认 OneDrive 正在运行且文件已下载到本地。")
    print(f"可运行 orcsy init 在 {default_data_dir()} 生成，或用 --config 指定路径；")
    print("推荐直接在看板「项目与设置」页可视化管理。")
    raise SystemExit(1)


__all__ = [
    "default_data_dir",
    "_candidate_config_dirs",
    "_readable_config",
    "_migrate_legacy_config",
    "_ensure_default_config",
    "find_config",
]
