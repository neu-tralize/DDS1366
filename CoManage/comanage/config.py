# -*- coding: utf-8 -*-
"""CoManage 本地配置：.env 读写与组号语义。"""
from __future__ import annotations

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"

DEFAULTS = {
    "PORT": "",
    "BAUD": "2400",
    "PARITY": "E",
    "TX_KEY": "rts",
    "RETRIES": "2",
    "COEXIST_PER_WINDOW": "3",
    "COEXIST_TXN_WAIT": "30",
    "PROTECT_GROUP": "00",
    "TRIP_GROUP": "AA",
    "GROUPS": "00,AA",
}

ORDER = tuple(DEFAULTS)

_COMMENTS = {
    "PORT": "串口，如 COM5；留空时启动后手动连接",
    "BAUD": "2400 8E1 为现场默认",
    "PROTECT_GROUP": "保电组：byte[2] 为该值的电表不响应广播拉闸",
    "TRIP_GROUP": "广播拉闸组：byte[2] 为该值的电表会响应广播拉闸",
    "GROUPS": "可选广播分组列表，逗号分隔两位 HEX",
    "COEXIST_PER_WINDOW": "共存每窗最多通信次数，1~3",
    "COEXIST_TXN_WAIT": "等待主站窗口的秒数",
}


def load_env(path: Path | str | None = None) -> dict:
    path = Path(path or ENV_PATH)
    cfg = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8-sig") as fp:
            for line in fp:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                cfg[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    return cfg


def save_env(cfg: dict, path: Path | str | None = None):
    path = Path(path or ENV_PATH)
    keys = list(ORDER) + sorted(k for k in cfg if k not in ORDER)
    lines = ["# CoManage 本地配置；含串口参数，请勿提交。"]
    for key in keys:
        if key in cfg:
            note = _COMMENTS.get(key)
            if note:
                lines.append(f"# {note}")
            lines.append(f"{key}={cfg[key]}")
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)


def normalize_group(text: str) -> str:
    """CSV 中的组号：两位 HEX 统一大写，未知写 '--'。"""
    value = (text or "").strip().upper()
    if value.startswith("0X"):
        value = value[2:]
    if len(value) == 2 and all(ch in "0123456789ABCDEF" for ch in value):
        return value
    return "--"


def group_label(code: str, protect: str, trip: str) -> str:
    code = normalize_group(code)
    if code == "--":
        return "未知"
    if code == normalize_group(protect):
        return f"保电 {code}"
    if code == normalize_group(trip):
        return f"广播 {code}"
    return f"组 {code}"


def parse_groups(text: str) -> list[str]:
    """把 "00,AA;BB" 解析成去重、大写、保持顺序的组号列表。"""
    groups = []
    for part in str(text or "").replace(";", ",").split(","):
        code = normalize_group(part)
        if code != "--" and code not in groups:
            groups.append(code)
    return groups


def ensure_groups(groups, protect: str = "00",
                  trip: str = "AA") -> list[str]:
    """确保保电组与广播拉闸组始终在列表中。"""
    result = []
    for code in list(groups or []) + [protect, trip]:
        code = normalize_group(code)
        if code != "--" and code not in result:
            result.append(code)
    return result


def load_groups(cfg: dict) -> list[str]:
    return ensure_groups(parse_groups(cfg.get("GROUPS", "")),
                         cfg.get("PROTECT_GROUP", "00"),
                         cfg.get("TRIP_GROUP", "AA"))
