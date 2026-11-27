# -*- coding: utf-8 -*-
"""串口与共存参数设置窗口。"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from dds1366 import link, protocol as p

from .. import config


class SettingsDialog(tk.Toplevel):
    def __init__(self, parent, cfg: dict):
        super().__init__(parent)
        self.title("设置")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.cfg = dict(cfg)
        self.result = None

        ttk.Label(self, text="共存主线（窗口注入，全功能白名单）",
                  font=("Microsoft YaHei UI", 10, "bold")
                  ).grid(row=0, column=0, columnspan=3, sticky="w",
                         padx=14, pady=(12, 6))

        self.vars = {
            "PORT": tk.StringVar(value=cfg.get("PORT", "")),
            "BAUD": tk.StringVar(value=cfg.get("BAUD", "2400")),
            "PARITY": tk.StringVar(value=cfg.get("PARITY", "E")),
            "TX_KEY": tk.StringVar(value=cfg.get("TX_KEY", "rts")),
            "RETRIES": tk.StringVar(value=cfg.get("RETRIES", "2")),
            "COEXIST_PER_WINDOW": tk.StringVar(
                value=cfg.get("COEXIST_PER_WINDOW", "3")),
            "COEXIST_TXN_WAIT": tk.StringVar(
                value=cfg.get("COEXIST_TXN_WAIT", "30")),
            "PROTECT_GROUP": tk.StringVar(
                value=config.normalize_group(cfg.get("PROTECT_GROUP", "00"))),
            "TRIP_GROUP": tk.StringVar(
                value=config.normalize_group(cfg.get("TRIP_GROUP", "AA"))),
        }

        row = 1
        ttk.Label(self, text="串口").grid(row=row, column=0, sticky="w",
                                         padx=(14, 8), pady=4)
        self.port_box = ttk.Combobox(self, textvariable=self.vars["PORT"],
                                     width=32)
        self.port_box.grid(row=row, column=1, sticky="w", pady=4)
        ttk.Button(self, text="刷新列表", command=self._refresh_ports
                   ).grid(row=row, column=2, sticky="w", padx=6)
        self._refresh_ports()

        row += 1
        ttk.Label(self, text="波特率 / 校验 / 方向脚").grid(
            row=row, column=0, sticky="w", padx=(14, 8), pady=4)
        line = ttk.Frame(self)
        line.grid(row=row, column=1, columnspan=2, sticky="w", pady=4)
        ttk.Combobox(line, textvariable=self.vars["BAUD"], width=8,
                     values=("1200", "2400", "4800", "9600", "19200"),
                     state="readonly").pack(side="left")
        ttk.Combobox(line, textvariable=self.vars["PARITY"], width=4,
                     values=("E", "N", "O"), state="readonly"
                     ).pack(side="left", padx=6)
        ttk.Combobox(line, textvariable=self.vars["TX_KEY"], width=6,
                     values=("rts", "dtr", "none"), state="readonly"
                     ).pack(side="left")

        def spin(label, key, lo, hi):
            nonlocal row
            row += 1
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w",
                                             padx=(14, 8), pady=4)
            ttk.Spinbox(self, from_=lo, to=hi, width=8,
                        textvariable=self.vars[key]).grid(
                row=row, column=1, sticky="w", pady=4)

        spin("重试次数", "RETRIES", 0, 9)
        spin("每窗最多次数（1~3）", "COEXIST_PER_WINDOW", 1, 3)
        spin("等待主站窗口（秒）", "COEXIST_TXN_WAIT", 3, 600)

        row += 1
        ttk.Separator(self, orient="horizontal").grid(
            row=row, column=0, columnspan=3, sticky="ew", padx=14, pady=8)
        row += 1
        ttk.Label(self, text="组号语义").grid(row=row, column=0, sticky="w",
                                             padx=(14, 8))
        ttk.Label(self, text="保电组（默认不响应广播拉闸）").grid(
            row=row, column=1, sticky="w")
        ttk.Entry(self, textvariable=self.vars["PROTECT_GROUP"], width=6,
                  font=("Consolas", 10)).grid(row=row, column=2, sticky="w",
                                              padx=6)
        row += 1
        ttk.Label(self, text="").grid(row=row, column=0)
        ttk.Label(self, text="广播拉闸组（响应广播拉闸）").grid(
            row=row, column=1, sticky="w")
        ttk.Entry(self, textvariable=self.vars["TRIP_GROUP"], width=6,
                  font=("Consolas", 10)).grid(row=row, column=2, sticky="w",
                                              padx=6)

        row += 1
        ttk.Label(self, text="设置保存后生效；串口参数变化会自动重连。",
                  foreground="#555").grid(row=row, column=0, columnspan=3,
                                          sticky="w", padx=14, pady=(8, 2))

        row += 1
        buttons = ttk.Frame(self)
        buttons.grid(row=row, column=0, columnspan=3, sticky="e",
                     padx=14, pady=12)
        ttk.Button(buttons, text="保存", command=self._save).pack(
            side="right", padx=4)
        ttk.Button(buttons, text="取消", command=self.destroy).pack(
            side="right")
        self.update_idletasks()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        self.geometry(f"+{px + 120}+{py + 60}")

    def _refresh_ports(self):
        items = link.ports()
        values = []
        for item in items:
            mark = " [CH34x]" if item.vid == 0x1A86 else ""
            values.append(f"{item.device}  {item.description}{mark}")
        self.port_box.configure(values=values)
        if items and not self.vars["PORT"].get():
            suggest = link.suggest_port()
            if suggest:
                self.vars["PORT"].set(suggest)

    def _save(self):
        values = {}
        for key, var in self.vars.items():
            values[key] = var.get().strip()
        port = values["PORT"].split()[0] if values["PORT"] else ""
        values["PORT"] = port
        for key in ("PROTECT_GROUP", "TRIP_GROUP"):
            flag = p.parse_group_flag(values[key])
            if flag is None:
                messagebox.showerror("组号不合法",
                                     f"{key} 应为两位 HEX，如 00/AA/BB。",
                                     parent=self)
                return
            values[key] = f"{flag:02X}"
        if values["PROTECT_GROUP"] == values["TRIP_GROUP"]:
            messagebox.showerror("组号冲突",
                                 "保电组和广播拉闸组不能相同。",
                                 parent=self)
            return
        for key, default in (("RETRIES", 2), ("COEXIST_PER_WINDOW", 3)):
            try:
                value = int(values[key])
            except ValueError:
                messagebox.showerror("数值不合法", f"{key} 应为整数。",
                                     parent=self)
                return
            if key == "RETRIES":
                values[key] = str(max(0, value))
            else:
                values[key] = str(max(1, min(3, value)))
        try:
            wait = float(values["COEXIST_TXN_WAIT"])
        except ValueError:
            messagebox.showerror("数值不合法", "等待窗口秒数应为数字。",
                                 parent=self)
            return
        values["COEXIST_TXN_WAIT"] = f"{max(3.0, wait):g}"
        self.result = values
        self.destroy()
