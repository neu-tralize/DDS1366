# -*- coding: utf-8 -*-
"""弹窗：电表编辑、组号选择、风险确认。"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from dds1366 import protocol as p

from .. import config


def show_error(parent, title: str, message: str):
    messagebox.showerror(title, message, parent=parent)


def confirm(parent, title: str, message: str) -> bool:
    return messagebox.askyesno(title, message, parent=parent, icon="warning")


def _center(win: tk.Toplevel, parent):
    win.update_idletasks()
    px, py = parent.winfo_rootx(), parent.winfo_rooty()
    pw, ph = parent.winfo_width(), parent.winfo_height()
    w, h = win.winfo_width(), win.winfo_height()
    win.geometry(f"+{px + max(0, (pw - w) // 2)}+{py + max(0, (ph - h) // 3)}")


def _dialog(parent, title: str) -> tk.Toplevel:
    win = tk.Toplevel(parent)
    win.title(title)
    win.resizable(False, False)
    win.transient(parent)
    win.grab_set()
    win.columnconfigure(0, weight=1)
    return win


def ask_group(parent, current: str, groups: list[str]) -> str | None:
    """从已配置分组列表中选择广播组；取消返回 None。"""
    win = _dialog(parent, "设置保电（广播）组")
    current = config.normalize_group(current)
    groups = list(groups) or ["00"]

    ttk.Label(win, text="F9030100[2] 广播分组号决定该表响应哪一组广播拉/合闸。",
              wraplength=420).grid(row=0, column=0, sticky="w", padx=14,
                                   pady=(12, 2))
    ttk.Label(win, text=f"当前清单组号：{current}",
              foreground="#555").grid(row=1, column=0, sticky="w", padx=14)

    body = ttk.Frame(win)
    body.grid(row=2, column=0, sticky="w", padx=14, pady=10)
    ttk.Label(body, text="目标组号").pack(side="left")
    choice = tk.StringVar(value=current if current in groups else groups[0])
    ttk.Combobox(body, textvariable=choice, values=groups,
                 state="readonly", width=8,
                 font=("Consolas", 10)).pack(side="left", padx=8)
    ttk.Label(win, text="只能从列表中选择；需要新组号请用顶部“分组设置”添加。",
              foreground="#555").grid(row=3, column=0, sticky="w", padx=14)

    warn = ttk.Label(win, text="写入只改 byte[2]，其余 29 字节保持原值；"
                               "完成后自动回读逐字节校验。",
                     foreground="#8a5a00", wraplength=420)
    warn.grid(row=4, column=0, sticky="w", padx=14, pady=(6, 8))

    result = {"value": None}
    buttons = ttk.Frame(win)
    buttons.grid(row=5, column=0, sticky="e", padx=14, pady=(0, 12))

    def ok():
        result["value"] = choice.get()
        win.destroy()

    ttk.Button(buttons, text="写入", command=ok).pack(side="right", padx=4)
    ttk.Button(buttons, text="取消", command=win.destroy).pack(side="right")
    _center(win, parent)
    win.wait_window()
    return result["value"]


def confirm_broadcast(parent, action: str, groups: list[str], default: str,
                      affected_fn) -> str | None:
    """广播拉/合闸二次确认：下拉选组 + 勾选；返回所选组，取消返回 None。"""
    trip = action != "close"
    win = _dialog(parent, "广播" + ("拉闸" if trip else "合闸") + "确认")
    groups = list(groups) or ["00"]
    ttk.Label(win, text="高风险操作：广播到整条总线",
              font=("Microsoft YaHei UI", 12, "bold"),
              foreground="#b00020").grid(row=0, column=0, sticky="w",
                                         padx=14, pady=(12, 4))
    lines = [
        "广播地址 999999999999，总线上所有表都会收到该帧。",
        "广播为静默执行，没有逐表应答，程序会连发 2 遍。",
    ]
    if not trip:
        lines.append("广播合闸只恢复 08 06（广播拉闸）的表，"
                     "不会恢复单播拉闸的 08 02。")
    for index, text in enumerate(lines, start=1):
        ttk.Label(win, text=text, wraplength=500).grid(
            row=index, column=0, sticky="w", padx=14, pady=1)

    next_row = len(lines) + 1
    row = ttk.Frame(win)
    row.grid(row=next_row, column=0, sticky="w", padx=14, pady=(8, 2))
    ttk.Label(row, text="目标组号").pack(side="left")
    default = config.normalize_group(default)
    group_var = tk.StringVar(value=default if default in groups else groups[0])
    combo = ttk.Combobox(row, textvariable=group_var, values=groups,
                         state="readonly", width=8,
                         font=("Consolas", 10))
    combo.pack(side="left", padx=8)
    affected_var = tk.StringVar()
    ttk.Label(win, textvariable=affected_var, wraplength=500,
              foreground="#555").grid(row=next_row + 1, column=0, sticky="w",
                                      padx=14)

    def refresh_affected(*_):
        group = group_var.get()
        affected_var.set(
            f"N2={group}：只作用于广播分组号 byte[2] == {group} 的表；"
            f"按当前清单统计约 {affected_fn(group)} 块"
            "（清单外同组表也会被影响）。")

    combo.bind("<<ComboboxSelected>>", refresh_affected)
    refresh_affected()

    agree = tk.BooleanVar(value=False)
    ttk.Checkbutton(win, text="我确认在共用总线上执行，并已核对影响范围",
                    variable=agree).grid(row=next_row + 2, column=0,
                                         sticky="w", padx=14, pady=(10, 4))

    result = {"group": None}
    buttons = ttk.Frame(win)
    buttons.grid(row=next_row + 3, column=0, sticky="e", padx=14, pady=(0, 12))

    def ok():
        if not agree.get():
            show_error(win, "请确认", "请先勾选确认项。")
            return
        result["group"] = group_var.get()
        win.destroy()

    ttk.Button(buttons, text="执行广播", command=ok).pack(side="right", padx=4)
    ttk.Button(buttons, text="取消", command=win.destroy).pack(side="right")
    _center(win, parent)
    win.wait_window()
    return result["group"]


class GroupDialog(tk.Toplevel):
    """分组列表维护：添加/删除可选广播组。"""

    def __init__(self, parent, groups, protect: str, trip: str,
                 usage: dict | None = None):
        super().__init__(parent)
        self.title("分组设置")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.groups = list(groups)
        self.protect = config.normalize_group(protect)
        self.trip = config.normalize_group(trip)
        self.usage = dict(usage or {})
        self.result = None

        ttk.Label(self, text="可选的广播分组列表",
                  font=("Microsoft YaHei UI", 10, "bold")
                  ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 2))
        ttk.Label(self, text="设置电表组号和执行广播时只能从该列表选择；"
                             "保电组/广播拉闸组在“设置”中修改，不能在此删除。",
                  foreground="#555", wraplength=380).grid(
            row=1, column=0, sticky="w", padx=14)

        self.listbox = tk.Listbox(self, width=34, height=8, activestyle="none",
                                  font=("Consolas", 10))
        self.listbox.grid(row=2, column=0, sticky="w", padx=14, pady=8)

        add_row = ttk.Frame(self)
        add_row.grid(row=3, column=0, sticky="w", padx=14)
        ttk.Label(add_row, text="新组号（两位 HEX）").pack(side="left")
        self.new_group = tk.StringVar()
        entry = ttk.Entry(add_row, textvariable=self.new_group, width=6,
                          font=("Consolas", 10))
        entry.pack(side="left", padx=6)
        entry.bind("<Return>", lambda _e: self._add())
        ttk.Button(add_row, text="添加", width=5,
                   command=self._add).pack(side="left")
        ttk.Button(add_row, text="删除选中", width=8,
                   command=self._delete).pack(side="left", padx=(8, 0))

        buttons = ttk.Frame(self)
        buttons.grid(row=4, column=0, sticky="e", padx=14, pady=(4, 12))
        ttk.Button(buttons, text="保存", command=self._save).pack(
            side="right", padx=4)
        ttk.Button(buttons, text="取消", command=self.destroy).pack(
            side="right")

        self._refresh()
        _center(self, parent)

    def _describe(self, code: str) -> str:
        if code == self.protect:
            role = "保电组"
        elif code == self.trip:
            role = "广播拉闸组"
        else:
            role = "普通组"
        return f"{code}   {role} · 清单 {self.usage.get(code, 0)} 块"

    def _refresh(self):
        self.listbox.delete(0, "end")
        for code in self.groups:
            self.listbox.insert("end", self._describe(code))

    def _add(self):
        flag = p.parse_group_flag(self.new_group.get())
        if flag is None:
            show_error(self, "组号不合法", "请输入两位 HEX，如 00 / AA / BB。")
            return
        code = f"{flag:02X}"
        if code in self.groups:
            show_error(self, "组号重复", f"{code} 已在列表中。")
            return
        self.groups.append(code)
        self.new_group.set("")
        self._refresh()

    def _delete(self):
        selection = self.listbox.curselection()
        if not selection:
            show_error(self, "未选择", "请先在列表中选择要删除的组。")
            return
        index = selection[0]
        code = self.groups[index]
        if code in (self.protect, self.trip):
            show_error(self, "不能删除",
                       f"{code} 是保电组或广播拉闸组，"
                       "请先在“设置”中调整组号语义。")
            return
        used = self.usage.get(code, 0)
        if used and not confirm(
                self, "删除分组",
                f"组 {code} 在清单中有 {used} 块电表记录。\n"
                "删除后这些表仍保留该组号，但不能再从列表中选择。\n"
                "确认删除？"):
            return
        del self.groups[index]
        self._refresh()

    def _save(self):
        self.result = list(self.groups)
        self.destroy()


def edit_meter(parent, protect: str, trip: str, groups: list[str],
               meter=None) -> dict | None:
    """新增/编辑电表；返回 {name,address,group,note}，取消返回 None。"""
    title = "编辑电表" if meter is not None else "添加电表"
    win = _dialog(parent, title)
    name = tk.StringVar(value=meter.name if meter else "")
    address = tk.StringVar(value=meter.address if meter else "")
    group = tk.StringVar(value=meter.group if meter else
                         config.normalize_group(protect))
    note = tk.StringVar(value=meter.note if meter else "")

    fields = [("名称 / 房号", name), ("地址（12 位数字）", address),
              ("组号（仅从分组列表选择）", group), ("备注", note)]
    for index, (label, var) in enumerate(fields):
        ttk.Label(win, text=label).grid(row=index, column=0, sticky="w",
                                        padx=(14, 8), pady=6)
        if index == 2:
            options = list(groups) + ["--"]
            if var.get() not in options:
                var.set("--")
            widget = ttk.Combobox(win, textvariable=var, values=options,
                                  state="readonly", width=30,
                                  font=("Consolas", 10))
        else:
            widget = ttk.Entry(win, textvariable=var, width=32,
                               font=("Consolas", 10) if index == 1 else None)
        widget.grid(row=index, column=1, sticky="ew", padx=(0, 14), pady=6)
        if index == 0:
            widget.focus_set()
    win.columnconfigure(1, weight=1)

    hint = ttk.Label(win, text=f"提示：保电组 {protect}，广播拉闸组 {trip}；"
                               "地址不足 12 位会补零。",
                     foreground="#555", wraplength=400)
    hint.grid(row=4, column=0, columnspan=2, sticky="w", padx=14)

    result = {"value": None}
    buttons = ttk.Frame(win)
    buttons.grid(row=5, column=0, columnspan=2, sticky="e",
                 padx=14, pady=12)

    def ok():
        raw_addr = "".join(address.get().split())
        normalized = p.validate_address(raw_addr)
        if normalized is None:
            show_error(win, "地址不合法",
                       "地址只能包含数字 0-9，最长 12 位，且不能是广播地址。")
            return
        code = config.normalize_group(group.get())
        result["value"] = {
            "name": name.get().strip() or normalized,
            "address": normalized,
            "group": code,
            "note": note.get().strip(),
        }
        win.destroy()

    ttk.Button(buttons, text="保存", command=ok).pack(side="right", padx=4)
    ttk.Button(buttons, text="取消", command=win.destroy).pack(side="right")
    _center(win, parent)
    win.wait_window()
    return result["value"]
