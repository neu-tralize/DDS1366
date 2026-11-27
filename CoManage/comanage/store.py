# -*- coding: utf-8 -*-
"""map.csv 电表清单：读取、校验、原子保存。

CSV 只保存静态清单（名称/地址/组号/备注）；电能、继电器状态等
运行数据只留在内存，不写回文件。
"""
from __future__ import annotations

import csv
import os
from dataclasses import dataclass, field
from pathlib import Path

from dds1366 import protocol as p

from . import config

HEADER = ("名称", "地址", "保电组", "备注")

_ALIASES = {
    "name": {"名称", "查表号", "表号", "房号", "name"},
    "address": {"地址", "总线地址", "表地址", "address"},
    "group": {"保电组", "保电状态", "保电byte2", "组号", "group"},
    "note": {"备注", "note"},
}


@dataclass
class Meter:
    name: str
    address: str
    group: str = "--"
    note: str = ""
    address_ok: bool = True
    duplicate: bool = False


@dataclass
class LoadReport:
    meters: list[Meter] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _mapping(header) -> dict:
    found = {}
    for index, cell in enumerate(header):
        key = (cell or "").strip().lower()
        for field_name, aliases in _ALIASES.items():
            if key in aliases and field_name not in found:
                found[field_name] = index
    return found


def _cell(row, index, default=""):
    if index is None or index >= len(row):
        return default
    return (row[index] or "").strip()


def _build(name, address, group, note) -> Meter:
    address = "".join(str(address).split())
    normalized = p.validate_address(address)
    return Meter(
        name=name or address or "(未命名)",
        address=normalized or address,
        group=config.normalize_group(group),
        note=note,
        address_ok=normalized is not None,
    )


def load(path: Path | str) -> LoadReport:
    path = Path(path)
    report = LoadReport()
    try:
        with open(path, encoding="utf-8-sig", newline="") as fp:
            rows = list(csv.reader(fp))
    except OSError:
        report.warnings.append(f"未找到 {path}")
        return report

    rows = [row for row in rows if any((cell or "").strip() for cell in row)]
    if not rows:
        return report

    header_map = _mapping(rows[0])
    has_header = bool(header_map)
    if has_header:
        indices = {
            "name": header_map.get("name", 0),
            "address": header_map.get("address", 1),
            "group": header_map.get("group", 2),
            "note": header_map.get("note", 3),
        }
        data = rows[1:]
    else:
        indices = {"name": 0, "address": 1, "group": 2, "note": 3}
        data = rows

    for row in data:
        meter = _build(
            _cell(row, indices["name"]),
            _cell(row, indices["address"]),
            _cell(row, indices["group"]),
            _cell(row, indices["note"]),
        )
        if not meter.address:
            report.warnings.append(f"跳过无地址行：{meter.name}")
            continue
        if not meter.address_ok:
            report.warnings.append(f"地址不合法：{meter.name} / {meter.address}")
        report.meters.append(meter)

    seen = {}
    for meter in report.meters:
        if not meter.address_ok:
            continue
        if meter.address in seen:
            seen[meter.address].duplicate = True
            meter.duplicate = True
            report.warnings.append(f"地址重复：{meter.address}")
        else:
            seen[meter.address] = meter
    return report


def save(path: Path | str, meters: list[Meter]):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(HEADER)
        for meter in meters:
            writer.writerow([meter.name, meter.address, meter.group, meter.note])
    os.replace(tmp, path)


def ensure_file(path: Path | str):
    path = Path(path)
    if not path.exists():
        save(path, [])


def find(meters: list[Meter], address: str) -> Meter | None:
    for meter in meters:
        if meter.address == address:
            return meter
    return None


def recompute_duplicates(meters: list[Meter]) -> list[str]:
    """重新标记重复地址，返回重复地址列表。"""
    for meter in meters:
        meter.duplicate = False
    seen = {}
    repeats = []
    for meter in meters:
        if not meter.address_ok:
            continue
        first = seen.get(meter.address)
        if first is None:
            seen[meter.address] = meter
        else:
            first.duplicate = True
            meter.duplicate = True
            if meter.address not in repeats:
                repeats.append(meter.address)
    return repeats
