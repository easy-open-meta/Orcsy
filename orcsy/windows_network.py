"""Windows 沙箱出站网络策略（SEC-06）：域名/端口白名单 → WFP 过滤器。

设计边界：
- 条目语法 ``host[:port]``；host 支持域名、IPv4/IPv6 字面量与 CIDR，
  IPv6 带端口时用 ``[addr]:port``；省略端口 = 该主机所有端口。
- 域名在命令启动时由**宿主进程**解析一次（沙箱内默认无 DNS 放行；
  沙箱内自行 DNS 查询需额外把 DNS 服务器:53 加入白名单）。解析失败
  fail closed，不静默跳过该条目。
- 过滤用 Windows Filtering Platform：对 AppContainer 包 SID 或本地用户
  SID 在 ALE_AUTH_CONNECT_V4/V6 层下发「阻断全部（权重 100）+ 白名单放行
  （权重 200）」。回环连接同样受控（需要本机服务时显式放行 127.0.0.1:port）。
- 会话带 ``FWPM_SESSION_FLAG_DYNAMIC``：句柄关闭或 Orcsy 进程崩溃时过滤器
  自动消失，不会在系统里残留放行规则。

本模块在非 Windows 平台可导入（仅标准库）；WFP 相关调用仅在 Windows 执行。
"""

from __future__ import annotations

import ctypes
import ipaddress
import os
import re
import socket
import struct
import uuid
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any

DOMAIN_RE = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
MAX_RESOLVED_PER_DOMAIN = 16


@dataclass
class AllowEntry:
    raw: str
    kind: str          # domain | ipv4 | ipv6 | cidr4 | cidr6
    host: str
    port: int = 0      # 0 = 任意端口


@dataclass
class ResolvedRule:
    network: Any       # ipaddress.IPv4Network | IPv6Network
    port: int = 0

    @property
    def family(self) -> int:
        return self.network.version


def parse_allow_entry(text: str) -> AllowEntry:
    """解析 host[:port] 条目；非法输入抛 ValueError（加载期即暴露）。"""
    raw = str(text or "").strip()
    if not raw or "\x00" in raw or any(c.isspace() for c in raw):
        raise ValueError("条目为空或包含空白字符")
    host, port, has_port = raw, 0, False
    if raw.startswith("["):
        m = re.fullmatch(r"\[([0-9A-Fa-f:.]+)\](?::(\d{1,5}))?", raw)
        if not m:
            raise ValueError(f"IPv6 带端口须写成 [addr]:port：{raw}")
        host = m.group(1)
        has_port = m.group(2) is not None
        port = int(m.group(2) or 0)
    elif raw.count(":") == 1:
        head, tail = raw.rsplit(":", 1)
        if tail.isdigit():
            host, port, has_port = head, int(tail), True
        elif "/" not in tail:
            raise ValueError(f"端口必须是数字：{raw}")
    if has_port and not (1 <= port <= 65535):
        raise ValueError(f"端口超出 1~65535：{raw}")
    if "/" in host:
        addr, _, prefix_text = host.partition("/")
        if not prefix_text.isdigit():
            raise ValueError(f"CIDR 前缀必须是数字：{raw}")
        try:
            network = ipaddress.ip_network(host, strict=False)
        except ValueError as e:
            raise ValueError(f"CIDR 不合法：{raw}（{e}）") from e
        kind = "cidr4" if network.version == 4 else "cidr6"
        return AllowEntry(raw=raw, kind=kind, host=str(network), port=port)
    try:
        ip = ipaddress.ip_address(host)
        return AllowEntry(raw=raw, kind="ipv4" if ip.version == 4 else "ipv6",
                          host=str(ip), port=port)
    except ValueError:
        pass
    if not DOMAIN_RE.fullmatch(host) or ".." in host:
        raise ValueError(f"主机名不合法：{raw}")
    return AllowEntry(raw=raw, kind="domain", host=host.lower(), port=port)


def resolve_entries(entries: list[AllowEntry]) -> list[ResolvedRule]:
    """把条目解析为具体 网段+端口 规则；域名解析失败抛 ValueError（fail closed）。"""
    rules: list[ResolvedRule] = []
    seen: set[tuple[str, int]] = set()
    for entry in entries:
        if entry.kind == "domain":
            try:
                infos = socket.getaddrinfo(entry.host, None, proto=socket.IPPROTO_TCP)
            except OSError as e:
                raise ValueError(
                    f"域名 {entry.host} 解析失败（{e}）；为避免白名单静默失效，"
                    "本次命令不执行。请检查域名或改用 IP/CIDR 条目") from e
            ips: list[str] = []
            for info in infos[:MAX_RESOLVED_PER_DOMAIN]:
                addr = info[4][0]
                if addr not in ips:
                    ips.append(addr)
            if not ips:
                raise ValueError(f"域名 {entry.host} 未解析到任何地址，本次命令不执行")
            for addr in ips:
                network = ipaddress.ip_network(addr)
                key = (str(network), entry.port)
                if key not in seen:
                    seen.add(key)
                    rules.append(ResolvedRule(network=network, port=entry.port))
        else:
            network = ipaddress.ip_network(entry.host, strict=False)
            key = (str(network), entry.port)
            if key not in seen:
                seen.add(key)
                rules.append(ResolvedRule(network=network, port=entry.port))
    return rules


# ---- WFP（仅 Windows） ----------------------------------------------------

# FWP_DATA_TYPE
_FWP_EMPTY = 0
_FWP_UINT8 = 1
_FWP_UINT16 = 2
_FWP_UINT64 = 4
_FWP_SID = 13
_FWP_SECURITY_DESCRIPTOR = 14
_FWP_V4_ADDR_MASK = 0x100
_FWP_V6_ADDR_MASK = 0x101
_SDDL_REVISION_1 = 1
_FWP_MATCH_EQUAL = 0
_FWP_ACTION_BLOCK = 0x1001   # 0x0001 | FWP_ACTION_FLAG_TERMINATING(0x1000)
_FWP_ACTION_PERMIT = 0x1002  # 0x0002 | TERMINATING
_FWP_SESSION_FLAG_DYNAMIC = 0x00000001
_RPC_C_AUTHN_WINNT = 10

# GUID 值已与 microsoft/windows-rs 官方常量定义逐一核对（2026-12-14，
# crates/libs/sys/.../WindowsFilteringPlatform/mod.rs）；不要凭记忆改动。
_LAYER_CONNECT_V4 = "c38d57d1-05a7-4c33-904f-7fbceee60e82"
_LAYER_CONNECT_V6 = "4a72393b-319f-44bc-84c3-ba54dcb3b6b4"
_COND_ALE_PACKAGE_ID = "71bc78fa-f17c-4997-a602-6abb261f351c"
_COND_ALE_USER_ID = "af043a0a-b34d-4f86-979c-c90371af6e66"
_COND_IP_REMOTE_ADDRESS = "b235ae9a-1d64-49b8-a44c-5ff3d9095045"
_COND_IP_REMOTE_PORT = "c35a604d-d22b-4e1a-91b4-68f674ee674b"
_SUBLAYER_UNIVERSAL = "eebecc03-ced4-4380-819a-2734397b2b74"

_WEIGHT_BLOCK = 100
_WEIGHT_PERMIT = 200


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> _GUID:
    return _GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


class _FWP_BYTE_BLOB(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


class _FWPM_DISPLAY_DATA0(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("description", wintypes.LPWSTR)]


class _FWPM_SESSION0(ctypes.Structure):
    # 布局已核对官方头文件：尾部 processId/sid/username/kernelMode 缺一不可，
    # 否则 FwpmEngineOpen0 会越界读取调用方缓冲区
    _fields_ = [("sessionKey", _GUID), ("displayData", _FWPM_DISPLAY_DATA0),
                ("flags", wintypes.DWORD), ("txnWaitTimeoutInMSec", wintypes.DWORD),
                ("processId", wintypes.DWORD), ("sid", ctypes.c_void_p),
                ("username", wintypes.LPWSTR), ("kernelMode", wintypes.BOOL)]


class _FWP_V4_ADDR_AND_MASK(ctypes.Structure):
    _fields_ = [("addr", wintypes.DWORD), ("mask", wintypes.DWORD)]


class _FWP_V6_ADDR_AND_MASK(ctypes.Structure):
    _fields_ = [("addr", ctypes.c_ubyte * 16), ("prefixLength", ctypes.c_uint8)]


class _VALUE_UNION(ctypes.Union):
    # FWP_VALUE0 / FWP_CONDITION_VALUE0 的联合体：成员均 ≤8 字节（uint64 是
    # 指针），联合体大小 8 字节、对齐 8。绝不能放 16 字节成员，否则后续字段
    # 偏移整体错位，WFP API 会读坏内存。
    _fields_ = [("uint8", ctypes.c_uint8), ("uint16", wintypes.WORD),
                ("uint32", wintypes.DWORD), ("ptr", ctypes.c_void_p)]


class _FWP_VALUE0(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("value", _VALUE_UNION)]


class _FWPM_FILTER_CONDITION0(ctypes.Structure):
    _fields_ = [("fieldKey", _GUID), ("matchType", wintypes.DWORD),
                ("conditionValue", _FWP_VALUE0)]


class _FWPM_ACTION0(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("filterType", _GUID)]


class _FILTER_CONTEXT_UNION(ctypes.Union):
    # FWPM_FILTER0 末尾 union { UINT64 rawContext; GUID providerContextKey; }
    # —— GUID 按值 16 字节，联合体 16 字节对齐 8。
    _fields_ = [("rawContext", ctypes.c_uint64), ("providerContextKey", _GUID)]


class _FWPM_FILTER0(ctypes.Structure):
    _fields_ = [("filterKey", _GUID), ("displayData", _FWPM_DISPLAY_DATA0),
                ("flags", wintypes.DWORD), ("providerKey", ctypes.c_void_p),
                ("providerData", _FWP_BYTE_BLOB),
                ("layerKey", _GUID), ("subLayerKey", _GUID),
                ("weight", _FWP_VALUE0),
                ("numFilterConditions", wintypes.DWORD),
                ("filterCondition", ctypes.POINTER(_FWPM_FILTER_CONDITION0)),
                ("action", _FWPM_ACTION0),
                ("Anonymous", _FILTER_CONTEXT_UNION),
                ("reserved", ctypes.c_void_p),
                ("filterId", ctypes.c_uint64),
                ("effectiveWeight", _FWP_VALUE0)]


class NetworkFilterError(RuntimeError):
    """WFP 过滤器下发失败；调用方必须 fail closed。"""


class NetworkFilterSession:
    """一条命令生命周期的 WFP 动态过滤会话。

    identity_kind="package"（AppContainer SID）或 "user"（本地用户 SID）。
    rules 为空时只下阻断全部（本地用户 network_mode=off 场景）。
    """

    def __init__(self, sid_str: str, identity_kind: str,
                 rules: list[ResolvedRule], block_unlisted: bool = True) -> None:
        if os.name != "nt":
            raise NetworkFilterError("WFP 网络策略只在 Windows 可用")
        if identity_kind not in ("package", "user"):
            raise NetworkFilterError(f"未知网络身份类型：{identity_kind}")
        self.sid_str = sid_str
        self.identity_kind = identity_kind
        self.rules = list(rules)
        self.block_unlisted = bool(block_unlisted)
        self._engine = 0
        self._refs: list[Any] = []
        self._filter_count = 0

    def __enter__(self) -> "NetworkFilterSession":
        self._open()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def _winapi(self) -> Any:
        if not hasattr(self, "_wfp"):
            win_dll = getattr(ctypes, "WinDLL")
            self._wfp = win_dll("fwpuclnt", use_last_error=True)
            self._adv = win_dll("advapi32", use_last_error=True)
            self._k32 = win_dll("kernel32", use_last_error=True)
            self._wfp.FwpmEngineOpen0.argtypes = [
                wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p,
                ctypes.POINTER(_FWPM_SESSION0), ctypes.POINTER(wintypes.HANDLE)]
            self._wfp.FwpmEngineOpen0.restype = wintypes.DWORD
            self._wfp.FwpmEngineClose0.argtypes = [wintypes.HANDLE]
            self._wfp.FwpmEngineClose0.restype = wintypes.DWORD
            self._wfp.FwpmFilterAdd0.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(_FWPM_FILTER0),
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
            self._wfp.FwpmFilterAdd0.restype = wintypes.DWORD
            self._adv.ConvertStringSidToSidW.argtypes = [
                wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
            self._adv.ConvertStringSidToSidW.restype = wintypes.BOOL
            self._k32.LocalFree.argtypes = [ctypes.c_void_p]
            self._k32.LocalFree.restype = ctypes.c_void_p
        return self._wfp

    def _identity_condition(self) -> _FWPM_FILTER_CONDITION0:
        cond = _FWPM_FILTER_CONDITION0()
        cond.matchType = _FWP_MATCH_EQUAL
        if self.identity_kind == "package":
            # ALE_PACKAGE_ID 直接收 FWP_SID（AppContainer 包 SID）
            self._adv.ConvertStringSidToSidW.restype = wintypes.BOOL
            sid = ctypes.c_void_p()
            if not self._adv.ConvertStringSidToSidW(self.sid_str, ctypes.byref(sid)):
                raise NetworkFilterError(f"无法转换包 SID：{self.sid_str}")
            self._refs.append(sid)
            cond.fieldKey = _guid(_COND_ALE_PACKAGE_ID)
            cond.conditionValue.type = _FWP_SID
            cond.conditionValue.value.ptr = sid
        else:
            # ALE_USER_ID 收 FWP_SECURITY_DESCRIPTOR（不是 FWP_SID，实测 FWP_SID
            # 报 FWP_E_TYPE_MISMATCH 0x80320027）。union 表示是 FWP_BYTE_BLOB*，
            # data 指向一个自相关 SECURITY_DESCRIPTOR；DACL 授予该用户即匹配。
            self._adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
                wintypes.LPCWSTR, wintypes.DWORD,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
            self._adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
            sddl = f"D:(A;;GA;;;{self.sid_str})"
            sd = ctypes.c_void_p()
            sd_size = wintypes.DWORD()
            if not self._adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                    sddl, _SDDL_REVISION_1, ctypes.byref(sd), ctypes.byref(sd_size)):
                raise NetworkFilterError(
                    f"无法为 {self.sid_str} 构造安全描述符（SDDL 转换失败）")
            self._refs.append(sd)
            blob = _FWP_BYTE_BLOB(size=sd_size.value, data=sd)
            self._refs.append(blob)
            cond.fieldKey = _guid(_COND_ALE_USER_ID)
            cond.conditionValue.type = _FWP_SECURITY_DESCRIPTOR
            cond.conditionValue.value.ptr = ctypes.cast(ctypes.pointer(blob), ctypes.c_void_p)
        return cond

    def _rule_conditions(self, rule: ResolvedRule) -> list[_FWPM_FILTER_CONDITION0]:
        conds: list[_FWPM_FILTER_CONDITION0] = []
        addr = _FWPM_FILTER_CONDITION0()
        addr.fieldKey = _guid(_COND_IP_REMOTE_ADDRESS)
        addr.matchType = _FWP_MATCH_EQUAL
        net = rule.network
        if net.version == 4:
            packed = _FWP_V4_ADDR_AND_MASK(
                addr=struct.unpack("!I", socket.inet_aton(str(net.network_address)))[0],
                mask=struct.unpack("!I", socket.inet_aton(str(net.netmask)))[0])
            self._refs.append(packed)
            addr.conditionValue.type = _FWP_V4_ADDR_MASK
            addr.conditionValue.value.ptr = ctypes.cast(
                ctypes.pointer(packed), ctypes.c_void_p)
        else:
            packed6 = _FWP_V6_ADDR_AND_MASK()
            ctypes.memmove(packed6.addr, net.network_address.packed, 16)
            packed6.prefixLength = net.prefixlen
            self._refs.append(packed6)
            addr.conditionValue.type = _FWP_V6_ADDR_MASK
            addr.conditionValue.value.ptr = ctypes.cast(
                ctypes.pointer(packed6), ctypes.c_void_p)
        conds.append(addr)
        if rule.port:
            port = _FWPM_FILTER_CONDITION0()
            port.fieldKey = _guid(_COND_IP_REMOTE_PORT)
            port.matchType = _FWP_MATCH_EQUAL
            port.conditionValue.type = _FWP_UINT16
            port.conditionValue.value.uint16 = rule.port
            conds.append(port)
        return conds

    def _add_filter(self, layer: str, conditions: list[_FWPM_FILTER_CONDITION0],
                    action: int, weight: int, name: str) -> None:
        cond_arr = (_FWPM_FILTER_CONDITION0 * len(conditions))(*conditions)
        self._refs.append(cond_arr)
        filt = _FWPM_FILTER0()
        filt.filterKey = _guid(str(uuid.uuid4()))
        filt.displayData = _FWPM_DISPLAY_DATA0(name, "Orcsy sandbox network policy")
        filt.layerKey = _guid(layer)
        filt.subLayerKey = _guid(_SUBLAYER_UNIVERSAL)
        # 权重 FWP_VALUE0 只接受 FWP_UINT64（指针语义）或 FWP_EMPTY；UINT8/16/32
        # 一律 FWP_E_INVALID_WEIGHT（0x80320025，已实测）。用 UINT64 指针以保留
        # deny(100)/permit(200) 的权重次序。
        w = ctypes.c_uint64(weight)
        self._refs.append(w)
        filt.weight.type = _FWP_UINT64
        filt.weight.value.ptr = ctypes.cast(ctypes.byref(w), ctypes.c_void_p)
        filt.numFilterConditions = len(conditions)
        filt.filterCondition = cond_arr
        filt.action.type = action
        filt_id = ctypes.c_uint64()
        code = self._wfp.FwpmFilterAdd0(
            wintypes.HANDLE(self._engine), ctypes.byref(filt), None,
            ctypes.byref(filt_id))
        if code != 0:
            raise NetworkFilterError(
                f"WFP 过滤器下发失败（{name}，错误 0x{code:08X}）；"
                "需要管理员/网络配置操作员权限。为避免白名单失效，本次命令不执行")
        self._filter_count += 1

    def _open(self) -> None:
        self._winapi()
        session = _FWPM_SESSION0()
        session.sessionKey = _guid(str(uuid.uuid4()))
        session.displayData = _FWPM_DISPLAY_DATA0(
            "Orcsy Sandbox Network", "Per-command dynamic sandbox network filters")
        session.flags = _FWP_SESSION_FLAG_DYNAMIC
        session.txnWaitTimeoutInMSec = 1000
        engine = wintypes.HANDLE()
        code = self._wfp.FwpmEngineOpen0(
            None, _RPC_C_AUTHN_WINNT, None, ctypes.byref(session),
            ctypes.byref(engine))
        if code != 0:
            raise NetworkFilterError(
                f"WFP 引擎打开失败（错误 0x{code:08X}）；需要管理员权限，"
                "本次命令不执行")
        self._engine = int(engine.value or 0)
        try:
            identity = self._identity_condition()
            families = {rule.family for rule in self.rules}
            if self.block_unlisted:
                for family in (4, 6):
                    layer = _LAYER_CONNECT_V4 if family == 4 else _LAYER_CONNECT_V6
                    self._add_filter(layer, [identity], _FWP_ACTION_BLOCK,
                                     _WEIGHT_BLOCK, f"Orcsy deny-all IPv{family}")
            for rule in self.rules:
                layer = _LAYER_CONNECT_V4 if rule.family == 4 else _LAYER_CONNECT_V6
                conds = [identity] + self._rule_conditions(rule)
                self._add_filter(layer, conds, _FWP_ACTION_PERMIT,
                                 _WEIGHT_PERMIT, f"Orcsy allow {rule.network}:{rule.port or '*'}")
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._engine:
            try:
                self._wfp.FwpmEngineClose0(wintypes.HANDLE(self._engine))
            finally:
                self._engine = 0
        # ConvertStringSidToSidW / ConvertStringSecurityDescriptorToSecurityDescriptorW
        # 用 LocalAlloc 分配，须 LocalFree 回收（Python 管理的内存结构不在此列）
        for ref in self._refs:
            if isinstance(ref, ctypes.c_void_p) and ref.value:
                try:
                    self._k32.LocalFree(ref)
                except Exception:  # noqa: BLE001
                    pass
        self._refs.clear()

    @property
    def filter_count(self) -> int:
        return self._filter_count


__all__ = [
    "AllowEntry",
    "ResolvedRule",
    "parse_allow_entry",
    "resolve_entries",
    "NetworkFilterError",
    "NetworkFilterSession",
]
