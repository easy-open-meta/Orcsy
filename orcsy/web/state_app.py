"""app 领域 AppState mixin（从 web_state.py 拆出，P1 巨石文件拆分）。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import (
    parse_qsl,
    urlencode,
    urlsplit,
    urlunsplit,
)

import orcsy.runtime.skills as skills_lib
import orcsy.updater as updater
import orcsy.web.settings_service as settings_service
from orcsy import __version__
from orcsy.runtime.skills import Skill
from orcsy.web.common import _secret_transaction, log


class WebStateAppMixin:
    """AppState 的 app 领域方法集；由 web_state.AppState 继承组合。"""

    def _set_update_state(self, state: dict) -> None:
        """记录更新状态机快照；带时间戳供超时自愈判断。"""
        self.update_state = {**state, "ts": time.time()}

    @staticmethod
    def _strip_url_token(url: str) -> str:
        """去掉下载地址里的 access_token 查询参数（H2 同类：令牌不随状态外发）。

        私有仓库的附件下载地址带 ?access_token=...（Gitee 仅支持查询串鉴权），
        内部状态保留原值供下载，但 /api/state 只返回脱敏后的地址。
        """
        if not url:
            return url
        parts = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if k.lower() != "access_token"]
        return urlunsplit(parts._replace(query=urlencode(query)))

    def _healed_update_state(self) -> dict:
        """读侧超时自愈：进行中状态超过 120 秒（如静默安装被外部打断、进程
        异常残留）时转为 error，避免看板按钮永久卡在「安装中」。
        附带安装日志尾部，静默失败可查；下载地址里的令牌脱敏后再外发。"""
        upd = dict(self.update_state)
        for key in ("download_url", "sha256_url"):
            if upd.get(key):
                upd[key] = self._strip_url_token(str(upd[key]))
        if upd.get("phase") in ("downloading", "applying", "restarting") \
                and time.time() - upd.get("ts", 0) > 120:
            tail = updater.read_install_log(self.install_log)[-800:]
            upd = {"phase": "error",
                   "message": "更新流程超时未完成——请重试，或使用设置页的手动导入安装包",
                   "install_log_tail": tail}
        return upd

    def _pop_update_result(self) -> dict | None:
        res, self.update_result = self.update_result, None
        return res

    def _consume_update_result(self) -> None:
        """启动时消费上次升级的结果标记（仅 Windows 安装版）。

        成功静默（不打开日志、不打扰）；失败如实弹出并自动打开安装日志文档。
        看护脚本可能在拉起新版后才补写结果，因此标记允许存在少量延迟。
        """
        if not updater.can_apply():
            return  # 源码/Docker 运行不参与换名安装，不消费标记
        intent = updater.read_update_intent()
        res = updater.read_update_result()
        updater.clear_update_result()  # 新鲜与否都消费掉：过期残留不弹窗也不再残留
        if res is None:
            if intent is not None:
                updater.clear_update_intent()  # 安装前中断/无结果：不猜测、不弹窗
            return
        if not updater.result_matches_intent(
                res, intent, Path(sys.executable).parent):
            # 没有本次 install intent、ID/安装目录不匹配的标记一律视为孤立文件
            #（测试残留、其它实例、手工粘贴），只清理不弹窗。
            updater.clear_update_intent()
            updater.append_install_log(
                self.install_log,
                "忽略孤立的升级结果标记（缺少匹配的 install intent）")
            return
        updater.clear_update_intent()
        if res.get("ok"):
            updater.append_install_log(self.install_log, "上次升级成功，新版本已启动")
            return
        reason = str(res.get("reason") or "unknown")
        msg = updater.result_message(reason)
        updater.append_install_log(self.install_log, f"上次升级未完成：{msg}")
        updater.open_install_log(self.install_log)  # 出错才自动打开日志文档
        self.update_result = {"ok": False, "message": msg}
        self._set_update_state({"phase": "error", "message": msg,
                                "install_log_tail":
                                    updater.read_install_log(self.install_log)})

    def update_check(self, data: dict) -> dict:
        """检查 Gitee / GitHub Release 是否有新版本；结果写入 update_state 供头部展示。"""
        self._set_update_state({"phase": "checking"})
        try:
            info = updater.check_update(
                {"repo": self.config.update.repo, "token": self.config.update.token,
                 "channel": self.config.update.channel},
                current_version=__version__)
        except updater.UpdateError as e:
            self._set_update_state({"phase": "error", "message": str(e)})
            raise ValueError(str(e)) from e
        phase = "available" if info["has_update"] else "latest"
        # 下载鉴权头随 token 现算（GitHub 私有仓库附件需 Bearer 头；Gitee 走
        # 查询串）不落 update_state：token 只留在本进程，不随 /api/state 外发
        self._download_auth = updater.download_auth_headers(
            info, self.config.update.token)
        self._set_update_state({"phase": phase, **info})
        log.info("检查更新（%s 通道）：当前 %s，最新 %s%s",
                 info.get("channel", self.config.update.channel), __version__,
                 info["latest"], "（可更新）" if info["has_update"] else "（已是最新）")
        return {"ok": True, "phase": phase, **info}

    def _reject_if_update_running(self) -> None:
        """防重入：更新周期进行中（下载/安装/重启，120 秒内）拒绝再次触发，
        避免重复点击反复重置状态时间戳、导致看板永久卡「安装中」。"""
        st = self.update_state
        if st.get("phase") in ("downloading", "applying", "restarting") \
                and time.time() - st.get("ts", 0) < 120:
            raise ValueError("已有一次更新正在进行（正在静默安装），请稍候再试；"
                             "若长时间未完成请刷新页面后重试")

    def _start_install_thread(self, package: Path) -> dict:
        """校验通过后启动后台安装线程并立即返回（可写目录零 UAC；系统目录提权兜底）。

        响应送达后线程开始安装：目录可写走换名落位；不可写（如 Program Files）
        走提权兜底——安装中会弹一次 UAC 授权窗口，message 里提前告知。
        成功则旧进程退出、看护拉起新版，前端遮罩等待 /api/state 回归后自动
        刷新。失败在线程里写日志、弹窗并自动打开安装日志（成功不打开）。
        """
        self._set_update_state({"phase": "applying", "asset_name": package.name,
                                "target_version":
                                    updater.detect_installer_version(package.name)})
        # 提前探测可写性只为提示语准确；实际分流在 run_local_install 里做
        elevated = not updater.is_writable(Path(sys.executable).parent)
        threading.Thread(target=self._install_worker, args=(package,),
                         daemon=True, name="update-install").start()
        log.info("Web 触发静默升级：更新包 %s（后台线程%s）", package.name,
                 "提权安装，将弹一次 UAC" if elevated else "换名落位，零 UAC")
        message = ("已开始安装：安装目录需要管理员权限，稍后将弹出一次 UAC 授权窗口，"
                   "请点「是」继续（取消则不更新，程序照常运行）" if elevated else
                   "已开始静默升级，应用将短暂离线并自动重启")
        return {"ok": True, "phase": "applying", "elevated": elevated,
                "target": updater.detect_installer_version(package.name),
                "message": message}

    def _install_worker(self, package: Path) -> None:
        """后台安装线程：换名落位 → 成功退出进程由看护重启；失败弹窗+开日志。"""
        try:
            updater.run_local_install(package, Path(sys.executable).parent,
                                      self.install_log)
        except updater.UpdateError as e:
            # 要求：错误绝不静默吞掉——写安装日志 + 自动打开日志 + 前端弹窗
            updater.append_install_log(self.install_log, f"静默升级失败：{e}")
            updater.open_install_log(self.install_log)  # 仅出错时打开
            self._cleanup_download_dir(package)  # 失败重试会重新下载，不留残包
            self._set_update_state({
                "phase": "error", "message": str(e),
                "install_log_tail": updater.read_install_log(self.install_log)})
            return
        except Exception as e:  # noqa: BLE001 — 非预期异常（如 NameError/编程错误）
            # 安装线程只捕获 UpdateError 时，任何其它异常都会无声杀死线程：
            # 无结果标记、无错误提示、主进程照常运行，前端挂单版本永不回归 →
            # 遮罩永久卡死。非预期异常一律如实落日志、写失败标记、翻 error 态。
            updater.append_install_log(
                self.install_log,
                f"静默升级出现非预期异常：{e}\n{traceback.format_exc()}")
            updater.write_update_result({"ok": False,
                                         "reason": "install-unexpected-error",
                                         "install_id": updater.active_install_id()})
            self._cleanup_download_dir(package)
            self._set_update_state({
                "phase": "error",
                "message": f"升级出现非预期异常：{e}（详情见配置目录 logs/install.log）",
                "install_log_tail": updater.read_install_log(self.install_log)})
            return
        self._set_update_state({"phase": "restarting", "asset_name": package.name})
        # 换名落位已完成：收尾后退出本进程，看护脚本等端口释放即拉起新版。
        # 不走 atexit：os._exit 前手动停调度/收子进程；托盘图标随进程消失。
        self._exit_for_restart()

    def _exit_for_restart(self) -> None:
        try:
            self.scheduler.stop()
        except Exception:  # noqa: BLE001 — 退出路径不因清理失败而留下活进程
            pass
        try:
            from orcsy.tools import kill_running_children

            kill_running_children()
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.3)  # 让在途 HTTP 响应发完
        os._exit(0)

    def update_apply(self, data: dict) -> dict:
        """应用更新（在线）：下载 check_update 确认的 zip 更新包后走本地安装引擎。

        成功返回 applying——下载完成即转后台安装线程，进程随后由看护重启。
        """
        self._reject_if_update_running()
        if not updater.can_apply():
            raise ValueError(updater.apply_gate_message())
        dl_url = self.update_state.get("download_url")
        if not dl_url:
            raise ValueError("请先检查更新（在线更新需要先确认可用的新版本）")
        dest: Path | None = None
        try:
            # 校验信息先取出再重置状态：_set_update_state 整体替换快照，
            # 若先置 downloading 会把 check_update 存的 sha256_url/value 清空，
            # 导致明明有校验文件却报「未提供 sha256 校验文件」（bug 修复）
            expected = str(self.update_state.get("sha256_value") or "")
            sha_url = str(self.update_state.get("sha256_url") or "")
            name = self.update_state.get("asset_name") or "orcsy-update-download.zip"
            self._set_update_state({"phase": "downloading", "percent": 0,
                                    "asset_name": name,
                                    "sha256_url": sha_url,
                                    "sha256_value": expected})
            # 下载落私有临时目录（mkdtemp 随机名 + 用户级 %TEMP% ACL）：替换
            # 共享目录固定文件名，消除可预测路径的本地 TOCTOU 窗口（M2）。
            # 成功路径进程直接退出没机会清，残留由开头的超龄清理兜底回收
            updater.prune_stale_download_dirs()
            dest = Path(tempfile.mkdtemp(prefix="orcsy-update-"))
            # 完整性校验（M2）：优先 API digest 字段给的哈希值；否则下载同名
            # .sha256 附件解析。两者皆无 = 无校验依据，拒绝在线更新——宁可这
            # 一版不能在线更新，不可无校验提权执行（手动导入不受影响）
            if not expected:
                if sha_url:
                    expected = updater.fetch_expected_sha256(sha_url, dest,
                                                             headers=self._download_auth)
            if not expected:
                raise updater.UpdateError(
                    "本次 Release 未提供 sha256 校验文件，在线更新已拒绝；"
                    "请用设置页「选择安装包」手动导入更新包，或联系发布方补齐"
                    ".sha256 校验文件。")
            path = updater.download_installer(
                dl_url, dest, progress_cb=lambda pct: self.update_state.update(
                    {"phase": "downloading", "percent": pct}),
                filename=name, expected_sha256=expected,
                headers=self._download_auth)
            return self._start_install_thread(path)
        except updater.UpdateError as e:
            if dest is not None:
                shutil.rmtree(dest, ignore_errors=True)  # 失败不残留半截包
            self._set_update_state({"phase": "error", "message": str(e)})
            raise ValueError(str(e)) from e

    @staticmethod
    def _cleanup_download_dir(package: Path) -> None:
        """清理在线更新下载的私有临时目录（orcsy-update- 前缀才动，手动导入不涉及）。"""
        try:
            parent = package.parent
            if parent.name.startswith("orcsy-update-"):
                shutil.rmtree(parent, ignore_errors=True)
        except OSError:
            pass

    def update_install(self, data: dict) -> dict:
        """手动导入本地 zip 更新包：校验后后台线程静默安装（零 UAC）。

        同版本覆盖、升/降级均允许（确认弹窗已展示版本对照）；装回当前程序
        所在目录。成功自动重启并刷新页面；出错写安装日志并自动打开日志文档。
        """
        self._reject_if_update_running()
        if not updater.can_apply():
            raise ValueError(updater.apply_gate_message())
        raw = str(data.get("path") or "").strip()
        if not raw:
            raise ValueError("请先选择更新包文件（orcsy-update-*.zip）")
        package = Path(raw)
        try:
            info = updater.validate_package(package)
        except updater.UpdateError as e:
            raise ValueError(str(e)) from e
        log.info("Web 手动导入更新包：%s（版本 %s，同/异版本均允许）",
                 package.name, info["version"] or "未知")
        return self._start_install_thread(package)

    def app_autostart_status(self) -> dict:
        from orcsy.app.autostart import is_enabled, is_supported

        return {"ok": True, "enabled": is_enabled(),
                "supported": is_supported()}

    def set_app_autostart(self, data: dict) -> dict:
        from orcsy.app.autostart import disable, enable, is_enabled, is_supported

        if not is_supported():
            raise ValueError("当前系统不支持开机自启动（仅 Windows 安装版支持）")
        want = bool(data.get("enabled"))
        changed = enable() if want else disable()
        log.info("Web 开机自启动 -> %s", "开" if want else "关")
        return {"ok": True, "enabled": is_enabled(), "supported": True,
                "message": "开机自启动已" + ("开启" if want else "关闭")
                if changed else "设置未变化"}

    def restart_app(self) -> dict:
        """手动重启程序（看板按钮/托盘菜单）：看护脚本等本进程退出后拉起新进程。

        仅 Windows 安装版支持（源码/Docker 由 updater.plan_restart 给出指引）。
        先置更新状态 restarting（让前端遮罩与「重启等待」探测复用自更新同一套
        UI 流程），再后台线程启动看护并退出本进程——启动看护必须在本进程退出前
        完成，而退出会打断 HTTP 响应，所以响应先行、线程收尾。
        """
        try:
            bat, _exe = updater.plan_restart()
        except updater.UpdateError as e:
            raise ValueError(str(e)) from e
        self._reject_if_update_running()
        log.info("Web 请求重启程序（看护脚本 %s）", bat.name)
        self._set_update_state({"phase": "restarting"})
        threading.Thread(target=self._restart_worker, args=(bat,),
                         daemon=True, name="app-restart").start()
        return {"ok": True, "phase": "restarting",
                "message": "正在重启，应用将短暂离线并在数秒后自动回来"}

    def _restart_worker(self, bat: Path) -> None:
        """后台重启线程：启动看护 → 收尾 → 立即退出本进程（看护拉起新进程）。"""
        try:
            updater.start_watchdog(bat)
        except Exception:  # noqa: BLE001 — 启动失败时如实报错，程序继续运行
            log.exception("重启看护脚本启动失败")
            self._set_update_state({"phase": "error",
                                    "message": "重启失败：看护脚本启动出错，程序未重启"})
            return
        self._exit_for_restart()

    def get_guide(self, data: dict) -> dict:
        project = str(data.get("project", "")).strip()
        agent = self.agents.get(project)
        if agent is None:
            raise ValueError(f"未知项目：{project}")
        guide_path = agent.project.path / agent.project.guide_file
        content = ""
        if guide_path.exists():
            try:
                content = guide_path.read_text(encoding="utf-8")
            except OSError as e:
                raise ValueError(f"读取指引失败：{e}")  # noqa: B904 — 消息直出，链路无需保留
        return {"ok": True, "project": project,
                "file": str(guide_path), "content": content}

    def save_guide(self, data: dict) -> dict:
        project = str(data.get("project", "")).strip()
        content = str(data.get("content", ""))
        agent = self.agents.get(project)
        if agent is None:
            raise ValueError(f"未知项目：{project}")
        if not content.strip():
            raise ValueError("指引内容不能为空")
        guide_path = agent.project.path / agent.project.guide_file
        try:
            guide_path.parent.mkdir(parents=True, exist_ok=True)  # 项目目录可能刚建
            guide_path.write_text(content, encoding="utf-8")
        except OSError as e:
            raise ValueError(f"保存指引失败：{e}")  # noqa: B904 — 消息直出，链路无需保留
        log.info("Web 更新 AGENT.md %s（%d 字符）", project, len(content))
        return {"ok": True, "file": str(guide_path)}

    @staticmethod
    def _skill_dict(s: Skill) -> dict:
        return {"name": s.name, "description": s.description, "scope": s.scope,
                "enabled": s.enabled, "path": str(s.path), "origin": s.origin,
                "error": s.error}

    def get_skill(self, params: dict) -> dict:
        """读取单个技能（编辑弹窗用：解析字段 + 正文全文）。"""
        name = str(params.get("name", "")).strip()
        d = skills_lib.skill_dir(self.skills_dir, name)
        s = skills_lib.parse_skill_dir(d)
        body = "" if s.error else skills_lib.read_skill_body(s.path)
        return {"ok": True, **self._skill_dict(s), "body": body}

    def save_skill(self, data: dict) -> dict:
        """新建或更新技能。original_name 存在表示更新（支持改名 = 目录改名）。"""
        name = str(data.get("name", "")).strip()
        original = str(data.get("original_name", "")).strip() or None
        description = str(data.get("description", "")).strip()
        scope = str(data.get("scope", "")).strip() or "global"
        enabled = bool(data.get("enabled", True))
        body = str(data.get("body", ""))

        if original is None:
            d = skills_lib.skill_dir(self.skills_dir, name)
            if d.exists():
                raise ValueError(f"技能名已存在：{name}")
            path = skills_lib.write_skill(self.skills_dir, name,
                                          description, scope, enabled, body)
            log.info("Web 新建技能 %s（%s）", name, path)
            return {"ok": True, "message": f"已新建技能 {name}"}

        d = skills_lib.skill_dir(self.skills_dir, original)
        if not d.is_dir():
            raise ValueError(f"技能不存在：{original}")
        if name != original:
            d = skills_lib.rename_skill_dir(self.skills_dir, original, name)
        skills_lib.update_skill(d, description, scope, enabled, body)
        log.info("Web 更新技能 %s", name)
        return {"ok": True, "message": f"已保存技能 {name}"}

    def remove_skills_api(self, data: dict) -> dict:
        """删除技能（支持批量）：清掉技能库中的副本。

        外部导入的技能原样本仍在各 AI 工具目录里，重新扫描即可找回；本程序
        新建的技能没有别处副本，删除后不可恢复（确认文案由前端按 origin 区分）。
        """
        names = data.get("names")
        if isinstance(names, str):
            names = [names]
        if not isinstance(names, list) or not [n for n in names if str(n).strip()]:
            raise ValueError("未选择要删除的技能")
        removed: list[str] = []
        skipped: list[dict] = []
        for raw in names[:100]:
            name = str(raw).strip()
            try:
                skills_lib.delete_skill(self.skills_dir, name)
                removed.append(name)
            except ValueError as e:
                skipped.append({"name": name, "reason": str(e)})
        if not removed and not skipped:
            raise ValueError("未选择要删除的技能")
        msg = f"已删除 {len(removed)} 个技能"
        if skipped:
            msg += f"，跳过 {len(skipped)} 个"
        log.info("Web 删除技能：%s", removed)
        return {"ok": True, "removed": removed, "skipped": skipped, "message": msg}

    def set_skill_enabled(self, data: dict) -> dict:
        name = str(data.get("name", "")).strip()
        enabled = bool(data.get("enabled", True))
        d = skills_lib.skill_dir(self.skills_dir, name)
        s = skills_lib.parse_skill_dir(d)
        if s.error:
            raise ValueError(f"技能文件解析失败：{s.error}")
        skills_lib.set_skill_meta(s.path, enabled=enabled)
        log.info("Web 技能 %s 启用 -> %s", name, enabled)
        return {"ok": True, "enabled": enabled}

    def import_skill_api(self, data: dict) -> dict:
        """从本地目录导入技能（目录选择器选定路径，整目录复制进技能库）。"""
        raw = str(data.get("path", "")).strip().strip('"')
        if not raw:
            raise ValueError("路径不能为空")
        s = skills_lib.import_skill(Path(raw).expanduser(), self.skills_dir)
        return {"ok": True, "skill": self._skill_dict(s),
                "message": f"已导入技能 {s.name}"}

    def scan_skill_sources(self) -> dict:
        """扫描常见 AI 工具的用户级技能目录（看板「扫描 AI 工具」弹窗）。

        同名技能跨来源只显示一次（共享去重集合）。
        """
        return {"ok": True, "sources": skills_lib.scan_sources(self.skills_dir)}

    def import_skills_batch(self, data: dict) -> dict:
        """批量导入扫描到的技能；同名已存在/无效的跳过并记录，不中断整批。"""
        paths = data.get("paths")
        if not isinstance(paths, list) or not [p for p in paths if str(p).strip()]:
            raise ValueError("未选择要导入的技能")
        imported: list[str] = []
        skipped: list[dict] = []
        for raw in paths[:50]:  # 单批上限保护
            src = Path(str(raw).strip().strip('"')).expanduser()
            try:
                s = skills_lib.import_skill(src, self.skills_dir)
                imported.append(s.name)
            except ValueError as e:
                skipped.append({"path": str(src), "reason": str(e)})
        if not imported and not skipped:
            raise ValueError("未选择要导入的技能")
        msg = f"已导入 {len(imported)} 个技能"
        if skipped:
            msg += f"，跳过 {len(skipped)} 个（已存在或无效）"
        log.info("Web 批量导入技能：导入 %s，跳过 %d 个", imported, len(skipped))
        return {"ok": True, "imported": imported, "skipped": skipped, "message": msg}

    def open_skill_folder(self, data: dict) -> dict:
        """用系统文件管理器打开技能目录（管理附属脚本/参考文件）。"""
        name = str(data.get("name", "")).strip()
        d = skills_lib.skill_dir(self.skills_dir, name)
        if not d.is_dir():
            raise ValueError(f"技能不存在：{name}")
        if sys.platform == "win32":
            os.startfile(d)  # noqa: S606 — 本机用户主动打开自己的技能目录
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            try:
                subprocess.Popen([opener, str(d)])
            except OSError as e:
                raise ValueError(
                    f"当前部署无法打开服务器上的文件夹（{opener} 不可用）。"
                    f"技能目录：{d}（可通过 SFTP 或云控制台文件管理器访问）") from e
        return {"ok": True, "path": str(d)}

    @_secret_transaction
    def save_settings(self, data: dict) -> dict:
        """分块保存全局设置（业务实现在 settings_service，校验顺序与消息逐字不变）。"""
        return settings_service.save_settings(self, data)
