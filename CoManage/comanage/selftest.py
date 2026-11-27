# -*- coding: utf-8 -*-
"""离线自检：CSV、组号、组合读解码与继电器语义。"""
from __future__ import annotations

import tempfile
from pathlib import Path

from dds1366 import protocol as p

from . import config, store, tasks


def _combo(energy_value: int, relay: bytes) -> bytes:
    return p.bcd_bytes_le(energy_value, 4) + relay


def test_config():
    assert config.normalize_group("aa") == "AA"
    assert config.normalize_group("0xBB") == "BB"
    assert config.normalize_group("") == "--"
    assert config.normalize_group("GG") == "--"
    assert config.group_label("00", "00", "AA") == "保电 00"
    assert config.group_label("AA", "00", "AA") == "广播 AA"
    assert config.group_label("BB", "00", "AA") == "组 BB"
    assert config.group_label("--", "00", "AA") == "未知"
    assert config.parse_groups("00, aa;01,00") == ["00", "AA", "01"]
    assert config.parse_groups("gg") == []
    assert config.ensure_groups(["01"], "00", "AA") == ["01", "00", "AA"]
    assert config.ensure_groups(["01", "AA"], "00", "AA") == ["01", "AA", "00"]
    assert config.load_groups({"GROUPS": "01,02", "PROTECT_GROUP": "00",
                               "TRIP_GROUP": "AA"}) == ["01", "02", "00", "AA"]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / ".env"
        cfg = dict(config.DEFAULTS)
        cfg["PORT"] = "COM9"
        cfg["TRIP_GROUP"] = "BB"
        cfg["GROUPS"] = "00,BB,01"
        config.save_env(cfg, path)
        loaded = config.load_env(path)
        assert loaded["PORT"] == "COM9"
        assert loaded["TRIP_GROUP"] == "BB"
        assert loaded["GROUPS"] == "00,BB,01"


def test_csv():
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "room_bus_map.csv"
        src.write_text(
            "房号,总线地址,保电状态,备注\n"
            "A101,000000000100,aa,一层\n"
            "A102,101,00,短地址补零\n"
            "A103,ABC,00,非法地址\n",
            encoding="utf-8-sig")
        report = store.load(src)
        assert len(report.meters) == 3
        assert report.meters[0].group == "AA"
        assert report.meters[0].note == "一层"
        assert report.meters[1].address == "000000000101"
        assert report.meters[2].address_ok is False
        assert any("地址不合法" in item for item in report.warnings)

        dst = Path(tmp) / "map.csv"
        store.save(dst, report.meters)
        raw = dst.read_text(encoding="utf-8-sig")
        assert "电能" not in raw and "继电器" not in raw
        again = store.load(dst).meters
        assert again[0].name == "A101"
        assert store.find(again, "000000000100") is again[0]


def test_duplicates():
    one = store.Meter("A", "000000000001")
    two = store.Meter("B", "000000000001")
    three = store.Meter("C", "000000000002")
    items = [one, two, three]
    assert store.recompute_duplicates(items) == ["000000000001"]
    assert one.duplicate and two.duplicate and not three.duplicate
    items.remove(two)
    assert store.recompute_duplicates(items) == []
    assert not one.duplicate


def test_combo():
    energy, relay, code = tasks.combo_values(_combo(533, b"\x00\x00"))
    assert energy == "5.33 kWh", energy
    assert "合闸正常" in relay and code == "0000"
    assert tasks.relay_tone(code) == "ok"

    energy, relay, code = tasks.combo_values(_combo(123456, b"\x08\x06"))
    assert energy == "1234.56 kWh"
    assert "定时拉闸" in relay and code == "0806"
    assert tasks.relay_tone(code) == "trip"

    assert tasks.relay_tone("0002") == "transition"
    assert tasks.relay_tone("0800") == "transition"
    assert tasks.relay_tone("9999") == "unknown"
    assert tasks.group_from_param(b"\x00\x00\xAA") == "AA"
    assert tasks.group_from_param(None) is None

    from .ui.meter_row import relay_text
    assert relay_text("0806") == "广播拉闸 (0806)"
    assert relay_text("", "合闸正常 (0000)") == "合闸正常 (0000)"


def test_passive_frame():
    aw = p.wire_addr_of("000000000123")
    query = p.build_read(aw, tasks.REFRESH_DI)
    assert tasks.combo_from_frame(p.find_frames(query)[0][0]) is None

    data = p.add33(p.di_le_bytes(tasks.REFRESH_DI)) + p.add33(_combo(123456, b"\x08\x06"))
    resp = p.build_frame(aw, 0x91, data)
    addr, energy, relay, code = tasks.combo_from_frame(p.find_frames(resp)[0][0])
    assert addr == "000000000123" and energy == "1234.56 kWh"
    assert code == "0806" and "定时拉闸" in relay

    other = p.build_frame(aw, 0x91, p.add33(p.di_le_bytes(0x02010100))
                          + p.add33(b"\x00\x00"))
    assert tasks.combo_from_frame(p.find_frames(other)[0][0]) is None

    exc = p.build_frame(aw, 0xD1, p.add33(b"\x02"))
    assert tasks.combo_from_frame(p.find_frames(exc)[0][0]) is None


def test_task():
    task = tasks.Task(kind=tasks.KIND_REFRESH)
    assert task.task_id == 0 and task.targets == []
    task.targets.append(tasks.Target("000000000001", "A", "00"))
    assert task.targets[0].group == "00"


def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"  {name}: ok")
    print("selftest ok")


if __name__ == "__main__":
    main()
