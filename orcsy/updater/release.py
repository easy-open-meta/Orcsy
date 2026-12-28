"""自更新发布解析：版本比较、发布/资产选择、check/download、SHA256 校验（从 orcsy/updater.py 拆出）。"""

from __future__ import annotations

import hashlib
import hmac
import platform
import re
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from orcsy import USER_AGENT
from orcsy.integrations.issues import detect_repo
from orcsy.security.egress import EgressDenied, allow_runtime_host
from orcsy.security.egress import check as egress_check


class UpdateError(Exception):
    """自更新失败的领域错误（Web 层直接转 400 提示）。"""
def parse_version(text: str) -> tuple[int, ...]:
    """把 'V0.13.0' / '0.13' / 'v0.14.0.1' 解析为可比较的整数元组。

    非数字段丢弃；没有任何数字段时返回空元组（调用方视为未知版本，不比较）。
    """
    parts = []
    for seg in re.split(r"[.\-+ ]+", (text or "").strip().lstrip("Vv")):
        if seg.isdigit():
            parts.append(int(seg))
    return tuple(parts)
def version_newer(candidate: str, current: str) -> bool:
    """candidate 是否严格新于 current；任一无法解析时返回 False（宁可不更）。"""
    c, cur = parse_version(candidate), parse_version(current)
    if not c or not cur:
        return False
    width = max(len(c), len(cur))
    c += (0,) * (width - len(c))
    cur += (0,) * (width - len(cur))
    return c > cur
def _host_update_arch() -> str:
    """当前运行进程的架构（不是宿主 OS 架构）：arm64 / amd64。

    取 platform.machine() 而非 Windows 系统架构：x64 构建跑在 ARM64 Win11
    的 Prism 仿真下时仍是 AMD64 进程，继续领 amd64 更新包才是正确的原地升级。
    """
    machine = (platform.machine() or "").lower()
    return "arm64" if machine in ("arm64", "aarch64") else "amd64"
def _pick_update_asset(assets: list[dict], latest: str,
                       arch: str | None = None) -> dict:
    """从 Release 附件里挑匹配当前架构的更新包（arch 仅测试注入）。

    arm64 必须命中 *-windows-arm64.zip；缺失时报错而不是回退 amd64——
    否则会把原生 exe 静默替换成 x64 仿真版。amd64 排除 arm64 包，未标注
    架构的历史更新包视为 amd64（向后兼容旧 Release）。
    """
    zips = [a for a in assets if str(a.get("name", "")).lower().endswith(".zip")]
    update_zips = [a for a in zips
                   if str(a.get("name", "")).lower().startswith("orcsy-update")]
    pool = update_zips or zips
    arch = arch or _host_update_arch()
    want_arm64 = arch == "arm64"

    def _is_arm64(a: dict) -> bool:
        return "arm64" in str(a.get("name", "")).lower()

    for a in pool:
        if _is_arm64(a) == want_arm64:
            return a
    if want_arm64:
        raise UpdateError(
            f"Release {latest} 没有 ARM64 更新包（orcsy-update-*-windows-arm64.zip）。"
            "为避免把原生程序替换成 x64 仿真版，在线更新已停止；"
            "请等待提供 ARM64 更新的版本，或改用 ARM64 安装包。")
    if not pool:
        raise UpdateError(f"Release {latest} 里没有找到 orcsy-update-*.zip 更新包附件"
                          "（在线更新用 zip 更新包，请随 Release 一并上传；"
                          "exe 安装包只用于首次安装）。")
    raise UpdateError(f"Release {latest} 里没有找到 x64 更新包（orcsy-update-*.zip）。")
_STABLE_MARKER_RE = re.compile(
    r"(?:发布通道\s*[:：]\s*stable|channel\s*[:：]\s*stable|\[stable\]|"
    r"orcsy-channel\s*[:：]\s*stable)", re.IGNORECASE)
def _select_release(releases: list[dict], channel: str) -> tuple[str, dict]:
    """按通道选择 Release：latest=最高版本；stable=带 stable 标记的最高版本。"""
    usable = [r for r in releases
              if isinstance(r, dict) and not r.get("draft")
              and parse_version(str(r.get("tag_name") or ""))]
    if not usable:
        raise UpdateError("检查更新失败：更新源没有可用的 Release（缺少 tag_name）。")
    if channel == "stable":
        marked = [r for r in usable
                  if _STABLE_MARKER_RE.search(str(r.get("body") or ""))]
        if not marked:
            raise UpdateError(
                "stable 通道暂无标记版本：请在目标 Release 说明中加入"
                "「发布通道：stable」后重试，或在设置中切换回 latest 通道。")
        usable = marked
    chosen = max(usable, key=lambda r: parse_version(str(r.get("tag_name") or "")))
    tag = str(chosen.get("tag_name") or "").strip()
    if not tag:
        raise UpdateError("检查更新失败：Release 缺少 tag_name。")
    return tag, chosen
def check_update(update_cfg: dict[str, Any], current_version: str) -> dict[str, Any]:
    """查询 Gitee / GitHub Release 最新版本，与当前版本比较。

    update_cfg: {repo: 'https://gitee.com/xxx/orcsy' 或 'https://github.com/xxx/orcsy',
                 token?: str}
    按仓库 URL 的 host 识别平台：host 含 github 走 api.github.com + Bearer 头
    鉴权；其余（gitee.com / 自托管 Gitea 等 Gitee v1 兼容源）保持既有 Gitee
    行为（/api/v1 + access_token 查询串）。两平台 Release JSON 的 tag_name /
    assets / browser_download_url / digest 字段结构一致。
    返回 {has_update, current, latest, notes, asset_name, download_url,
          sha256_url, sha256_value}。附件只认 orcsy-update-*.zip 更新包及
    同名 .sha256 校验文件（exe 安装包仅首次安装用，不走在线更新）。
    """
    repo_url = str(update_cfg.get("repo") or "")
    host = urlparse(repo_url).hostname or ""
    # host 含 github 关键词 → GitHub；其余（含自托管 Gitea/Gitee v1 兼容源、
    # 甚至识别不了的 host）沿用既有 Gitee v1 行为——与旧版 detect_repo(url,
    # "gitee") 全按 Gitee 解析的语义一致，不破坏自托管镜像
    if "github" in host.lower():
        info = {"provider": "github", "owner": "", "repo": "", "origin": ""}
        m = re.match(r"^(https?://)([^/]+)/(.+?)/?$", repo_url.strip())
        if m:
            parts = [p for p in m.group(3).split("/") if p and p != "-"]
            if len(parts) >= 2:
                info["owner"], info["repo"] = parts[0], parts[1].removesuffix(".git")
    else:
        info = detect_repo(repo_url, "gitee")
    token = str(update_cfg.get("token") or "").strip()
    channel = str(update_cfg.get("channel") or "latest").strip().lower()
    if channel not in ("latest", "stable"):
        raise UpdateError("更新通道不合法：必须是 latest 或 stable")
    params: dict[str, str] | None = None
    headers = {"User-Agent": USER_AGENT}
    if info["provider"] == "github":
        # GitHub：API 独立域名（api.github.com），鉴权用 Bearer 头（Gitee 的
        # access_token 查询串它不认）；固定版本头防 API 演进造成行为突变
        api_base = str(update_cfg.get("api_base") or "").rstrip("/")             or "https://api.github.com"
        repo_api = f"{api_base}/repos/{info['owner']}/{info['repo']}"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        headers["Accept"] = "application/vnd.github+json"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
        list_url = f"{repo_api}/releases"
        latest_url = f"{repo_api}/releases/latest"
    else:  # gitee（默认，保持既有行为）
        api_base = str(update_cfg.get("api_base") or "").rstrip("/")
        repo_api = f"{api_base or info['origin']}/api/v1/repos/{info['owner']}/{info['repo']}"
        list_url = f"{repo_api}/releases"
        latest_url = f"{repo_api}/releases/latest"
        params = {"access_token": token} if token else {}

    if info["provider"] == "github" and not update_cfg.get("api_base"):
        # GitHub 的 API 域名（api.github.com）与仓库域名（github.com）不同，
        # 而白名单只从 update.repo 推导出后者；API 地址是仓库 URL 的确定性
        # 推导结果（同源信任），按运行时放行，免得用户手工补 egress.extra_hosts
        allow_runtime_host(list_url, purpose="update_check")

    def _get(url: str, extra: dict[str, str] | None = None) -> httpx.Response:
        try:
            egress_check(url, purpose="update_check")
        except EgressDenied as e:
            raise UpdateError(str(e)) from e
        trust_env = urlparse(url).hostname not in ("127.0.0.1", "localhost", "::1")
        last_err: Exception | None = None
        for attempt in range(10):
            try:
                query = dict(params) if params is not None else {}
                query.update(extra or {})
                return httpx.get(url, params=query or None, headers=headers,
                                 timeout=30, trust_env=trust_env)
            except httpx.HTTPError as e:
                last_err = e
                if attempt < 9 and isinstance(e, httpx.TransportError):
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise UpdateError(f"检查更新失败：{e}") from e
        raise UpdateError(f"检查更新失败：{last_err}")

    def _interpret(resp: httpx.Response) -> None:
        if resp.status_code == 401:
            raise UpdateError("检查更新失败（401）：更新源为私有仓库，token 缺失或无效。")
        if resp.status_code not in (200, 404):
            raise UpdateError(
                f"检查更新失败：HTTP {resp.status_code} {resp.text[:200]}")

    def _json(resp: httpx.Response) -> object:
        try:
            return resp.json()
        except ValueError as e:
            raise UpdateError("检查更新失败：响应不是 JSON") from e

    releases: list[dict] = []
    page = 1
    while page <= 5:
        resp = _get(list_url, {"page": str(page), "per_page": "100"})
        _interpret(resp)
        if resp.status_code == 404:
            break
        data = _json(resp)
        items = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])
        releases.extend(a for a in items if isinstance(a, dict))
        if len(items) < 100:
            break
        page += 1

    if not releases:
        # 兼容只实现 latest 端点的旧镜像 / 老服务：仅 latest 通道回退单条查询
        if channel == "stable":
            raise UpdateError(
                "stable 通道暂无可用版本：目标 Release 的说明中需要标注"
                "「发布通道：stable」；可先切换到 latest 通道，或检查更新源。")
        resp = _get(latest_url)
        _interpret(resp)
        if resp.status_code == 404:
            raise UpdateError("检查更新失败（404）：更新仓库不存在或还没有发布过任何 Release。")
        data = _json(resp)
        releases = [data] if isinstance(data, dict) else []

    latest, data = _select_release(releases, channel)
    assets = [a for a in (data.get("assets") or []) if isinstance(a, dict)]
    asset = _pick_update_asset(assets, latest)
    download_url = str(asset.get("browser_download_url") or "")
    if not download_url:
        raise UpdateError(f"Release {latest} 的附件缺少下载地址。")
    if token and info["provider"] != "github":
        # Gitee 仅支持查询串鉴权；GitHub 附件下载（公开仓库）无需 token，
        # 私有仓库下载走带 Bearer 头的 API 附件端点（下方 sha256 旁处理）
        sep = "&" if "?" in download_url else "?"
        download_url += f"{sep}access_token={token}"

    # 完整性校验来源（安全审计 2026-11-04 M2）：优先 Release 附件里的同名
    # .sha256 文件（build.bat 发布时成对产出）；GitHub 新版 API 的 asset 带
    # digest 字段时直接采信。两者皆无 = 无哈希，在线更新将被拒绝（宁可不更，
    # 不可无校验提权执行）
    result = {
        "has_update": version_newer(latest, current_version),
        "current": current_version,
        "latest": latest,
        "channel": channel,
        "notes": str(data.get("body") or ""),
        "asset_name": str(asset.get("name") or ""),
        "download_url": download_url,
        "sha256_url": "",     # .sha256 附件的下载地址（空 = 无附件）
        "sha256_value": "",   # API digest 字段给的哈希值本身（空 = 无）
        "provider": info["provider"],  # 下载鉴权方式随平台不同（GitHub 走 Bearer 头）
    }
    zip_name = str(asset.get("name") or "")
    sha_asset = next((a for a in assets
                      if str(a.get("name", "")).lower() == f"{zip_name}.sha256"), None)
    if sha_asset is not None:
        sha_url = str(sha_asset.get("browser_download_url") or "")
        if sha_url and token and info["provider"] != "github":
            # 同下载地址：Gitee 查询串鉴权；GitHub 附件无需 token（私有仓库
            # 走 digest 字段校验，不依赖 .sha256 附件）
            sep = "&" if "?" in sha_url else "?"
            sha_url += f"{sep}access_token={token}"
        result["sha256_url"] = sha_url
    digest = str(asset.get("digest") or "")
    if digest.lower().startswith("sha256:"):
        result["sha256_value"] = digest.split(":", 1)[1].strip().lower()
    # 更新包/校验文件可能落在 CDN 主机（与发布 API 不同域）。这些地址来自
    # 已放行的发布 API 响应，按运行时白名单放行（本进程内有效），避免用户
    # 每换一次 CDN 就要手工补 egress.extra_hosts
    for asset_url in (result["download_url"], result["sha256_url"]):
        if asset_url:
            allow_runtime_host(asset_url, purpose="update_asset")
    return result
def download_installer(download_url: str, dest_dir: Path,
                       progress_cb: Callable[[int], None] | None = None,
                       filename: str = "orcsy-update-download.zip",
                       expected_sha256: str = "",
                       headers: dict[str, str] | None = None) -> Path:
    """流式下载更新包到 dest_dir，progress_cb 收到 0~100 的百分比。

    expected_sha256 非空时下载完成后校验（安全审计 2026-11-04 M2）：不符则
    删除落盘文件并抛 UpdateError——哈希不符的包绝不能留在磁盘上进安装环节。
    headers：额外请求头（GitHub 私有仓库附件下载带 Bearer token；httpx 跨域
    重定向会自动剥离 Authorization，302 落到的预签名 CDN 地址本就不该带它）。
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename
    try:
        egress_check(download_url, purpose="update_download")
    except EgressDenied as e:
        raise UpdateError(str(e)) from e
    # 环回地址绕过系统代理（Shadowsocks/Clash 类工具会把 127.0.0.1 的下载
    # 送进隧道导致超时）；外部地址仍尊重系统代理设置
    trust_env = urlparse(download_url).hostname not in ("127.0.0.1", "localhost", "::1")
    for attempt in range(5):  # 本机回环 RST 成串出现，退避重试覆盖突发窗口
        try:
            with httpx.stream("GET", download_url, timeout=60, follow_redirects=True,
                              headers={"User-Agent": USER_AGENT, **(headers or {})},
                              trust_env=trust_env) as resp:
                if resp.status_code != 200:
                    raise UpdateError(f"下载更新包失败：HTTP {resp.status_code}")
                total = int(resp.headers.get("content-length") or 0)
                done = 0
                with open(dest, "wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                        f.write(chunk)
                        done += len(chunk)
                        if progress_cb and total:
                            progress_cb(min(100, done * 100 // total))
            break
        except httpx.HTTPError as e:
            if attempt < 4 and isinstance(e, httpx.TransportError):
                time.sleep(0.5 * (attempt + 1))
                continue
            raise UpdateError(f"下载更新包失败：{e}") from e
    if not dest.exists() or dest.stat().st_size == 0:
        raise UpdateError("下载更新包失败：文件为空。")
    if expected_sha256:
        h = hashlib.sha256()
        with open(dest, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        actual = h.hexdigest()
        if not hmac.compare_digest(actual, expected_sha256.strip().lower()):
            dest.unlink(missing_ok=True)  # 坏包不留在磁盘上
            raise UpdateError(
                f"更新包校验失败（sha256 不符）：期望 {expected_sha256.strip()[:12]}…，"
                f"实际 {actual[:12]}…。可能下载损坏或来源被篡改，请重试或从官方"
                "仓库手动下载。")
    return dest
def download_auth_headers(update_info: dict[str, Any], token: str = "") -> dict[str, str]:
    """按更新源平台构建附件下载的鉴权头。

    Gitee：token 已拼进查询串（check_update 阶段），无需请求头。
    GitHub：私有仓库附件下载需 Bearer 头；公开仓库匿名即可（无 token 不带）。
    """
    if token and str(update_info.get("provider") or "") == "github":
        return {"Authorization": f"Bearer {token}"}
    return {}
def parse_sha256_file(path: Path) -> str:
    """解析 .sha256 校验文件：sha256sum 标准格式「<hex>  <文件名>」，取首个字段。

    返回小写十六进制哈希；内容无法识别（非 64 位十六进制）抛 UpdateError。
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise UpdateError(f"读取校验文件失败：{e}") from e
    value = text.strip().split()[0].strip().lower() if text.strip() else ""
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise UpdateError(f"校验文件内容无法识别（期望 sha256 十六进制哈希）：{text[:80]!r}")
    return value
def fetch_expected_sha256(sha256_url: str, dest_dir: Path,
                          headers: dict[str, str] | None = None) -> str:
    """下载并解析 .sha256 校验文件，返回期望的 sha256 十六进制值。

    下载或解析失败抛 UpdateError——调用方应中止在线更新（缺校验不装）。
    """
    dest = download_installer(sha256_url, dest_dir, filename="checksum.sha256",
                              headers=headers)
    return parse_sha256_file(dest)
def prune_stale_download_dirs(keep_seconds: float = 86400.0) -> None:
    """清理历史在线更新下载残留的 orcsy-update-* 临时目录（保留 1 天内的）。

    更新包现落在随机名私有目录（mkdtemp），成功路径进程直接退出、无人清理；
    每次在线更新前顺手扫一遍 temp，超龄的删掉，避免 zip 体积的残留越积越多。
    只动目录（orcsy-update-result.json 等文件不受影响），失败静默跳过。
    """
    tmp = Path(tempfile.gettempdir())
    now = time.time()
    for d in tmp.glob("orcsy-update-*"):
        try:
            if d.is_dir() and now - d.stat().st_mtime > keep_seconds:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue
def detect_installer_version(filename: str) -> str | None:
    """从更新包文件名解析版本号（orcsy-update-0.14.0.zip → 0.14.0）；解析失败返回 None。"""
    m = re.search(r"(\d+\.\d+(?:\.\d+){0,2})", filename or "")
    return m.group(1) if m else None


__all__ = [
    "UpdateError",
    "parse_version",
    "version_newer",
    "_host_update_arch",
    "_pick_update_asset",
    "_STABLE_MARKER_RE",
    "_select_release",
    "check_update",
    "download_installer",
    "download_auth_headers",
    "parse_sha256_file",
    "fetch_expected_sha256",
    "prune_stale_download_dirs",
    "detect_installer_version",
]
