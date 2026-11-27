# -*- coding: utf-8 -*-
"""单行电表卡片：静态信息、运行状态、行内操作按钮。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import config
from ..store import Meter
from ..tasks import relay_tone

COLUMNS = (
    ("check", 28, 0),
    ("name", 90, 0),
    ("address", 104, 0),
    ("group", 84, 0),
    ("energy", 96, 0),
    ("relay", 120, 0),
    ("refresh", 56, 0),
    ("updated", 62, 0),
    ("actions", 228, 0),
    ("note", 74, 1),
)

RELAY_TEXT = {
    "0000": "合闸正常",
    "0002": "拉闸过渡",
    "0800": "合闸过渡",
    "0802": "远程拉闸",
    "0806": "广播拉闸",
}


def relay_text(code: str, fallback: str = "") -> str:
    code = (code or "").upper()
    text = RELAY_TEXT.get(code)
    if text:
        return f"{text} ({code})"
    if fallback:
        return fallback if len(fallback) <= 14 else fallback[:12] + ".."
    return f"状态 {code}" if code else "—"

GROUP_COLORS = {
    "protect": ("#d9f2d9", "#1b5e20"),
    "trip": ("#ffe3c2", "#9a4500"),
    "other": ("#dbe8ff", "#1f3f8f"),
    "unknown": ("#e6e6e6", "#555555"),
}

RELAY_COLORS = {
    "ok": "#1b5e20",
    "trip": "#b00020",
    "transition": "#8a5a00",
    "unknown": "#555555",
}


def configure_columns(frame):
    for index, (_name, minsize, weight) in enumerate(COLUMNS):
        frame.columnconfigure(index, minsize=minsize, weight=weight)


def make_header(parent) -> ttk.Frame:
    header = ttk.Frame(parent, style="Header.TFrame")
    configure_columns(header)
    titles = ("", "名称", "地址", "保电/广播组", "电能", "继电器状态",
              "刷新", "更新时间", "操作", "备注")
    fonts = ("Microsoft YaHei UI", 9, "bold")
    for index, text in enumerate(titles):
        ttk.Label(header, text=text, style="Header.TLabel",
                  font=fonts).grid(row=0, column=index, sticky="w",
                                   padx=(4, 2), pady=6)
    return header


class MeterRow(ttk.Frame):
    def __init__(self, parent, meter: Meter, protect: str, trip: str,
                 on_refresh, on_trip, on_close, on_group, on_info, on_monitor):
        super().__init__(parent, style="Row.TFrame")
        self.meter = meter
        self.protect = protect
        self.trip = trip
        self.error = ""
        configure_columns(self)
        self.columnconfigure(0, minsize=COLUMNS[0][1], weight=0)

        self.checked = tk.BooleanVar(value=False)
        ttk.Checkbutton(self, variable=self.checked).grid(
            row=0, column=0, sticky="w", padx=(6, 0))

        self.name_label = ttk.Label(self, text=self._short(meter.name, 7),
                                     font=("Microsoft YaHei UI", 10, "bold"))
        self.name_label.grid(row=0, column=1, sticky="w", padx=4)

        self.address_label = ttk.Label(self, text=meter.address,
                                       font=("Consolas", 10))
        self.address_label.grid(row=0, column=2, sticky="w", padx=4)

        self.group_label = tk.Label(self, bd=0, padx=6, pady=1,
                                    font=("Microsoft YaHei UI", 10),
                                    cursor="hand2")
        self.group_label.grid(row=0, column=3, sticky="w", padx=4)
        self.set_group(meter.group)
        self.group_label.bind("<Button-1>", lambda _e: on_group(meter))
        self.group_label.bind("<Enter>",
                              lambda _e: self.group_label.configure(underline=0))
        self.group_label.bind("<Leave>",
                              lambda _e: self.group_label.configure(underline=-1))

        self.energy_var = tk.StringVar(value="—")
        self.energy_label = ttk.Label(self, textvariable=self.energy_var,
                                      font=("Consolas", 10))
        self.energy_label.grid(row=0, column=4, sticky="w", padx=4)

        self.relay_var = tk.StringVar(value="—")
        self.relay_label = ttk.Label(self, textvariable=self.relay_var,
                                     font=("Microsoft YaHei UI", 10))
        self.relay_label.grid(row=0, column=5, sticky="w", padx=4)

        self.refresh_button = ttk.Button(self, text="刷新", width=5,
                                         command=lambda: on_refresh(meter),
                                         style="Small.TButton")
        self.refresh_button.grid(row=0, column=6, sticky="w", padx=2)

        self.updated_var = tk.StringVar(value="—")
        self.updated_label = ttk.Label(self, textvariable=self.updated_var,
                                       font=("Consolas", 8))
        self.updated_label.grid(row=0, column=7, sticky="w", padx=4)

        self.note_label = ttk.Label(self, text=self._short(meter.note, 6),
                                    font=("Microsoft YaHei UI", 8),
                                    foreground="#555")
        self.note_label.grid(row=0, column=9, sticky="ew", padx=4)

        actions = ttk.Frame(self, style="Row.TFrame")
        actions.grid(row=0, column=8, sticky="e", padx=(2, 6), pady=2)
        buttons = [
            ttk.Button(actions, text="拉闸", width=5,
                       style="DangerAction.TButton",
                       command=lambda: on_trip(meter)),
            ttk.Button(actions, text="合闸", width=5,
                       style="Action.TButton",
                       command=lambda: on_close(meter)),
            ttk.Button(actions, text="查询", width=5,
                       style="Action.TButton",
                       command=lambda: on_info(meter)),
            ttk.Button(actions, text="监测", width=5,
                       style="Action.TButton",
                       command=lambda: on_monitor(meter)),
        ]
        for button in buttons:
            button.pack(side="left", padx=2)

        ttk.Separator(self, orient="horizontal").grid(
            row=1, column=0, columnspan=len(COLUMNS), sticky="ew", pady=(3, 0))
        self._apply_marks()

    # ---------------------------------------------------------- 显示
    @staticmethod
    def _short(text: str, limit: int) -> str:
        text = text or ""
        return text if len(text) <= limit else text[:limit - 2] + ".."

    def _apply_marks(self):
        if not self.meter.address_ok:
            self.address_label.configure(foreground="#b00020")
            self.updated_var.set("地址无效")
            self.updated_label.configure(foreground="#b00020")
        elif self.meter.duplicate:
            self.address_label.configure(foreground="#9a4500")
            if not self.error:
                self.updated_var.set("地址重复")
                self.updated_label.configure(foreground="#9a4500")

    def set_group(self, code: str):
        self.meter.group = code
        kind = "unknown"
        if code != "--":
            if code == config.normalize_group(self.protect):
                kind = "protect"
            elif code == config.normalize_group(self.trip):
                kind = "trip"
            else:
                kind = "other"
        bg, fg = GROUP_COLORS[kind]
        text = config.group_label(code, self.protect, self.trip)
        self.group_label.configure(text=text, background=bg, foreground=fg)

    def update_runtime(self, energy=None, relay=None, code="", updated=None,
                       error=""):
        if energy:
            self.energy_var.set(energy if len(energy) <= 14
                                else energy[:12] + "..")
            self.energy_label.configure(foreground="#111111")
        if code or relay:
            self.relay_var.set(relay_text(code, relay or ""))
            self.relay_label.configure(foreground=RELAY_COLORS.get(
                relay_tone(code), "#111111"))
        if updated:
            self.updated_var.set(updated)
            self.updated_label.configure(foreground="#555555")
        if error:
            self.error = error
            self.updated_var.set("刷新失败")
            self.updated_label.configure(foreground="#b00020")
        else:
            self.error = ""

    def set_refreshing(self, active: bool):
        self.refresh_button.configure(
            text="刷新中" if active else "刷新",
            state="disabled" if active else "normal")
