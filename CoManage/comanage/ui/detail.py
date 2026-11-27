# -*- coding: utf-8 -*-
"""信息查询结果窗口与实时监测窗口。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import tasks
from ..store import Meter

STATUS_TAGS = {
    "ok": ("success", "#1b5e20"),
    "late": ("success", "#1b5e20"),
    "err": ("fail", "#b00020"),
    "timeout": ("fail", "#b00020"),
    "failed": ("fail", "#b00020"),
    "no_master": ("fail", "#8a5a00"),
    "aborted": ("muted", "#555555"),
}


class QueryDialog(tk.Toplevel):
    def __init__(self, parent, meter: Meter):
        super().__init__(parent)
        self.title(f"信息查询 - {meter.name} {meter.address}")
        self.geometry("760x420")
        self.transient(parent)
        self.rows = {}

        top = ttk.Frame(self)
        top.pack(fill="x", padx=10, pady=(10, 4))
        ttk.Label(top, text=f"{meter.name}  {meter.address}",
                  font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
        self.summary = tk.StringVar(value="查询中 …")
        ttk.Label(top, textvariable=self.summary,
                  foreground="#555").pack(side="right")

        columns = ("item", "status", "value", "raw", "detail")
        self.tree = ttk.Treeview(self, columns=columns, show="headings",
                                 height=12)
        widths = {"item": 130, "status": 80, "value": 230,
                  "raw": 170, "detail": 110}
        titles = {"item": "项目", "status": "状态", "value": "数值",
                  "raw": "原始 HEX", "detail": "说明"}
        for key in columns:
            self.tree.heading(key, text=titles[key])
            self.tree.column(key, width=widths[key],
                             anchor="w" if key != "status" else "center")
        self.tree.tag_configure("success", foreground="#1b5e20")
        self.tree.tag_configure("fail", foreground="#b00020")
        self.tree.tag_configure("muted", foreground="#555555")
        self.tree.pack(fill="both", expand=True, padx=10)

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=10, pady=8)
        self.group_var = tk.StringVar(value="实际组号：查询中 …")
        self.group_label = ttk.Label(bottom, textvariable=self.group_var)
        self.group_label.pack(side="left")
        ttk.Button(bottom, text="关闭", command=self.destroy).pack(side="right")

        self.update_idletasks()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        self.geometry(f"+{px + 80}+{py + 60}")

    def add_item(self, di: int, name: str, status: str, value: str,
                 detail: str, raw: str):
        if not self.winfo_exists():
            return
        text_status = tasks.status_text(status)
        tag = STATUS_TAGS.get(status, ("muted", ""))[0]
        item = f"{di:08X}"
        if item in self.rows:
            self.tree.item(self.rows[item], values=(name, text_status, value,
                                                    raw, detail), tags=(tag,))
        else:
            self.rows[item] = self.tree.insert(
                "", "end", values=(name, text_status, value or "—", raw,
                                   detail), tags=(tag,))
        self.summary.set(f"已返回 {len(self.rows)} 项")

    def finish(self, group: str | None, csv_group: str, ok_items: int,
               total_items: int):
        if not self.winfo_exists():
            return
        self.summary.set(f"完成：成功 {ok_items}/{total_items} 项")
        if group:
            label = f"实际组号：{group}"
            if group != csv_group:
                label += f"（写回失败，清单仍为 {csv_group}）"
                self.group_label.configure(foreground="#b00020")
            else:
                label += "（已与清单一致）"
                self.group_label.configure(foreground="#1b5e20")
            self.group_var.set(label)
        else:
            self.group_var.set("实际组号：未取得（F9030100 读取失败）")
            self.group_label.configure(foreground="#8a5a00")


class MonitorWindow(tk.Toplevel):
    def __init__(self, parent, meter: Meter, on_stop):
        super().__init__(parent)
        self.title(f"实时监测 - {meter.name} {meter.address}")
        self.transient(parent)
        self.on_stop = on_stop
        self.closed = False
        self.meter = meter
        self.labels = {}
        self.times = {}

        head = ttk.Frame(self)
        head.pack(fill="x", padx=12, pady=(12, 4))
        ttk.Label(head, text=f"{meter.name}  {meter.address}",
                  font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
        self.status = tk.StringVar(value="等待主站窗口 …")
        ttk.Label(head, textvariable=self.status,
                  foreground="#8a5a00").pack(side="right")

        panel = ttk.Frame(self)
        panel.pack(fill="both", expand=True, padx=12, pady=6)
        ttk.Label(panel, text="参数", font=("Microsoft YaHei UI", 9, "bold")
                  ).grid(row=0, column=0, sticky="w", pady=2)
        ttk.Label(panel, text="当前值", font=("Microsoft YaHei UI", 9, "bold")
                  ).grid(row=0, column=1, sticky="w", padx=14)
        ttk.Label(panel, text="状态", font=("Microsoft YaHei UI", 9, "bold")
                  ).grid(row=0, column=2, sticky="w", padx=8)
        ttk.Label(panel, text="更新", font=("Microsoft YaHei UI", 9, "bold")
                  ).grid(row=0, column=3, sticky="w", padx=8)
        for index, (name, di) in enumerate(tasks.MONITOR_ITEMS, start=1):
            ttk.Label(panel, text=name).grid(row=index, column=0,
                                             sticky="w", pady=3)
            value = tk.StringVar(value="—")
            ttk.Label(panel, textvariable=value, width=30,
                      font=("Consolas", 9)).grid(row=index, column=1,
                                                 sticky="w", padx=14)
            state = tk.StringVar(value="待轮询")
            ttk.Label(panel, textvariable=state, width=8
                      ).grid(row=index, column=2, sticky="w", padx=8)
            stamp = tk.StringVar(value="—")
            ttk.Label(panel, textvariable=stamp, width=9,
                      font=("Consolas", 8)).grid(row=index, column=3,
                                                 sticky="w", padx=8)
            self.labels[di] = value
            self.times[di] = (state, stamp)
            panel.rowconfigure(index, minsize=24)

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=12, pady=(4, 12))
        self.stop_button = ttk.Button(bottom, text="停止监测",
                                      command=self.stop)
        self.stop_button.pack(side="right")
        self.protocol("WM_DELETE_WINDOW", self.stop)
        self.update_idletasks()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        self.geometry(f"+{px + 120}+{py + 90}")

    def update_item(self, di: int, status: str, value: str, ts: str):
        if self.closed:
            return
        self.status.set(f"最近返回：{tasks.status_text(status)} {ts}")
        self._note(di, status, ts)
        label = self.labels.get(di)
        if label is not None and status in ("ok", "late"):
            label.set(value or "—")
        if di == tasks.REFRESH_DI:
            # 电能与继电器共用一帧，总电能行同样以该帧的状态和时间为准
            self._note(0x00000000, status, ts)
            if status in ("ok", "late"):
                self._split_combo(value)

    def _note(self, di: int, status: str, ts: str):
        state, stamp = self.times.get(di, (None, None))
        if state is not None:
            state.set(tasks.status_text(status))
        if stamp is not None:
            stamp.set(ts or "—")

    def _split_combo(self, combined: str):
        # combined 形如 "电能=12.34 kWh | 合闸正常 (00 00)"
        if "|" in combined:
            energy, relay = combined.split("|", 1)
            energy = energy.replace("电能=", "").strip()
            relay = relay.strip()
            if 0x00000000 in self.labels:
                self.labels[0x00000000].set(energy)
            if tasks.REFRESH_DI in self.labels:
                self.labels[tasks.REFRESH_DI].set(relay)

    def stop(self):
        if self.closed:
            return
        self.closed = True
        self.stop_button.configure(state="disabled", text="正在停止 …")
        self.status.set("正在停止 …")
        self.on_stop()
        self.after(600, self.destroy)
