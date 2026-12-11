# -*- coding: utf-8 -*-
"""主窗口：电表卡片列表、工具栏、任务事件泵。"""
from __future__ import annotations

import queue
import tkinter as tk
from collections import deque
from tkinter import filedialog, font as tkfont, messagebox, ttk

from dds1366 import protocol as p

from .. import config, store, tasks
from ..bus import BusWorker
from ..store import Meter
from ..tasks import Task, Target
from . import dialogs
from .detail import MonitorWindow, QueryDialog
from .meter_row import MeterRow, make_header
from .settings import SettingsDialog

MAP_PATH = config.BASE_DIR / "map.csv"


class App(tk.Tk):
    def __init__(self, cfg: dict, auto_connect: bool = True):
        super().__init__()
        self.cfg = cfg
        self.protect = config.normalize_group(cfg.get("PROTECT_GROUP", "00"))
        if self.protect == "--":
            self.protect = "00"
        self.trip = config.normalize_group(cfg.get("TRIP_GROUP", "AA"))
        if self.trip == "--":
            self.trip = "AA"
        self.groups = config.load_groups(cfg)
        self.cfg["GROUPS"] = ",".join(self.groups)
        self.meters: list[Meter] = []
        self.rows: list[MeterRow] = []
        self.row_by_address: dict[str, MeterRow] = {}
        self.visible_rows: list[MeterRow] = []
        self.busy: Task | None = None
        self.refreshing: set[str] = set()
        self.connected = False
        self.conn_state = "disconnected"
        self.passive = False
        self.passive_pending = False
        self.task_seq = 0
        self.logs = deque(maxlen=500)
        self.passive_logs = deque(maxlen=500)
        self.log_window = None
        self.log_text = None
        self.passive_text = None
        self.query_dialogs: dict[str, QueryDialog] = {}
        self.monitor_window: MonitorWindow | None = None
        self.group_filter: set[str] | None = None
        self.group_filter_popup: tk.Toplevel | None = None
        self._gf_vars: dict[str, tk.BooleanVar] = {}
        self._gf_all_var: tk.IntVar | None = None

        self.title("DDS1366 电表管理（共存总线）")
        self.geometry("1200x700")
        self.minsize(1200, 600)
        self._init_style()
        self._build()
        self.bus = BusWorker()
        self.bus.start()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._load_map()
        self._update_controls()
        self.after(80, self._pump_events)
        if auto_connect and (cfg.get("PORT") or "").strip():
            self.after(400, self._connect)

    # ---------------------------------------------------------- 外观
    def _init_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Header.TFrame", background="#e8eef5")
        style.configure("Header.TLabel", background="#e8eef5",
                        foreground="#33475b")
        style.configure("Row.TFrame")
        style.configure("Danger.TButton", foreground="#b00020")
        # 10 号字下压内边距、收窄最小字符宽，使按钮像素尺寸与 9 号时一致
        style.configure("Bar.TButton", font=("Microsoft YaHei UI", 10),
                        padding=(3, 4), width=-10)
        style.configure("Action.TButton", font=("Microsoft YaHei UI", 10),
                        padding=(3, 4))
        style.configure("DangerAction.TButton", foreground="#b00020",
                        font=("Microsoft YaHei UI", 10), padding=(3, 4))
        style.configure("PassiveOn.TButton", foreground="#1b5e20")
        style.configure("Search.TEntry", fieldbackground="#ffffff")
        style.configure("Small.TButton", padding=(3, 0),
                        font=("Microsoft YaHei UI", 8))
        style.configure("Green.Horizontal.TProgressbar",
                        background="#06B025", lightcolor="#06B025",
                        darkcolor="#06B025", troughcolor="#F0F0F0",
                        bordercolor="#BCBCBC")
        style.configure("Treeview", rowheight=22)

    def _build(self):
        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(fill="x")
        self.conn_label = ttk.Label(bar, text="● 未连接",
                                    foreground="#b00020",
                                    font=("Microsoft YaHei UI", 9, "bold"))
        self.conn_label.pack(side="left")
        self.port_label = ttk.Label(bar, text=self._port_text(),
                                    foreground="#555")
        self.port_label.pack(side="left", padx=(8, 16))
        self.connect_button = ttk.Button(bar, text="连接", style="Bar.TButton",
                                         command=self._connect)
        self.connect_button.pack(side="left")
        self.disconnect_button = ttk.Button(bar, text="断开",
                                            style="Bar.TButton",
                                            command=self._disconnect,
                                            state="disabled")
        self.disconnect_button.pack(side="left", padx=4)
        self.cancel_button = ttk.Button(bar, text="取消任务",
                                        style="Bar.TButton",
                                        command=self._cancel_task,
                                        state="disabled")
        self.cancel_button.pack(side="left", padx=(12, 4))
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y",
                                                   padx=6)
        self.passive_button = ttk.Button(bar, text="被动刷新",
                                         command=self._toggle_passive,
                                         state="disabled")
        self.passive_button.pack(side="left")
        ttk.Button(bar, text="设置", style="Bar.TButton",
                   command=self._settings).pack(side="right")
        ttk.Button(bar, text="分组设置", style="Bar.TButton",
                   command=self._group_settings).pack(
            side="right", padx=4)
        ttk.Button(bar, text="日志", style="Bar.TButton",
                   command=self._show_log).pack(
            side="right", padx=4)

        tools = ttk.Frame(self, padding=(8, 0, 8, 6))
        tools.pack(fill="x")
        ttk.Label(tools, text="搜索").pack(side="left")
        self.search = tk.StringVar()
        self.search.trace_add("write", self._on_search_changed)
        self.search_entry = ttk.Entry(tools, textvariable=self.search, width=22,
                                      style="Search.TEntry")
        self.search_entry.pack(side="left", padx=(4, 10))
        # 画布底色与输入区一致，尺寸收在框内；子控件无法真正透明
        glyph = max(10, tkfont.nametofont("TkDefaultFont").metrics("linespace") - 4)
        side = glyph + 2
        self.search_clear = tk.Canvas(self.search_entry, width=side, height=side,
                                      bg="#ffffff", highlightthickness=0,
                                      bd=0, cursor="hand2")
        self._clear_items = (
            self.search_clear.create_line(2, 2, side - 2, side - 2,
                                          fill="#999999", width=2),
            self.search_clear.create_line(side - 2, 2, 2, side - 2,
                                          fill="#999999", width=2),
        )
        self.search_clear.bind("<Button-1>", lambda _e: self.search.set(""))
        self.search_clear.bind(
            "<Enter>", lambda _e: self._tint_clear("#333333"))
        self.search_clear.bind(
            "<Leave>", lambda _e: self._tint_clear("#999999"))
        ttk.Button(tools, text="全选", width=6,
                   command=lambda: self._check_visible(True)).pack(side="left")
        ttk.Button(tools, text="全不选", width=7,
                   command=lambda: self._check_visible(False)).pack(
            side="left", padx=4)
        self.group_filter_button = ttk.Button(
            tools, text="按组筛选", command=self._toggle_group_popup)
        self.group_filter_button.pack(side="left")
        self.bind("<Button-1>", self._on_root_button, add="+")
        self.bind("<Configure>", self._on_root_configure, add="+")
        self.bind("<Unmap>", self._on_root_unmap, add="+")

        self.action_buttons = []
        self.edit_buttons = []

        def add_button(text, command, style=None, width=None):
            button = ttk.Button(tools, text=text, command=command,
                                style=style or "TButton")
            if width:
                button.configure(width=width)
            button.pack(side="left", padx=2)
            self.action_buttons.append(button)
            return button

        ttk.Separator(tools, orient="vertical").pack(side="left", fill="y",
                                                     padx=6)
        add_button("刷新选中", lambda: self._batch(tasks.KIND_REFRESH))
        add_button("批量改组", self._batch_group)
        add_button("批量拉闸", lambda: self._batch(tasks.KIND_TRIP),
                   "Danger.TButton")
        add_button("批量合闸", lambda: self._batch(tasks.KIND_CLOSE))
        add_button("刷新分组", self._refresh_group)
        ttk.Separator(tools, orient="vertical").pack(side="left", fill="y",
                                                     padx=6)
        add_button("广播拉闸", lambda: self._broadcast("trip"),
                   "Danger.TButton")
        add_button("广播合闸", lambda: self._broadcast("close"))

        editbar = ttk.Frame(self, padding=(8, 0, 8, 6))
        editbar.pack(fill="x")
        ttk.Label(editbar, text="清单维护：编辑/删除作用于勾选行",
                  foreground="#555").pack(side="left")
        for text, command in (("添加电表", self._add_meter),
                              ("编辑选中", self._edit_selected),
                              ("删除选中", self._delete_selected),
                              ("导入 CSV", self._import_csv)):
            button = ttk.Button(editbar, text=text, command=command)
            button.pack(side="right", padx=3)
            self.edit_buttons.append(button)

        table = ttk.Frame(self)
        table.pack(fill="both", expand=True, padx=8)
        header_wrap = ttk.Frame(table)
        header_wrap.pack(fill="x", padx=(0, 18))
        self.header = make_header(header_wrap)
        self.header.pack(fill="x")

        body = ttk.Frame(table)
        body.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(body, highlightthickness=0)
        scroll = ttk.Scrollbar(body, orient="vertical",
                               command=self._scrollbar_command)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.list_frame = tk.Frame(self.canvas)
        self.list_frame.columnconfigure(0, weight=1)
        self.canvas_window = self.canvas.create_window(
            (0, 0), window=self.list_frame, anchor="nw")
        self.list_frame.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(
                scrollregion=self.canvas.bbox("all")))
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(self.canvas_window,
                                                width=e.width))
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)

        status = ttk.Frame(self, padding=(8, 4))
        status.pack(fill="x", side="bottom")
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(status, textvariable=self.status_var).pack(side="left")
        self.progress = ttk.Progressbar(status, length=180, mode="determinate",
                                       style="Green.Horizontal.TProgressbar")
        self.progress.pack(side="right", padx=6)
        self.count_var = tk.StringVar()
        ttk.Label(status, textvariable=self.count_var,
                  foreground="#555").pack(side="right", padx=10)

    def _port_text(self) -> str:
        port = (self.cfg.get("PORT") or "").strip() or "(未选串口)"
        return (f"{port}  {self.cfg.get('BAUD', '2400')} 8"
                f"{self.cfg.get('PARITY', 'E')}1")

    def _bind_wheel(self, _event):
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _unbind_wheel(self, _event):
        self.canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, event):
        bbox = self.canvas.bbox("all")
        if bbox is None or bbox[3] - bbox[1] <= self.canvas.winfo_height():
            return
        self.canvas.yview_scroll(int(-event.delta / 120), "units")

    def _scrollbar_command(self, *args):
        # scrollregion 小于窗口时 Tk 仍按 units 移动画布原点，需自行夹紧
        bbox = self.canvas.bbox("all")
        if bbox is None or bbox[3] - bbox[1] <= self.canvas.winfo_height():
            self.canvas.yview_moveto(0)
            return
        self.canvas.yview(*args)

    # ---------------------------------------------------------- 清单
    def _load_map(self):
        store.ensure_file(MAP_PATH)
        report = store.load(MAP_PATH)
        self.meters = report.meters
        self._rebuild_rows()
        for warning in report.warnings:
            self.append_log("清单：" + warning)
        self.status_var.set(f"已加载 {len(self.meters)} 块电表"
                            + (f"，{len(report.warnings)} 条提示"
                               if report.warnings else ""))

    def _rebuild_rows(self):
        for row in self.rows:
            row.destroy()
        self.rows.clear()
        self.row_by_address.clear()
        for meter in self.meters:
            row = MeterRow(
                self.list_frame, meter, self.protect, self.trip,
                on_refresh=self._refresh,
                on_trip=self._trip,
                on_close=self._close,
                on_group=self._set_group,
                on_info=self._info,
                on_monitor=self._monitor)
            row.grid(row=len(self.rows), column=0, sticky="ew")
            self.rows.append(row)
            self.row_by_address.setdefault(meter.address, row)
        self._apply_filter()

    def _tint_clear(self, color: str):
        for item in self._clear_items:
            self.search_clear.itemconfigure(item, fill=color)

    def _on_search_changed(self, *_args):
        if self.search.get():
            self.search_clear.place(relx=1.0, rely=0.5, anchor="e", x=-6)
        else:
            self.search_clear.place_forget()
        self._apply_filter()

    def _apply_filter(self):
        tokens = self.search.get().lower().split()
        self.visible_rows = []
        for row in self.rows:
            meter = row.meter
            if self.group_filter is not None \
                    and config.normalize_group(meter.group) not in self.group_filter:
                row.grid_remove()
                continue
            hay = f"{meter.name} {meter.address} {meter.group} {meter.note}".lower()
            if tokens and not all(token in hay for token in tokens):
                row.grid_remove()
                continue
            row.grid(row=len(self.visible_rows), column=0, sticky="ew")
            self.visible_rows.append(row)
        self.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self.canvas.yview_moveto(0)
        self._update_counts()

    def _update_counts(self):
        known = sum(1 for row in self.rows
                    if row.energy_var.get() != "—"
                    and row.relay_var.get() != "—")
        self.count_var.set(
            f"共 {len(self.meters)} 块，显示 {len(self.visible_rows)} 块，"
            f"状态已知 {known} 块")

    def _check_visible(self, value: bool):
        for row in self.visible_rows:
            row.checked.set(value)

    def _group_filter_codes(self) -> list[str]:
        codes = ["--"]
        for code in self.groups:
            code = config.normalize_group(code)
            if code != "--" and code not in codes:
                codes.append(code)
        for meter in self.meters:
            code = config.normalize_group(meter.group)
            if code not in codes:
                codes.append(code)
        return codes

    def _group_filter_selected(self) -> set[str]:
        codes = set(self._group_filter_codes())
        if self.group_filter is None:
            return codes
        return codes & self.group_filter

    def _prune_group_filter(self):
        if self.group_filter is None:
            return
        pruned = set(self.group_filter) & set(self._group_filter_codes())
        if self.group_filter and not pruned:
            pruned = None
        self.group_filter = pruned

    def _toggle_group_popup(self):
        if self.group_filter_popup is not None:
            self._close_group_popup()
            return
        self._prune_group_filter()
        codes = self._group_filter_codes()
        selected = self._group_filter_selected()
        win = tk.Toplevel(self)
        win.overrideredirect(True)
        win.bind("<Escape>", lambda _e: self._close_group_popup())
        self.group_filter_popup = win
        self._gf_vars = {}
        frame = tk.Frame(win, bd=1, relief="solid", bg="#ffffff")
        frame.pack(fill="both", expand=True)
        count = sum(1 for code in codes if code in selected)
        self._gf_all_var = tk.IntVar(
            value=1 if count == len(codes) else (0 if count == 0 else -1))
        self._gf_check(frame, "全部", self._gf_all_var, self._gf_toggle_all,
                       tristatevalue=-1)
        tk.Frame(frame, height=1, bg="#c8c8c8").pack(fill="x", padx=4, pady=2)
        for code in codes:
            var = tk.BooleanVar(value=code in selected)
            self._gf_vars[code] = var
            self._gf_check(frame,
                           config.group_label(code, self.protect, self.trip),
                           var, lambda c=code: self._gf_toggle(c))
        self.update_idletasks()
        button = self.group_filter_button
        x = button.winfo_rootx()
        y = button.winfo_rooty() + button.winfo_height() + 2
        win.geometry(f"+{x}+{y}")
        win.lift()

    @staticmethod
    def _gf_check(parent, text, var, command, tristatevalue=None):
        options = {}
        if tristatevalue is not None:
            options["tristatevalue"] = tristatevalue
        tk.Checkbutton(parent, text=text, variable=var, command=command,
                       anchor="w", justify="left", bg="#ffffff",
                       activebackground="#f0f0f0",
                       font=("Microsoft YaHei UI", 10),
                       padx=8, pady=2, **options).pack(fill="x")

    def _gf_toggle_all(self):
        codes = list(self._gf_vars)
        selected = {code for code, var in self._gf_vars.items() if var.get()}
        selected = set(codes) if selected < set(codes) else set()
        self._gf_apply(selected, codes)

    def _gf_toggle(self, code: str):
        # 点击时 Tk 已先翻转该复选框，这里直接采用当前各框状态
        codes = list(self._gf_vars)
        selected = {c for c, var in self._gf_vars.items() if var.get()}
        self._gf_apply(selected, codes)

    def _gf_apply(self, selected: set[str], codes: list[str]):
        all_selected = selected >= set(codes)
        self.group_filter = None if all_selected else set(selected)
        for code, var in self._gf_vars.items():
            var.set(code in selected)
        if self._gf_all_var is not None:
            checked = len(selected)
            self._gf_all_var.set(
                1 if checked == len(codes) else (0 if checked == 0 else -1))
        self._apply_filter()

    def _close_group_popup(self):
        if self.group_filter_popup is not None:
            self.group_filter_popup.destroy()
            self.group_filter_popup = None
            self._gf_vars = {}
            self._gf_all_var = None

    def _on_root_button(self, event):
        if self.group_filter_popup is None:
            return
        if event.widget is self.group_filter_button:
            return
        self._close_group_popup()

    def _on_root_configure(self, event):
        if event.widget is self and self.group_filter_popup is not None:
            self._close_group_popup()

    def _on_root_unmap(self, event):
        if event.widget is self and self.group_filter_popup is not None:
            self._close_group_popup()

    def _checked(self) -> list[MeterRow]:
        return [row for row in self.rows if row.checked.get()]

    def _save_csv(self) -> bool:
        try:
            store.save(MAP_PATH, self.meters)
            return True
        except Exception as exc:
            dialogs.show_error(self, "保存失败", f"无法写入 {MAP_PATH}：\n{exc}")
            return False

    def _refresh_duplicates(self):
        for address in store.recompute_duplicates(self.meters):
            self.append_log(f"清单：地址重复 {address}")

    # ---------------------------------------------------------- 连接
    def _connect(self):
        if self.busy:
            self._notify_busy()
            return
        if not (self.cfg.get("PORT") or "").strip():
            self.status_var.set("未配置串口")
            messagebox.showinfo("未配置串口", "请先在“设置”中选择串口。",
                                parent=self)
            self._settings()
            return
        self.conn_state = "connecting"
        self.conn_label.configure(text="● 连接中…", foreground="#8a5a00")
        self._update_controls()
        self.bus.connect(self.cfg)

    def _disconnect(self):
        if self.busy:
            self._notify_busy()
            return
        self.bus.disconnect()

    def _settings(self):
        if self.busy:
            self._notify_busy()
            return
        dialog = SettingsDialog(self, self.cfg)
        self.wait_window(dialog)
        if dialog.result is None:
            return
        old = dict(self.cfg)
        self.cfg.update(dialog.result)
        self.protect = config.normalize_group(self.cfg.get("PROTECT_GROUP", "00"))
        self.trip = config.normalize_group(self.cfg.get("TRIP_GROUP", "AA"))
        self.groups = config.ensure_groups(self.groups, self.protect, self.trip)
        self.cfg["GROUPS"] = ",".join(self.groups)
        try:
            config.save_env(self.cfg)
        except OSError as exc:
            dialogs.show_error(self, "保存配置失败", str(exc))
            return
        self._prune_group_filter()
        self._apply_filter()
        for row in self.rows:
            row.protect = self.protect
            row.trip = self.trip
            row.set_group(row.meter.group)
        self.port_label.configure(text=self._port_text())
        self.append_log("配置已保存")
        link_keys = ("PORT", "BAUD", "PARITY", "TX_KEY", "RETRIES",
                     "COEXIST_PER_WINDOW", "COEXIST_TXN_WAIT")
        if any(old.get(k) != self.cfg.get(k) for k in link_keys):
            if self.connected or self.conn_state == "connecting":
                self.connected = False
                self.conn_state = "connecting"
                self.conn_label.configure(text="● 重连中…",
                                          foreground="#8a5a00")
                self._update_controls()
                self.bus.connect(self.cfg)
            else:
                self._connect()

    def _group_settings(self):
        usage = {}
        for meter in self.meters:
            if meter.group != "--":
                usage[meter.group] = usage.get(meter.group, 0) + 1
        dialog = dialogs.GroupDialog(self, self.groups, self.protect,
                                     self.trip, usage)
        self.wait_window(dialog)
        if dialog.result is None:
            return
        groups = config.ensure_groups(dialog.result, self.protect, self.trip)
        if groups == self.groups:
            self.status_var.set("分组列表未变化")
            return
        self.groups = groups
        self.cfg["GROUPS"] = ",".join(groups)
        try:
            config.save_env(self.cfg)
        except OSError as exc:
            dialogs.show_error(self, "保存配置失败", str(exc))
            return
        self._prune_group_filter()
        self._apply_filter()
        self.append_log("分组列表：" + "、".join(groups))
        self.status_var.set("分组列表已保存")

    def _cancel_task(self):
        if not self.busy:
            return
        self.status_var.set("正在取消，等待当前天窗结束 …")
        self.bus.cancel_current()

    def _toggle_passive(self):
        if self.busy:
            self._notify_busy()
            return
        if not self.connected:
            self.status_var.set("串口未连接，请先连接")
            return
        self.passive_pending = True
        self.passive_button.configure(state="disabled")
        self.bus.set_passive(not self.passive)

    def _on_passive(self, data: dict):
        state = data.get("state")
        self.passive_pending = False
        detail = data.get("detail") or ""
        if state == "on":
            self.passive = True
            self.passive_button.configure(text="退出被动刷新",
                                          style="PassiveOn.TButton")
            self.status_var.set(detail or "被动刷新中")
        elif state == "off":
            self.passive = False
            self.passive_button.configure(text="被动刷新", style="TButton")
            self.status_var.set(detail or "被动刷新已关闭")
        else:
            self.passive = False
            self.passive_button.configure(text="被动刷新", style="TButton")
            self.status_var.set(detail or "被动刷新启动失败")
            if detail:
                self.append_log(detail, passive=True)
        self._update_controls()

    def _notify_busy(self):
        self.status_var.set("任务进行中，请等待完成或点击“取消任务”")

    def _ensure_ready(self) -> bool:
        if self.busy:
            self._notify_busy()
            return False
        if not self.connected:
            self.status_var.set("串口未连接，请先连接")
            return False
        return True

    def _update_controls(self):
        ready = self.connected and not self.busy
        state = "normal" if ready else "disabled"
        for button in self.action_buttons:
            button.configure(state=state)
        edit_state = "normal" if not self.busy else "disabled"
        for button in self.edit_buttons:
            button.configure(state=edit_state)
        self.connect_button.configure(
            state="normal" if (not self.connected and not self.busy
                               and self.conn_state != "connecting")
            else "disabled")
        self.disconnect_button.configure(
            state="normal" if self.connected and not self.busy else "disabled")
        self.cancel_button.configure(
            state="normal" if self.busy else "disabled")
        self.passive_button.configure(
            state="normal" if ready and not self.passive_pending
            else "disabled")

    # ---------------------------------------------------------- 任务提交
    def _make_target(self, meter: Meter) -> Target | None:
        if not meter.address_ok:
            dialogs.show_error(self, "地址无效",
                               f"{meter.name} 的地址无效：{meter.address}")
            return None
        if meter.duplicate:
            dialogs.show_error(
                self, "地址重复",
                f"{meter.name} 的地址 {meter.address} 在清单中重复，"
                "请先修正清单再操作。")
            return None
        return Target(meter.address, meter.name, meter.group)

    def _collect_targets(self, rows):
        targets, skipped = [], []
        for row in rows:
            meter = row.meter
            if not meter.address_ok:
                skipped.append(f"{meter.name}(地址无效)")
            elif meter.duplicate:
                skipped.append(f"{meter.name}(地址重复)")
            else:
                targets.append(Target(meter.address, meter.name, meter.group))
        return targets, skipped

    @staticmethod
    def _skip_note(skipped) -> str:
        if not skipped:
            return ""
        preview = "、".join(skipped[:5])
        if len(skipped) > 5:
            preview += " …"
        return f"\n\n已跳过 {len(skipped)} 块：{preview}"

    def _start(self, task: Task):
        if self.busy:
            self._notify_busy()
            return
        if not self.connected:
            self.status_var.set("串口未连接，请先连接")
            return
        self.task_seq += 1
        task.task_id = self.task_seq
        self.busy = task
        self.refreshing.clear()
        if task.kind == tasks.KIND_REFRESH:
            for target in task.targets:
                row = self.row_by_address.get(target.address)
                if row is not None:
                    row.set_refreshing(True)
                    self.refreshing.add(target.address)
        self.progress.configure(maximum=max(1, len(task.targets)), value=0)
        self.status_var.set(f"{task.label}：已提交，等待主站空窗 …")
        self._update_controls()
        self.bus.submit(task)

    def _single(self, meter: Meter, kind: str, **kwargs) -> bool:
        target = self._make_target(meter)
        if target is None:
            return False
        self._start(Task(kind=kind, targets=[target], **kwargs))
        return True

    def _refresh(self, meter: Meter):
        if not self._ensure_ready():
            return
        self._single(meter, tasks.KIND_REFRESH,
                     label=f"刷新 {meter.name}")

    def _info(self, meter: Meter):
        if not self._ensure_ready():
            return
        self._single(meter, tasks.KIND_INFO,
                     label=f"查询 {meter.name}")

    def _trip(self, meter: Meter):
        if not self._ensure_ready():
            return
        if not dialogs.confirm(
                self, "单播拉闸",
                f"{meter.name}  {meter.address}\n\n"
                "单播 1A 会绕过保电组，继电器约 10-12 s 后断开。\n"
                "确认对该表执行拉闸？"):
            return
        self._single(meter, tasks.KIND_TRIP, followup=True,
                     label=f"拉闸 {meter.name}")

    def _close(self, meter: Meter):
        if not self._ensure_ready():
            return
        if not dialogs.confirm(
                self, "单播合闸",
                f"{meter.name}  {meter.address}\n\n"
                "单播 1C 会恢复该表负载，继电器约 12 s 内闭合。\n"
                "确认对该表执行合闸？"):
            return
        self._single(meter, tasks.KIND_CLOSE, followup=True,
                     label=f"合闸 {meter.name}")

    def _set_group(self, meter: Meter):
        if not self._ensure_ready():
            return
        group = dialogs.ask_group(self, meter.group, self.groups)
        if not group:
            return
        if not dialogs.confirm(
                self, "设置保电组",
                f"{meter.name}  {meter.address}\n\n"
                f"广播分组号 {meter.group} → {group}。\n"
                "程序会读参数块、只改 byte[2]、写入并回读校验。确认写入？"):
            return
        self._single(meter, tasks.KIND_SET_GROUP, group=group,
                     label=f"设组 {meter.name} → {group}")

    def _monitor(self, meter: Meter):
        if not self._ensure_ready():
            return
        target = self._make_target(meter)
        if target is None:
            return
        self._start(Task(kind=tasks.KIND_MONITOR, targets=[target],
                         label=f"监测 {meter.name}"))

    # ---------------------------------------------------------- 批量
    def _batch(self, kind: str):
        if not self._ensure_ready():
            return
        rows = self._checked()
        if not rows:
            self.status_var.set("请先勾选要操作的电表")
            return
        targets, skipped = self._collect_targets(rows)
        if not targets:
            dialogs.show_error(
                self, "无法执行",
                "勾选行中没有可用电表。" + self._skip_note(skipped))
            return
        note = self._skip_note(skipped)
        count = len(targets)
        if kind == tasks.KIND_REFRESH:
            if not dialogs.confirm(
                    self, "批量刷新",
                    f"对勾选的 {count} 块表发送 F9010100 组合读，"
                    "刷新电能与继电器状态。\n是否继续？" + note):
                return
            label = f"批量刷新 {count} 块"
        elif kind == tasks.KIND_TRIP:
            preview = "、".join(f"{t.name}" for t in targets[:6])
            if count > 6:
                preview += " …"
            if not dialogs.confirm(
                    self, "批量单播拉闸",
                    f"将对 {count} 块表逐一发送单播 1A：\n{preview}\n\n"
                    "单播绕过保电组，会直接影响用户用电。\n"
                    "确认执行？" + note):
                return
            label = f"批量拉闸 {count} 块"
        else:
            preview = "、".join(f"{t.name}" for t in targets[:6])
            if count > 6:
                preview += " …"
            if not dialogs.confirm(
                    self, "批量单播合闸",
                    f"将对 {count} 块表逐一发送单播 1C：\n{preview}\n\n"
                    "确认执行？" + note):
                return
            label = f"批量合闸 {count} 块"
        self._start(Task(kind=kind, targets=targets, label=label))

    def _batch_group(self):
        if not self._ensure_ready():
            return
        rows = self._checked()
        if not rows:
            self.status_var.set("请先勾选要改组的电表")
            return
        targets, skipped = self._collect_targets(rows)
        if not targets:
            dialogs.show_error(
                self, "无法执行",
                "勾选行中没有可用电表。" + self._skip_note(skipped))
            return
        current_groups = {t.group for t in targets}
        current = (next(iter(current_groups))
                   if len(current_groups) == 1 else "--")
        group = dialogs.ask_group(self, current, self.groups)
        if not group:
            return
        count = len(targets)
        preview = "、".join(t.name for t in targets[:6])
        if count > 6:
            preview += " …"
        if not dialogs.confirm(
                self, "批量设置保电组",
                f"将对勾选的 {count} 块表把广播分组号改为 {group}：\n"
                f"{preview}\n\n"
                "程序会逐表读参数块、只改 byte[2]、写入并回读校验。\n"
                "确认写入？" + self._skip_note(skipped)):
            return
        self._start(Task(kind=tasks.KIND_SET_GROUP, targets=targets,
                         group=group,
                         label=f"批量设组 {count} 块 → {group}"))

    def _refresh_group(self):
        if not self._ensure_ready():
            return
        targets, skipped = [], []
        for meter in self.meters:
            if not meter.address_ok:
                skipped.append(f"{meter.name}(地址无效)")
            elif meter.duplicate:
                skipped.append(f"{meter.name}(地址重复)")
            else:
                targets.append(Target(meter.address, meter.name, meter.group))
        if not targets:
            dialogs.show_error(
                self, "无法执行",
                "清单中没有可用电表。" + self._skip_note(skipped))
            return
        if not dialogs.confirm(
                self, "刷新分组",
                f"对清单中 {len(targets)} 块表逐块读取 F9030100 "
                "保电状态字（byte[2]）。\n"
                "实际组号与清单不一致时会立即写回 map.csv。\n"
                "每块表需要主站窗口，耗时较长。确认执行？"
                + self._skip_note(skipped)):
            return
        self._start(Task(kind=tasks.KIND_REFRESH_GROUP, targets=targets,
                         label=f"刷新分组 {len(targets)} 块"))

    def _broadcast(self, action: str):
        if not self._ensure_ready():
            return
        rows = self._checked()
        fallback = self.trip if action == "trip" else self.protect
        default = rows[0].meter.group if len(rows) == 1 else fallback
        if default not in self.groups:
            default = fallback

        def affected(group: str) -> int:
            return len({m.address for m in self.meters
                        if m.address_ok and m.group == group})

        group = dialogs.confirm_broadcast(self, action, self.groups,
                                          default, affected)
        if not group:
            return
        self._start(Task(kind=tasks.KIND_BROADCAST, group=group,
                         action=action,
                         label=f"广播{'拉闸' if action == 'trip' else '合闸'}"))

    # ---------------------------------------------------------- 增删改
    def _add_meter(self):
        if self.busy:
            self._notify_busy()
            return
        value = dialogs.edit_meter(self, self.protect, self.trip, self.groups)
        if not value:
            return
        if store.find(self.meters, value["address"]):
            dialogs.show_error(self, "地址重复",
                               f"地址 {value['address']} 已存在，不能重复添加。")
            return
        self.meters.append(Meter(**value))
        self._refresh_duplicates()
        if self._save_csv():
            self._rebuild_rows()
            self.status_var.set(f"已添加 {value['name']}")

    def _edit_selected(self):
        if self.busy:
            self._notify_busy()
            return
        rows = self._checked()
        if len(rows) != 1:
            self.status_var.set("请勾选且只勾选一块电表再编辑")
            return
        meter = rows[0].meter
        value = dialogs.edit_meter(self, self.protect, self.trip, self.groups,
                                   meter)
        if not value:
            return
        other = store.find(self.meters, value["address"])
        if other is not None and other is not meter:
            dialogs.show_error(self, "地址重复",
                               f"地址 {value['address']} 已存在：{other.name}")
            return
        meter.name, meter.address = value["name"], value["address"]
        meter.address_ok = p.validate_address(value["address"]) is not None
        meter.group, meter.note = value["group"], value["note"]
        self._refresh_duplicates()
        if self._save_csv():
            self._rebuild_rows()
            self.status_var.set(f"已保存 {meter.name}")

    def _delete_selected(self):
        if self.busy:
            self._notify_busy()
            return
        rows = self._checked()
        if not rows:
            self.status_var.set("请先勾选要删除的电表")
            return
        names = "、".join(row.meter.name for row in rows[:8])
        if len(rows) > 8:
            names += " …"
        if not dialogs.confirm(
                self, "删除电表",
                f"从 map.csv 删除 {len(rows)} 行：\n{names}\n\n"
                "只删除清单，不会操作现场电表。确认删除？"):
            return
        removed = {id(row.meter) for row in rows}
        self.meters = [meter for meter in self.meters
                       if id(meter) not in removed]
        self._refresh_duplicates()
        if self._save_csv():
            self._rebuild_rows()
            self.status_var.set(f"已删除 {len(rows)} 块")

    def _import_csv(self):
        if self.busy:
            self._notify_busy()
            return
        path = filedialog.askopenfilename(
            parent=self, title="导入电表清单",
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")])
        if not path:
            return
        report = store.load(path)
        if not report.meters:
            dialogs.show_error(self, "导入失败", "文件中没有可识别的电表行。")
            return
        replace = messagebox.askyesnocancel(
            "导入方式",
            f"识别到 {len(report.meters)} 块电表。\n\n"
            "是：替换当前清单\n"
            "否：合并（已存在地址跳过）\n"
            "取消：不导入", parent=self)
        if replace is None:
            return
        if replace:
            for dialog in list(self.query_dialogs.values()):
                if dialog.winfo_exists():
                    dialog.destroy()
            self.query_dialogs.clear()
            self.meters = report.meters
            added = len(self.meters)
        else:
            added = 0
            existing = {m.address for m in self.meters if m.address_ok}
            for meter in report.meters:
                if meter.address_ok and meter.address in existing:
                    continue
                self.meters.append(meter)
                existing.add(meter.address)
                added += 1
        self._refresh_duplicates()
        if self._save_csv():
            self._rebuild_rows()
            self.status_var.set(f"导入完成：新增/载入 {added} 块")
            for warning in report.warnings:
                self.append_log("导入：" + warning)

    # ---------------------------------------------------------- 事件
    def _pump_events(self):
        while True:
            try:
                event = self.bus.events.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_event(event.kind, event.data)
            except Exception as exc:
                self.append_log(f"事件处理异常（{event.kind}）：{exc}")
        self.after(80, self._pump_events)

    def _handle_event(self, kind: str, data: dict):
        if kind == "conn":
            self._on_conn(data)
        elif kind == "log":
            self.append_log(data.get("text", ""),
                            passive=data.get("channel") == "passive")
        elif kind == "task_start":
            self._on_task_start(data)
        elif kind == "task_progress":
            self._on_task_progress(data)
        elif kind == "task_done":
            self._on_task_done(data)
        elif kind == "meter":
            self._on_meter(data)
        elif kind == "query_begin":
            self._on_query_begin(data)
        elif kind == "query_item":
            self._on_query_item(data)
        elif kind == "query_done":
            self._on_query_done(data)
        elif kind == "group_done":
            self._on_group_done(data)
        elif kind == "group_read":
            self._on_group_read(data)
        elif kind == "action":
            self._on_action(data)
        elif kind == "broadcast_done":
            self._on_broadcast_done(data)
        elif kind == "monitor_start":
            self._on_monitor_start(data)
        elif kind == "monitor":
            self._on_monitor(data)
        elif kind == "monitor_done":
            self._on_monitor_done(data)
        elif kind == "passive":
            self._on_passive(data)

    def _on_conn(self, data: dict):
        state = data.get("state")
        detail = data.get("detail", "")
        self.conn_state = state
        if state == "connected":
            self.connected = True
            self.conn_label.configure(text="● 已连接", foreground="#1b5e20")
            self.status_var.set(detail)
        elif state == "connecting":
            self.connected = False
            self.conn_label.configure(text="● 连接中…", foreground="#8a5a00")
            self.status_var.set(detail)
        elif state == "error":
            self.connected = False
            self.conn_label.configure(text="● 连接失败", foreground="#b00020")
            self.status_var.set(detail)
            self.append_log("连接失败：" + detail)
        else:
            self.connected = False
            self.conn_label.configure(text="● 未连接", foreground="#b00020")
            self.status_var.set(detail or "串口未连接")
        self._update_controls()

    def _on_task_start(self, data: dict):
        total = max(1, data.get("total") or 1)
        self.progress.configure(maximum=total, value=0)
        self.status_var.set(f"{self.busy.label if self.busy else '任务'}"
                            "：任务已开始")

    def _on_task_progress(self, data: dict):
        done = data.get("done") or 0
        total = max(1, data.get("total") or 1)
        self.progress.configure(maximum=total, value=done)
        message = data.get("message") or ""
        if message:
            self.status_var.set(message)

    def _on_task_done(self, data: dict):
        summary = data.get("summary", "")
        ok = data.get("ok")
        task = self.busy
        self.busy = None
        for address in self.refreshing:
            row = self.row_by_address.get(address)
            if row is not None:
                row.set_refreshing(False)
        self.refreshing.clear()
        if task is not None and task.kind == tasks.KIND_MONITOR:
            window = self.monitor_window
            self.monitor_window = None
            if window is not None and window.winfo_exists():
                window.closed = True
                window.destroy()
        self.progress.configure(value=0)
        self.status_var.set(summary)
        self.append_log(("完成：" if ok else "结束：") + summary)
        self._update_controls()

    def _on_meter(self, data: dict):
        address = data.get("address")
        row = self.row_by_address.get(address)
        if row is None:
            return
        error = data.get("error") or ""
        row.update_runtime(energy=data.get("energy"),
                           relay=data.get("relay"),
                           code=data.get("relay_code", ""),
                           updated=data.get("updated"),
                           error=error)
        self._update_counts()
        if data.get("source") == "passive" and not error:
            self.append_log(f"被动刷新 {row.meter.name} {address}："
                            f"{data.get('energy') or '—'}，"
                            f"{data.get('relay') or '—'}", passive=True)
        if error:
            self.append_log(f"{row.meter.name} {address}：{error}")

    def _single_info(self) -> bool:
        return (self.busy is not None
                and self.busy.kind == tasks.KIND_INFO
                and len(self.busy.targets) == 1)

    def _on_query_begin(self, data: dict):
        address = data.get("address")
        if not self._single_info():
            return
        meter = store.find(self.meters, address)
        if meter is None:
            return
        dialog = self.query_dialogs.get(address)
        if dialog is not None and dialog.winfo_exists():
            dialog.lift()
            dialog.focus_force()
            return
        dialog = QueryDialog(self, meter)
        self.query_dialogs[address] = dialog

    def _on_query_item(self, data: dict):
        if not self._single_info():
            return
        dialog = self.query_dialogs.get(data.get("address"))
        if dialog is None or not dialog.winfo_exists():
            return
        dialog.add_item(data.get("di"), data.get("name", ""),
                        data.get("status", ""), data.get("value", ""),
                        data.get("detail", ""), data.get("raw", ""))

    def _on_query_done(self, data: dict):
        address = data.get("address")
        group = data.get("group")
        meter = store.find(self.meters, address)
        if group and meter is not None and meter.group != group:
            old = meter.group
            if self._sync_group(meter, group):
                self.append_log(f"{data.get('name')} {address}：组号 "
                                f"{old} → {group}，已写回 map.csv")
            else:
                self.append_log(f"{data.get('name')} {address}：组号 "
                                f"{old} → {group} 写回失败")
        csv_group = meter.group if meter is not None \
            else data.get("csv_group", "--")
        if not self._single_info():
            return
        dialog = self.query_dialogs.get(address)
        if dialog is not None and dialog.winfo_exists():
            dialog.finish(group, csv_group,
                          data.get("ok_items", 0), data.get("total_items", 0))

    def _sync_group(self, meter: Meter, group: str) -> bool:
        if meter not in self.meters:
            return False
        row = self.row_by_address.get(meter.address)
        old = meter.group
        if group == old:
            return True
        meter.group = group
        if row is not None:
            row.set_group(group)
        if self._save_csv():
            self.status_var.set(f"{meter.name} 组号已同步为 {group}")
            self._apply_filter()
            return True
        meter.group = old
        if row is not None:
            row.set_group(old)
        return False

    def _on_group_done(self, data: dict):
        address = data.get("address")
        row = self.row_by_address.get(address)
        if not data.get("ok"):
            self.append_log(f"{data.get('name')} 设组失败：{data.get('detail')}")
            if self.busy is not None and len(self.busy.targets) == 1:
                dialogs.show_error(self, "设组失败", data.get("detail", ""))
            return
        if row is None:
            self.append_log(f"{data.get('name')} 设组成功，但清单中已无该行")
            return
        old = row.meter.group
        row.meter.group = data.get("group", old)
        row.set_group(row.meter.group)
        if self._save_csv():
            self.append_log(f"{data.get('name')} 设组成功：{data.get('detail')}")
        else:
            row.meter.group = old
            row.set_group(old)
        self._apply_filter()

    def _on_group_read(self, data: dict):
        address = data.get("address")
        row = self.row_by_address.get(address)
        if row is None:
            return
        if not data.get("ok"):
            self.append_log(f"{data.get('name')} 读分组失败："
                            f"{data.get('detail')}")
            return
        group = data.get("group", "")
        old = row.meter.group
        if group == old:
            self.append_log(f"{data.get('name')} 组号一致：{group}")
        elif self._sync_group(row.meter, group):
            self.append_log(f"{data.get('name')} 组号 {old} → {group}，"
                            "已写回 map.csv")
        else:
            self.append_log(f"{data.get('name')} 组号 {old} → {group} "
                            "写回失败")
        if group not in self.groups:
            self.append_log(f"组 {group} 不在分组列表，"
                            "可在顶部“分组设置”中添加")

    def _on_action(self, data: dict):
        name = data.get("name")
        action = "拉闸" if data.get("action") == tasks.KIND_TRIP else "合闸"
        status = data.get("status")
        detail = data.get("detail", "")
        self.append_log(f"{name} {action}：{tasks.status_text(status)}，{detail}")
        if status not in ("ok", "late") and self.busy is not None \
                and len(self.busy.targets) == 1:
            dialogs.show_error(self, f"{action}未接受", detail)
        elif self.busy is not None and len(self.busy.targets) == 1:
            self.status_var.set(f"{name} {action}命令已接受，等待状态跟踪 …")

    def _on_broadcast_done(self, data: dict):
        action = "拉闸" if data.get("action") == "trip" else "合闸"
        group = data.get("group")
        details = "\n".join(data.get("details") or [])
        if data.get("ok"):
            messagebox.showinfo(
                "广播已发送",
                f"广播{action} N2={group} 已连发 2 遍。\n\n"
                "广播无逐表应答，请用“刷新”或“查询”核对目标表状态。"
                + (f"\n\n{details}" if details else ""), parent=self)
        else:
            messagebox.showwarning(
                "广播未完成",
                f"广播{action} N2={group} 未完成：\n{details}",
                parent=self)

    def _on_monitor_start(self, data: dict):
        address = data.get("address")
        meter = store.find(self.meters, address)
        if meter is None:
            return
        if self.monitor_window is not None \
                and self.monitor_window.winfo_exists():
            self.monitor_window.destroy()
        self.monitor_window = MonitorWindow(self, meter, self._stop_monitor)

    def _on_monitor(self, data: dict):
        window = self.monitor_window
        if window is None or not window.winfo_exists() or window.closed:
            return
        window.update_item(data.get("di"), data.get("status", ""),
                           data.get("value", ""), data.get("ts", ""))

    def _on_monitor_done(self, _data: dict):
        window = self.monitor_window
        self.monitor_window = None
        if window is not None and window.winfo_exists():
            window.closed = True
            window.destroy()

    def _stop_monitor(self):
        if self.busy and self.busy.kind == tasks.KIND_MONITOR:
            self.status_var.set("正在停止监测 …")
            self.bus.cancel_current()

    # ---------------------------------------------------------- 日志
    def append_log(self, text: str, passive: bool = False):
        if not text:
            return
        import time as _time
        line = f"{_time.strftime('%H:%M:%S')}  {text}"
        buffer = self.passive_logs if passive else self.logs
        buffer.append(line)
        text_widget = self.passive_text if passive else self.log_text
        if text_widget is not None and self.log_window is not None \
                and self.log_window.winfo_exists():
            text_widget.configure(state="normal")
            text_widget.insert("end", line + "\n")
            text_widget.see("end")
            text_widget.configure(state="disabled")

    def _log_pane(self, paned, title: str, lines, height: int):
        box = ttk.Frame(paned)
        ttk.Label(box, text=title, foreground="#33475b").pack(anchor="w")
        inner = ttk.Frame(box)
        inner.pack(fill="both", expand=True)
        text = tk.Text(inner, wrap="none", font=("Consolas", 9),
                       height=height)
        scroll = ttk.Scrollbar(inner, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        text.insert("end", "\n".join(lines) + "\n")
        text.see("end")
        text.configure(state="disabled")
        paned.add(box, weight=height)
        return text

    def _show_log(self):
        if self.log_window is not None and self.log_window.winfo_exists():
            self.log_window.lift()
            return
        win = tk.Toplevel(self)
        win.title("运行日志")
        win.geometry("760x600")
        win.transient(self)
        paned = ttk.Panedwindow(win, orient="vertical")
        paned.pack(fill="both", expand=True, padx=8, pady=8)
        self.log_text = self._log_pane(paned, "主日志", self.logs, 14)
        self.passive_text = self._log_pane(paned, "被动日志",
                                           self.passive_logs, 6)
        self.log_window = win

    # ---------------------------------------------------------- 退出
    def _on_close(self):
        if self.busy:
            if not messagebox.askyesno(
                    "退出", "任务进行中，退出会中断当前操作。确定退出？",
                    parent=self):
                return
        self.bus.shutdown()
        self.bus.join(timeout=2.0)
        self.destroy()
