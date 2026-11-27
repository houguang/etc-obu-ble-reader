#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ETC OBU 蓝牙读取 —— 图形界面
运行： D:\\Python\\Python312\\python.exe etc_obu_gui.py

界面操作：
  1. [扫描设备]  列出周围所有 BLE 设备（带 FEE7/FF17 标记）
  2. 选中一台 → [连接]  自动握手
  3. [读取全部]  读 OBU 编号 / 电量 / 卡片信息
"""
import asyncio
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext

from bleak import BleakClient, BleakScanner

import etc_obu_reader as R

PROFILES = {
    "自动匹配 (FEE7/FF17)": None,
    "埃特斯/金溢 (FEE7)": "artc",
    "粤通/埃特斯二代 (FF17)": "yt",
}

GAP_SVC = ("00001800-0000-1000-8000-00805f9b34fb",
           "00001801-0000-1000-8000-00805f9b34fb")

LOG_FILE = os.path.join(
    os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.abspath(__file__)),
    "etc_obu_gui.log")


# --------------------------------------------------------------- 后台线程
class Worker(threading.Thread):
    def __init__(self, ui_q: queue.Queue):
        super().__init__(daemon=True)
        self.q = ui_q
        self.loop = asyncio.new_event_loop()
        self.devices = {}
        self.client = None
        self.sess = None
        self.profile = None
        self.running = True

    def run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def post(self, kind, **kw):
        self.q.put((kind, kw))

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    # ---------- 扫描 ----------
    async def scan(self):
        self.post("status", text="正在扫描蓝牙设备…")
        try:
            found = await BleakScanner.discover(timeout=8.0, return_adv=True)
        except Exception as exc:
            self.post("status", text=f"扫描失败: {exc}")
            return
        self.devices = {a.lower(): (d, adv) for a, (d, adv) in found.items()}
        rows = []
        for addr, (dev, adv) in found.items():
            rows.append({
                "addr": addr,
                "name": adv.local_name or dev.name or "",
                "rssi": adv.rssi,
                "uuids": [u.lower() for u in (adv.service_uuids or [])],
            })
        rows.sort(key=lambda r: -(r["rssi"] or -999))
        self.post("devices", rows=rows)
        self.post("status", text=f"扫描完成，发现 {len(rows)} 台设备")

    # ---------- 连接 ----------
    async def connect(self, addr, prof_key):
        prof = dict(R.PROFILES[prof_key or "artc"])
        try:
            # OBU 只在被唤醒后的短窗口内可连接：此处边扫边连，最多试 6 轮
            dev = None
            note_last = ""
            for attempt in range(1, 7):
                self.post("status", text=f"尝试连接第 {attempt}/6 次：先扫描到它…")
                self.post("log", text=f"--- 连接尝试 {attempt} ---")
                dev = await BleakScanner.find_device_by_address(addr, timeout=8)
                if dev is None:
                    note_last = "扫描中没看到它（OBU 可能已休眠）"
                    self.post("log", text=note_last)
                    continue
                self.post("status", text=f"发现 {addr}，正在连接…")
                self.client = BleakClient(dev, timeout=25)
                try:
                    await self.client.connect()
                except Exception as exc:
                    note_last = f"{type(exc).__name__}: {exc}"
                    self.post("log", text="连接异常: " + note_last)
                    try:
                        await self.client.disconnect()
                    except Exception:
                        pass
                    self.client = None
                    await asyncio.sleep(1.5)
                    continue
                self.post("log", text="链路已建立")
                break
            else:
                self.post("status", text=("连不上：" + note_last +
                                          " —— 请按一下 OBU 上的按钮/插拔一次卡把它唤醒，再点连接"))
                return

            # 找出真正可用的服务/特征（不匹配时退回通用串口通道）
            wr = nt = None
            note = ""
            svc_uuids = [s.uuid.lower() for s in self.client.services]
            if prof_key is None:
                if R.PROFILES["yt"]["service"] in svc_uuids:
                    prof = dict(R.PROFILES["yt"])
                else:
                    prof = dict(R.PROFILES["artc"])
            if prof["service"] in svc_uuids:
                wr, nt = prof["write"], prof["notify"]
                note = f"已匹配 {prof['service'][4:8]} 服务"
            else:
                for svc in self.client.services:
                    if svc.uuid.lower() in GAP_SVC:
                        continue
                    for ch in svc.characteristics:
                        u = ch.uuid.lower()
                        if u[4:8].startswith("2a"):
                            continue
                        if wr is None and ("write" in ch.properties
                                           or "write-without-response" in ch.properties):
                            wr = u
                        if nt is None and ("notify" in ch.properties
                                           or "indicate" in ch.properties):
                            nt = u
                note = "未匹配到 FEE7/FF17，按通用透传通道试读"

            if wr is None or nt is None:
                self.post("status", text="该设备没有可读写通道，无法通信")
                await self.client.disconnect()
                self.client = None
                return

            prof["write"], prof["notify"] = wr, nt
            self.profile = prof
            self.sess = R.Session(self.client, prof, debug=True)
            self.sess.log = lambda *a: self.post("log", text=" ".join(str(x) for x in a))

            await self.client.start_notify(nt, self.sess.on_notify)
            self.post("connected", addr=addr, note=note)

            # 主动发一帧 A2 触发握手
            await self.sess.send_app(R.cmd_a2())
            try:
                await asyncio.wait_for(self.sess.ready.wait(), 5.0)
                self.post("handshake", ok=True)
            except asyncio.TimeoutError:
                self.post("handshake", ok=False)
        except Exception as exc:
            self.post("status", text=f"连接失败: {exc}")
            await self.disconnect()

    async def disconnect(self):
        try:
            if self.client and self.client.is_connected:
                await self.client.disconnect()
        except Exception:
            pass
        self.client = None
        self.sess = None
        self.post("disconnected")
        self.post("status", text="已断开")

    # ---------- 读取 ----------
    async def _flush(self, sess):
        while not sess.result.empty():
            sess.result.get_nowait()

    async def read_obu_id(self):
        sess = self.sess
        if not sess:
            self.post("status", text="请先连接设备")
            return
        await self._flush(sess)
        data = await sess.request(R.cmd_a5("C0"), timeout=4.0)
        if data and data[2:4] == "00":
            value = R.ascii_from_hex(data[8:]).strip()
            self.post("field", key="obu_id", value=value or "(空)")
            self.post("status", text="OBU 编号读取成功")
        else:
            self.post("field", key="obu_id", value="读取失败")
            self.post("status", text=f"OBU 编号读取失败: {data}")

    async def read_battery(self):
        sess = self.sess
        if not sess:
            self.post("status", text="请先连接设备")
            return
        data, val, raw = "", None, ""
        for attempt in range(4):
            await self._flush(sess)
            data = await sess.request(R.cmd_a5("C2"), timeout=4.0, retry=0)
            self.post("log", text=f"电量应答 #{attempt + 1}: {data or '(无应答)'}")
            if data and data[2:4] == "00":
                val, raw = R.parse_battery(data)
                if val is not None:
                    break
            await asyncio.sleep(0.5)
        if data and data[2:4] == "00":
            # 第一版的显示方式：整帧逐字节 XOR 0x30 拼成数字串（原样展示）
            mine = "".join(str(int(data[i:i + 2], 16) ^ 0x30)
                           for i in range(0, len(data) - 1, 2))
            if val is not None:
                self.post("field", key="battery",
                          value=f"{val} %（原始串 {mine}）")
                self.post("status", text=f"电量 {val} %（原始串 {mine} / 数据区 {raw}）")
            else:
                self.post("field", key="battery", value=f"{mine} %（未解出百分比）")
                self.post("status",
                          text=f"原始串 {mine}，数据区为空（{data}）。可按一下 OBU 或插一下卡再读")
        else:
            self.post("field", key="battery", value="读取失败")
            self.post("status", text=f"电量读取失败: {data or '超时无应答'}")

    async def read_card(self):
        sess = self.sess
        if not sess:
            self.post("status", text="请先连接设备")
            return
        await self._flush(sess)
        data = await sess.request(R.cmd_a3("00", R.make_tlv(R.CARD_APDUS)), timeout=8.0)
        info = R.parse_card(data) if data else None
        if not info:
            self.post("status", text=f"卡片信息读取失败: {data}")
            for k in ("card_no", "card_type", "plate", "date", "balance"):
                self.post("field", key=k, value="—")
            return
        plate = info["plate"].replace("\x00", "").strip()
        self.post("field", key="card_no", value=info["card_no"])
        self.post("field", key="card_type",
                  value=f"{info['card_type']} · {R.CARD_TYPES.get(info['card_type'], '未知')}")
        self.post("field", key="plate", value=plate or "—")
        self.post("field", key="date",
                  value=f"{R.fmt_date(info['signed_date'])} ~ {R.fmt_date(info['expired_date'])}")
        self.post("field", key="balance", value=R.fmt_balance(info["balance_raw"]))
        self.post("status", text="卡片信息读取成功")


# --------------------------------------------------------------- 界面
class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.q = queue.Queue()
        self.worker = Worker(self.q)
        self.worker.start()
        self.connected = False

        root.title("ETC OBU 蓝牙读取工具")
        root.geometry("980x680")
        root.minsize(900, 620)

        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass

        # ---- 顶部工具条 ----
        top = ttk.Frame(root, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="协议").pack(side="left")
        self.prof_var = tk.StringVar(value=list(PROFILES)[0])
        ttk.Combobox(top, textvariable=self.prof_var, values=list(PROFILES),
                     state="readonly", width=24).pack(side="left", padx=(4, 12))
        self.btn_scan = ttk.Button(top, text="扫描设备", command=self.on_scan)
        self.btn_scan.pack(side="left", padx=3)
        self.btn_conn = ttk.Button(top, text="连接选中", command=self.on_connect)
        self.btn_conn.pack(side="left", padx=3)
        self.btn_disc = ttk.Button(top, text="断开", command=self.on_disconnect, state="disabled")
        self.btn_disc.pack(side="left", padx=3)

        # ---- 设备列表 ----
        mid = ttk.LabelFrame(root, text="周边 BLE 设备", padding=6)
        mid.pack(fill="both", expand=False, padx=10, pady=(0, 6))
        cols = ("name", "addr", "rssi", "svc")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", height=7)
        for c, t, w in (("name", "名称", 220), ("addr", "地址", 170),
                        ("rssi", "RSSI", 70), ("svc", "服务", 220)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="x")
        self.tree.tag_configure("hit", background="#DDF7DD")
        self.tree.bind("<Double-1>", lambda e: self.on_connect())

        # ---- 结果区 ----
        res = ttk.LabelFrame(root, text="读取结果", padding=8)
        res.pack(fill="x", padx=10, pady=(0, 6))
        self.vars = {}
        rows = [
            ("obu_id", "OBU 编号"), ("battery", "当前电量"),
            ("card_no", "ETC 卡号"), ("card_type", "卡类型"),
            ("plate", "车牌"), ("date", "有效期"), ("balance", "卡余额"),
        ]
        for i, (k, label) in enumerate(rows):
            r, c = divmod(i, 2)
            ttk.Label(res, text=label + "：").grid(row=r, column=c * 2, sticky="e", padx=(8, 2), pady=2)
            var = tk.StringVar(value="—")
            self.vars[k] = var
            ttk.Label(res, textvariable=var, width=34, anchor="w").grid(
                row=r, column=c * 2 + 1, sticky="w", padx=(0, 12), pady=2)

        # ---- 操作按钮 ----
        ops = ttk.Frame(root, padding=(10, 0))
        ops.pack(fill="x")
        self.btn_all = ttk.Button(ops, text="读取全部", command=self.on_read_all, state="disabled")
        self.btn_all.pack(side="left", padx=3)
        self.btn_id = ttk.Button(ops, text="只读编号", command=lambda: self.worker.submit(self.worker.read_obu_id()), state="disabled")
        self.btn_id.pack(side="left", padx=3)
        self.btn_bat = ttk.Button(ops, text="只读电量", command=lambda: self.worker.submit(self.worker.read_battery()), state="disabled")
        self.btn_bat.pack(side="left", padx=3)
        self.btn_card = ttk.Button(ops, text="只读卡片", command=lambda: self.worker.submit(self.worker.read_card()), state="disabled")
        self.btn_card.pack(side="left", padx=3)

        # ---- 日志 ----
        logf = ttk.LabelFrame(root, text="通信日志", padding=6)
        logf.pack(fill="both", expand=True, padx=10, pady=(6, 4))
        self.log = scrolledtext.ScrolledText(logf, height=10, font=("Consolas", 9),
                                             bg="#101418", fg="#C8E1C8", insertbackground="#C8E1C8")
        self.log.pack(fill="both", expand=True)
        self.status = tk.StringVar(value="就绪：先点“扫描设备”")
        ttk.Label(root, textvariable=self.status, anchor="w", padding=(12, 4)).pack(fill="x")

        root.after(80, self.poll)

    # ---------- 事件 ----------
    def on_scan(self):
        self.tree.delete(*self.tree.get_children())
        self.worker.submit(self.worker.scan())

    def on_connect(self):
        sel = self.tree.selection()
        if not sel:
            self.set_status("请先在列表里选中一台设备")
            return
        addr = self.tree.item(sel[0], "values")[1]
        prof = PROFILES[self.prof_var.get()]
        self.btn_conn.config(state="disabled")
        self.worker.submit(self.worker.connect(addr, prof))

    def on_disconnect(self):
        self.worker.submit(self.worker.disconnect())

    def on_read_all(self):
        async def _all():
            await self.worker.read_obu_id()
            await self.worker.read_battery()
            await self.worker.read_card()
            self.worker.post("status", text="全部读取完成")
        self.worker.submit(_all())

    def set_status(self, text):
        self.status.set(text)

    def log_line(self, text):
        self.log.insert("end", text + "\n")
        self.log.see("end")
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write(text + "\n")
        except OSError:
            pass

    def poll(self):
        try:
            while True:
                kind, kw = self.q.get_nowait()
                if kind == "devices":
                    self.fill_devices(kw["rows"])
                elif kind == "status":
                    self.set_status(kw["text"])
                elif kind == "log":
                    self.log_line(kw["text"])
                elif kind == "connected":
                    self.connected = True
                    self.btn_disc.config(state="normal")
                    self.btn_all.config(state="normal")
                    for b in (self.btn_id, self.btn_bat, self.btn_card):
                        b.config(state="normal")
                    self.set_status(f"已连接 {kw['addr']} · {kw['note']}")
                    self.log_line(f"=== 已连接 {kw['addr']} ({kw['note']}) ===")
                elif kind == "disconnected":
                    self.connected = False
                    self.btn_disc.config(state="disabled")
                    self.btn_conn.config(state="normal")
                    self.btn_all.config(state="disabled")
                    for b in (self.btn_id, self.btn_bat, self.btn_card):
                        b.config(state="disabled")
                elif kind == "handshake":
                    self.log_line("=== 握手成功 ===" if kw["ok"] else
                                  "=== 握手超时（可能不是该协议，仍可试读） ===")
                elif kind == "field":
                    self.vars[kw["key"]].set(kw["value"])
        except queue.Empty:
            pass
        self.root.after(80, self.poll)

    def fill_devices(self, rows):
        self.tree.delete(*self.tree.get_children())
        key = PROFILES[self.prof_var.get()]
        profs = [R.PROFILES[key]] if key else [R.PROFILES["artc"], R.PROFILES["yt"]]
        for r in rows:
            svc = ",".join(u[4:8] for u in r["uuids"]) or "—"
            hit = any(u == p["service"] or u[4:8] == p["service"][4:8]
                      for p in profs for u in r["uuids"])
            self.tree.insert("", "end", tags=("hit",) if hit else (),
                             values=(r["name"] or "(无名)", r["addr"],
                                     r["rssi"], svc + ("  ← 目标" if hit else "")))


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

