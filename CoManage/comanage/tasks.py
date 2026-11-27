# -*- coding: utf-8 -*-
"""任务定义、查询项与解码辅助（纯函数，便于离线自检）。"""
from __future__ import annotations

from dataclasses import dataclass, field

from dds1366 import protocol as p

REFRESH_DI = 0xF9010100

INFO_DIS = (
    ("电能/继电器", 0xF9010100),
    ("A相电压", 0x02010100),
    ("A相电流", 0x02020100),
    ("瞬时总有功功率", 0x02030000),
    ("总功率因数", 0x02060000),
    ("运行状态字1", 0x04000501),
    ("广播组参数", 0xF9030100),
)

MONITOR_ITEMS = (
    ("A相电压", 0x02010100),
    ("A相电流", 0x02020100),
    ("瞬时总有功功率", 0x02030000),
    ("总电能", 0x00000000),
    ("继电器状态", 0xF9010100),
    ("总功率因数", 0x02060000),
    ("总无功功率", 0x02040000),
)

MONITOR_POLLS = (
    ("A相电压", 0x02010100),
    ("A相电流", 0x02020100),
    ("瞬时总有功功率", 0x02030000),
    ("电能/继电器状态", 0xF9010100),
    ("总功率因数", 0x02060000),
    ("总无功功率", 0x02040000),
)

KIND_REFRESH = "refresh"
KIND_INFO = "info"
KIND_TRIP = "trip"
KIND_CLOSE = "close"
KIND_SET_GROUP = "set_group"
KIND_REFRESH_GROUP = "refresh_group"
KIND_BROADCAST = "broadcast"
KIND_MONITOR = "monitor"

STATUS_TEXT = {
    "ok": "成功",
    "late": "迟到成功",
    "err": "表拒绝",
    "timeout": "超时",
    "failed": "失败",
    "aborted": "中断",
    "no_master": "无主站窗口",
}


@dataclass
class Target:
    address: str
    name: str
    group: str = "--"


@dataclass
class Task:
    task_id: int = 0
    kind: str = ""
    targets: list[Target] = field(default_factory=list)
    group: str = ""
    action: str = ""
    followup: bool = False
    label: str = ""
    # 运行时计数由工作线程填写
    done: int = 0
    ok: int = 0
    failed: int = 0


def status_text(status: str) -> str:
    return STATUS_TEXT.get(status, status)


def combo_values(payload: bytes | None):
    """F9010100 应答体拆成 (电能文本, 继电器描述, 状态字 HEX)。"""
    if payload is None or len(payload) < 6:
        return None, None, ""
    energy = p.fmt_scaled(p.bcd_int_le(payload[:4]), 2)
    code = payload[4:6].hex().upper()
    return (f"{energy if energy is not None else '??'} kWh",
            p.relay_status_desc(payload[4:6]), code)


def combo_from_frame(frame):
    """从总线应答帧取 (地址, 电能, 继电器描述, 状态字)。

    只认 F9010100 的正常读应答；主站请求、其他 DI 与异常应答返回 None。
    """
    if not frame.cs_ok or frame.ctrl != 0x91:
        return None
    raw = p.sub33(frame.data)
    if len(raw) < 4 or int.from_bytes(raw[:4][::-1], "big") != REFRESH_DI:
        return None
    energy, relay, code = combo_values(raw[4:])
    if not energy or not relay:
        return None
    return frame.addr_display, energy, relay, code


def relay_tone(code: str) -> str:
    """继电器状态着色：ok / trip / transition / unknown。"""
    code = (code or "").upper()
    if code == "0000":
        return "ok"
    if code in ("0002", "0800"):
        return "transition"
    if code.startswith("08"):
        return "trip"
    return "unknown"


def group_from_param(payload: bytes | None) -> str | None:
    if payload is None or len(payload) < 3:
        return None
    return f"{payload[2]:02X}"
