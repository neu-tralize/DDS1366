# -*- coding: utf-8 -*-
"""串口工作线程：唯一持有 Link/CoexistScheduler/Client，GUI 通过队列交互。"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass

from dds1366 import protocol as p
from dds1366.client import OK_STATUS, Client
from dds1366.link import Link, SerialConfig
from dds1366.scheduler import (CoexistConfig, CoexistScheduler, Request,
                               RequestQueue, Result)

from . import tasks
from .tasks import Target, Task

DUMMY_ADDRESS = "000000000001"


@dataclass
class Event:
    kind: str
    data: dict


class BusWorker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="CoManageBus")
        self.cmds: queue.Queue = queue.Queue()
        self.events: queue.Queue = queue.Queue()
        self._stop_requested = threading.Event()
        self.cancel = threading.Event()
        self.link: Link | None = None
        self.scheduler: CoexistScheduler | None = None
        self.client: Client | None = None
        self.passive = False

    # ---------------------------------------------------------- 外部接口
    def connect(self, cfg: dict):
        self.cmds.put(("connect", cfg))

    def disconnect(self):
        self.cmds.put(("disconnect", None))

    def submit(self, task: Task):
        self.cmds.put(("task", task))

    def set_passive(self, enabled: bool):
        self.cmds.put(("passive", bool(enabled)))

    def cancel_current(self):
        self.cancel.set()

    def shutdown(self):
        self._stop_requested.set()
        self.cancel.set()
        self.cmds.put(("shutdown", None))

    def ready(self) -> bool:
        return self.client is not None

    # ---------------------------------------------------------- 线程主体
    def run(self):
        while not self._stop_requested.is_set():
            try:
                kind, payload = self.cmds.get(timeout=0.05 if self.passive else 0.2)
            except queue.Empty:
                if self.passive:
                    self._pump_passive()
                continue
            if kind == "connect":
                self._connect(payload)
            elif kind == "disconnect":
                self._disconnect(announce=True)
            elif kind == "task":
                self._run_task(payload)
            elif kind == "passive":
                self._set_passive(payload)
            elif kind == "shutdown":
                break
        self._disconnect(announce=False)

    def _emit(self, kind: str, **data):
        self.events.put(Event(kind, data))

    def _log(self, text: str, passive: bool = False):
        self._emit("log", text=str(text),
                   channel="passive" if passive else "main")

    def _should_stop(self) -> bool:
        return self._stop_requested.is_set() or self.cancel.is_set()

    # ---------------------------------------------------------- 连接
    def _connect(self, cfg: dict):
        self._disconnect(announce=False)
        port = (cfg.get("PORT") or "").strip()
        if not port:
            self._emit("conn", state="error", detail="未配置串口，请先在设置中选择")
            return
        baud = _int(cfg, "BAUD", 2400)
        parity = (cfg.get("PARITY") or "E").upper()
        tx_key = (cfg.get("TX_KEY") or "rts").lower()
        retries = _int(cfg, "RETRIES", 2)
        self._emit("conn", state="connecting",
                   detail=f"{port} {baud} 8{parity}1")
        try:
            link = Link(SerialConfig(port, baud, parity, tx_key))
        except Exception as exc:
            self._emit("conn", state="error", detail=f"打开串口失败: {exc}")
            return
        config = CoexistConfig(
            per_window=max(1, min(3, _int(cfg, "COEXIST_PER_WINDOW", 3))),
            txn_wait=max(3.0, _float(cfg, "COEXIST_TXN_WAIT", 30.0)),
            full_access=True,
        )
        scheduler = CoexistScheduler(
            link, p.wire_addr_of(DUMMY_ADDRESS), config=config, log=self._log)
        scheduler.stop_check = self._should_stop
        try:
            client = Client(scheduler, DUMMY_ADDRESS, retries=retries)
        except Exception as exc:
            link.close()
            self._emit("conn", state="error", detail=f"初始化主站失败: {exc}")
            return
        self.link, self.scheduler, self.client = link, scheduler, client
        self._emit("conn", state="connected",
                   detail=f"{port} {baud} 8{parity}1，每窗最多 "
                          f"{config.per_window} 次，等窗 {config.txn_wait:g}s")
        self._log(f"串口已连接 {port} {baud} 8{parity}1（共存窗口注入，全功能白名单）")

    def _disconnect(self, announce: bool):
        had = self.link is not None
        was_passive = self.passive
        self.passive = False
        if self.scheduler is not None:
            self.scheduler.observer.on_frame = None
        if self.link is not None:
            self.link.close()
        self.link = self.scheduler = self.client = None
        if was_passive:
            self._emit("passive", state="off",
                       detail="串口已断开，被动刷新已停止")
        if announce or had:
            self._emit("conn", state="disconnected", detail="串口未连接")

    # ---------------------------------------------------------- 被动监听
    def _set_passive(self, enabled: bool):
        if enabled and (self.link is None or self.scheduler is None):
            self.passive = False
            self._emit("passive", state="error", detail="串口未连接，无法被动刷新")
            return
        self.passive = bool(enabled)
        if self.scheduler is not None:
            self.scheduler.observer.on_frame = (
                self._on_passive_frame if self.passive else None)
        if self.passive:
            self._emit("passive", state="on", detail="被动刷新：监听主站查询")
            self._log("被动刷新已开启：只监听总线，不发送任何帧", passive=True)
        else:
            self._emit("passive", state="off", detail="被动刷新已关闭")
            self._log("被动刷新已关闭", passive=True)

    def _pump_passive(self):
        if self.link is None or self.scheduler is None:
            return
        try:
            self.scheduler.observer.pump(0.05)
        except Exception as exc:
            self.passive = False
            self.scheduler.observer.on_frame = None
            self._emit("passive", state="error",
                       detail=f"被动监听中断：{exc}")

    def _on_passive_frame(self, frame: p.Frame):
        if not self.passive:
            return
        try:
            item = tasks.combo_from_frame(frame)
            if item is None:
                return
            wire_addr, energy, relay, code = item
            address = p.validate_address(wire_addr)
            if address is None:
                return
        except Exception as exc:
            # 解析异常不能抛回任务循环，否则会中断正在执行的任务
            self._log(f"被动刷新解析异常：{exc}", passive=True)
            return
        self._emit("meter", address=address, energy=energy, relay=relay,
                   relay_code=code, updated=time.strftime("%H:%M:%S"),
                   error="", source="passive")

    # ---------------------------------------------------------- 任务入口
    def _run_task(self, task: Task):
        if self.client is None or self.scheduler is None:
            self._emit("task_done", task_id=task.task_id, task_kind=task.kind,
                       ok=False, summary="串口未连接")
            return
        self.cancel.clear()
        self._emit("task_start", task_id=task.task_id, task_kind=task.kind,
                   total=len(task.targets), label=task.label)
        ok, summary = False, "未执行"
        try:
            if task.kind == tasks.KIND_REFRESH:
                ok, summary = self._run_refresh(task)
            elif task.kind == tasks.KIND_INFO:
                ok, summary = self._run_info(task)
            elif task.kind in (tasks.KIND_TRIP, tasks.KIND_CLOSE):
                ok, summary = self._run_action(task)
            elif task.kind == tasks.KIND_SET_GROUP:
                ok, summary = self._run_set_group(task)
            elif task.kind == tasks.KIND_REFRESH_GROUP:
                ok, summary = self._run_group_refresh(task)
            elif task.kind == tasks.KIND_BROADCAST:
                ok, summary = self._run_broadcast(task)
            elif task.kind == tasks.KIND_MONITOR:
                ok, summary = self._run_monitor(task)
            else:
                summary = f"未知任务 {task.kind}"
        except Exception as exc:
            self._log(f"任务异常：{exc}")
            summary = f"任务异常：{exc}"
        finally:
            self.cancel.clear()
            self._emit("task_done", task_id=task.task_id, task_kind=task.kind,
                       ok=ok, summary=summary)

    # ---------------------------------------------------------- 公共步骤
    def _select_target(self, target: Target) -> str | None:
        address = p.validate_address(target.address)
        if address is None:
            self._log(f"地址不合法，跳过：{target.name} / {target.address}")
            return None
        self.client.set_address(address)
        return address

    def _read_request(self, di: int) -> Request:
        return Request(p.build_read(self.client.aw, di), f"读 {di:08X}",
                       (0x91, 0xD1), retries=self.client.retries,
                       meta={"di": di})

    def _consume(self, queue_: RequestQueue, on_result):
        """逐窗推进队列，直到发完、取消或无主站窗口。"""
        stalls = 0
        while queue_ and not self._should_stop():
            before = len(queue_)
            windows_before = self.scheduler.stats["windows"]
            self.scheduler.consume_window(queue_, on_result=on_result)
            if len(queue_) < before:
                stalls = 0
                continue
            if self.scheduler.stats["windows"] > windows_before:
                stalls += 1
                if stalls >= 3:
                    break
                continue
            break
        if queue_:
            reason = "用户中断" if self._should_stop() else "未观测到主站窗口"
            status = "aborted" if self._should_stop() else "no_master"
            while queue_:
                request = queue_.pop()
                on_result(Result(request, status, detail=reason))

    def _batch_consume(self, queue_: RequestQueue, on_result):
        """批量期间授权队列中的全部目标地址，结束后恢复单地址白名单。"""
        wires = [req.target_wire for req in queue_.snapshot()]
        self.scheduler.set_allowed_targets(wires)
        try:
            self._consume(queue_, on_result)
        finally:
            self.scheduler.set_allowed_targets(None)

    def _result_text(self, result: Result) -> str:
        if result.status in OK_STATUS:
            return result.value or result.detail or "成功"
        if result.status == "err" and result.frame is not None:
            return p.err_desc(result.frame)
        return result.detail or tasks.status_text(result.status)

    def _partial_suffix(self) -> str:
        return "；已中断" if self._should_stop() else ""

    def _emit_combo(self, address: str, result: Result) -> bool:
        if result.status in OK_STATUS and result.payload is not None:
            energy, relay, code = tasks.combo_values(result.payload)
            if energy and relay:
                self._emit("meter", address=address,
                           energy=energy, relay=relay, relay_code=code,
                           updated=time.strftime("%H:%M:%S"), error="")
                return True
        self._emit("meter", address=address,
                   error=f"刷新失败：{self._result_text(result)}")
        return False

    def _sleep(self, seconds: float):
        end = time.monotonic() + max(0.0, seconds)
        while not self._should_stop():
            remain = end - time.monotonic()
            if remain <= 0:
                return
            time.sleep(min(0.2, remain))

    def _progress(self, task: Task, message: str):
        self._emit("task_progress", task_id=task.task_id,
                   done=task.done, total=len(task.targets), message=message)

    # ---------------------------------------------------------- 刷新
    def _run_refresh(self, task: Task):
        queue_ = RequestQueue()
        for target in task.targets:
            address = p.validate_address(target.address)
            if address is None:
                self._log(f"地址不合法，跳过：{target.name} / {target.address}")
                task.failed += 1
                task.done += 1
                continue
            wire = p.wire_addr_of(address)
            queue_.put(Request(
                p.build_read(wire, tasks.REFRESH_DI),
                f"读 {target.name} {address}", (0x91, 0xD1),
                retries=self.client.retries, target_wire=wire,
                meta={"di": tasks.REFRESH_DI, "address": address,
                      "name": target.name}))

        def on_result(result: Result):
            meta = result.request.meta
            self.client.decode_read(result, meta["di"])
            if self._emit_combo(meta["address"], result):
                task.ok += 1
            else:
                task.failed += 1
            task.done += 1
            self._progress(task, f"刷新 {meta['name']} {meta['address']}")

        self._batch_consume(queue_, on_result)
        return (task.failed == 0,
                f"刷新 {task.done} 块，成功 {task.ok}，失败 {task.failed}"
                + self._partial_suffix())

    # ---------------------------------------------------------- 信息查询
    def _run_info(self, task: Task):
        for target in task.targets:
            if self._should_stop():
                break
            address = self._select_target(target)
            if address is None:
                task.failed += 1
                task.done += 1
                continue
            self._progress(task, f"查询 {target.name} {address}")
            self._emit("query_begin", task_id=task.task_id,
                       address=address, name=target.name)
            queue_ = RequestQueue([
                Request(p.build_read(self.client.aw, di), f"读 {di:08X}",
                        (0x91, 0xD1), retries=self.client.retries,
                        meta={"di": di})
                for _, di in tasks.INFO_DIS
            ])
            state = {"ok": 0, "total": 0, "group": None}

            def on_result(result: Result):
                di = result.request.meta["di"]
                self.client.decode_read(result, di)
                state["total"] += 1
                if result.status in OK_STATUS:
                    state["ok"] += 1
                name = p.di_name(di)
                self._emit(
                    "query_item", task_id=task.task_id, address=address,
                    di=di, name=name, status=result.status,
                    value=result.value or "", detail=result.detail,
                    raw=(result.payload or b"").hex(" ").upper())
                if di == tasks.REFRESH_DI:
                    self._emit_combo(address, result)
                if di == 0xF9030100:
                    group = tasks.group_from_param(result.payload)
                    if group:
                        state["group"] = group

            self._consume(queue_, on_result)
            if state["ok"]:
                task.ok += 1
            else:
                task.failed += 1
            task.done += 1
            self._emit("query_done", task_id=task.task_id, address=address,
                       name=target.name, group=state["group"],
                       ok_items=state["ok"], total_items=state["total"],
                       csv_group=target.group)
        return (task.failed == 0,
                f"查询 {task.done} 块，成功 {task.ok}，失败 {task.failed}"
                + self._partial_suffix())

    # ---------------------------------------------------------- 拉闸 / 合闸
    def _run_action(self, task: Task):
        trip = task.kind == tasks.KIND_TRIP
        action = "拉闸" if trip else "合闸"
        n1 = 0x1A if trip else 0x1C
        queue_ = RequestQueue()
        single_address = None
        for target in task.targets:
            address = p.validate_address(target.address)
            if address is None:
                self._log(f"地址不合法，跳过：{target.name} / {target.address}")
                task.failed += 1
                task.done += 1
                continue
            wire = p.wire_addr_of(address)
            if len(task.targets) == 1:
                single_address = address
            queue_.put(Request(
                p.build_control(wire, 0, "000000", n1, 0x00),
                f"{action} {target.name} {address}", (0x9C, 0xDC),
                retries=self.client.retries, target_wire=wire,
                meta={"address": address, "name": target.name}))

        def on_result(result: Result):
            meta = result.request.meta
            accepted = result.status in OK_STATUS
            if accepted:
                result.detail = "已接受 (9CH)"
            self._emit("action", task_id=task.task_id,
                       address=meta["address"], name=meta["name"],
                       action=task.kind, status=result.status,
                       detail=self._result_text(result))
            if accepted:
                task.ok += 1
            else:
                task.failed += 1
            task.done += 1

        self._batch_consume(queue_, on_result)
        if task.followup and single_address and task.ok:
            self.client.set_address(single_address)
            self._follow_status(single_address, trip)
        return (task.failed == 0,
                f"{action} {task.done} 块，接受 {task.ok}，失败 {task.failed}"
                + ("；已执行状态跟踪" if task.followup else "")
                + self._partial_suffix())

    def _follow_status(self, address: str, trip: bool):
        waits = (2.5, 8.0) if trip else (2.0, 6.0)
        for wait in waits:
            if self._should_stop():
                return
            self._log(f"等待 {wait:g}s 后跟踪继电器状态 …")
            self._sleep(wait)
            if self._should_stop():
                return
            result = self.client.read(tasks.REFRESH_DI)
            ok = self._emit_combo(address, result)
            if not ok or result.payload is None or len(result.payload) < 6:
                return
            code = result.payload[4:6].hex().upper()
            tone = tasks.relay_tone(code)
            if (trip and tone == "trip") or (not trip and code == "0000"):
                return

    # ---------------------------------------------------------- 保电组
    def _run_set_group(self, task: Task):
        flag = p.parse_group_flag(task.group)
        if flag is None:
            return False, f"组号不合法：{task.group}"
        for target in task.targets:
            if self._should_stop():
                break
            address = self._select_target(target)
            if address is None:
                task.failed += 1
                task.done += 1
                continue
            self._progress(task, f"设组 {task.group}：{target.name} {address}")
            detail = ""
            success = False
            read1 = self.client.read_parameter()
            if read1.status in OK_STATUS and read1.payload is not None:
                current = read1.payload[2]
                if current == flag:
                    success = True
                    detail = f"当前已是 {flag:02X}H，无需写入"
                else:
                    content = read1.payload[:2] + bytes([flag]) \
                        + read1.payload[3:]
                    write_result = self.client.write(
                        0xF9030100, content, 0, "000000",
                        label=f"写广播分组标志 byte[2]={flag:02X}")
                    if write_result.status in OK_STATUS:
                        read2 = self.client.read_parameter()
                        if read2.status in OK_STATUS \
                                and read2.payload == content:
                            success = True
                            detail = (f"写入并回读一致："
                                      f"{current:02X}H → {flag:02X}H")
                        else:
                            detail = "写入已接受，但回读不一致，需人工复核"
                    else:
                        detail = f"写入未接受：{self._result_text(write_result)}"
            else:
                detail = f"读取参数块失败：{self._result_text(read1)}"
            self._emit("group_done", task_id=task.task_id, address=address,
                       name=target.name, group=task.group,
                       ok=success, detail=detail)
            if success:
                task.ok += 1
            else:
                task.failed += 1
            task.done += 1
        return (task.failed == 0,
                f"设组 {task.group}：{task.done} 块，成功 {task.ok}，"
                f"失败 {task.failed}" + self._partial_suffix())

    # ---------------------------------------------------------- 刷新分组
    def _run_group_refresh(self, task: Task):
        for target in task.targets:
            if self._should_stop():
                break
            address = self._select_target(target)
            if address is None:
                task.failed += 1
                task.done += 1
                continue
            self._progress(task, f"读分组 {target.name} {address}")
            result = self.client.read_parameter()
            group = tasks.group_from_param(result.payload) \
                if result.status in OK_STATUS else None
            self._emit("group_read", task_id=task.task_id, address=address,
                       name=target.name, ok=bool(group),
                       group=group or "",
                       detail="正常应答" if group else self._result_text(result))
            if group:
                task.ok += 1
            else:
                task.failed += 1
            task.done += 1
        return (task.failed == 0,
                f"刷新分组 {task.done} 块，成功 {task.ok}，失败 {task.failed}"
                + self._partial_suffix())

    # ---------------------------------------------------------- 广播
    def _run_broadcast(self, task: Task):
        flag = p.parse_group_flag(task.group)
        if flag is None:
            return False, f"组号不合法：{task.group}"
        trip = task.action != "close"
        self._emit("task_progress", task_id=task.task_id, done=0, total=1,
                   message=f"发送广播{'拉闸' if trip else '合闸'} N2={flag:02X}")
        results = self.client.broadcast_control(
            0x1A if trip else 0x1C, flag, times=2)
        ok = bool(results) and all(r.status in OK_STATUS for r in results)
        self._emit("broadcast_done", task_id=task.task_id, group=task.group,
                   action="trip" if trip else "close", ok=ok,
                   details=[self._result_text(r) for r in results])
        return ok, ("广播已连发 2 遍（静默，无应答）"
                    if ok else "广播发送未完成，请检查主站窗口")

    # ---------------------------------------------------------- 实时监测
    def _run_monitor(self, task: Task):
        target = task.targets[0]
        address = self._select_target(target)
        if address is None:
            return False, "地址不合法"
        self._emit("monitor_start", task_id=task.task_id,
                   address=address, name=target.name)
        self._progress(task, f"监测 {target.name} {address}")
        queue_ = RequestQueue()
        position = 0
        while not self._should_stop():
            while len(queue_) < 3:
                name, di = tasks.MONITOR_POLLS[position % len(tasks.MONITOR_POLLS)]
                position += 1
                queue_.put(self._read_request(di))

            def on_result(result: Result):
                di = result.request.meta["di"]
                self.client.decode_read(result, di)
                self._emit("monitor", task_id=task.task_id, address=address,
                           di=di, name=p.di_name(di), status=result.status,
                           value=result.value or "", detail=result.detail,
                           raw=(result.payload or b"").hex(" ").upper(),
                           ts=time.strftime("%H:%M:%S"))
                if di == tasks.REFRESH_DI:
                    self._emit_combo(address, result)

            before = len(queue_)
            windows_before = self.scheduler.stats["windows"]
            self.scheduler.consume_window(queue_, on_result=on_result)
            if len(queue_) == before \
                    and self.scheduler.stats["windows"] == windows_before:
                self._log("尚未观测到主站窗口，继续等待 …")
        while queue_:
            queue_.pop()
        self._emit("monitor_done", task_id=task.task_id, address=address)
        return True, "监测已停止"


def _int(cfg: dict, key: str, default: int) -> int:
    try:
        return int(cfg.get(key, default))
    except (TypeError, ValueError):
        return default


def _float(cfg: dict, key: str, default: float) -> float:
    try:
        return float(cfg.get(key, default))
    except (TypeError, ValueError):
        return default
