#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ETC OBU 蓝牙读取工具（PC 端）
=============================
协议依据：ETC 小程序解包代码 pages/deviceTesting/utils/artc/*（埃特斯/杰通 ARTС 协议）
支持：读取 OBU 编号、OBU 电量、卡片信息（卡号/卡类型/车牌/有效期/余额）

依赖：pip install bleak

用法：
    python etc_obu_reader.py                # 扫描并读取第一台 FEE7 设备
    python etc_obu_reader.py --scan         # 只扫描，列出周围所有 BLE 设备及其服务
    python etc_obu_reader.py --probe <MAC>  # 只连指定设备，列出它的服务/特征（诊断用）
    python etc_obu_reader.py --service yt   # 粤通(FF17/FF02/FF03) 协议
    python etc_obu_reader.py --debug        # 打印收发的每一个十六进制帧
"""

import argparse
import asyncio
import sys

try:
    from bleak import BleakClient, BleakScanner
except ImportError:
    print("缺少依赖 bleak，请先执行:  python -m pip install bleak")
    sys.exit(1)


# ---------------------------------------------------------------- 协议常量
# artc / 金溢 / 杰通：服务 FEE7，写 FEC7，通知 FEC8
# 粤通二代(artc2)：服务 FF17，写 FF02，通知 FF03
PROFILES = {
    "artc": {
        "name": "埃特斯/杰通 ARTС",
        "service": "0000fee7-0000-1000-8000-00805f9b34fb",
        "write": "0000fec7-0000-1000-8000-00805f9b34fb",
        "notify": "0000fec8-0000-1000-8000-00805f9b34fb",
    },
    "yt": {
        "name": "粤通/埃特斯二代",
        "service": "0000ff17-0000-1000-8000-00805f9b34fb",
        "write": "0000ff02-0000-1000-8000-00805f9b34fb",
        "notify": "0000ff03-0000-1000-8000-00805f9b34fb",
    },
}

# 握手应答帧（源码 makeAuthResponse / makeInitResponse 原样抄录）
FRAME_AUTH = ["FE0100184E2100010A06080012024F4B1206313233313234", "33313234"]
FRAME_INIT = ["FE0100164E2300020A06080012024F4B10001800", "2000"]

# 读卡 APDU 序列（源码 JieTongArtcBle.readCardInfo）
CARD_APDUS = [
    "00A40000023F00",   # SELECT MF
    "00A40000021001",   # SELECT 0010（卡基本信息）
    "00B095002B",       # READ BINARY 0x95
    "805C000204",       # GET BALANCE
]

_seq = 3  # 帧序号 1..15 循环


def hexnum(value: int, nbytes: int, big_endian: bool = True) -> str:
    """对应源码 numberToHexString(value, nbytes, bigEndian)"""
    h = f"{value:0{nbytes * 2}x}"[-nbytes * 2:]
    if not big_endian:
        h = "".join(reversed([h[i:i + 2] for i in range(0, len(h), 2)]))
    return h


def build_frames(app_hex: str) -> list:
    """把应用层数据打成 fe01…7531…0a0012…1800 帧并按 20 字节切片"""
    global _seq
    app_hex = app_hex.upper()
    chunks = [app_hex[i:i + 184] for i in range(0, len(app_hex), 184)]  # 每包 92 字节
    inner_list = []
    for idx, chunk in enumerate(chunks):
        count = 0x80 + len(chunks) - 1 if idx == 0 else len(chunks) - idx - 1
        s = ("33" + hexnum(idx + 1, 1) + hexnum(count, 1)
             + hexnum(len(chunk) // 2, 1) + chunk)
        xor = 0
        for i in range(1, len(s) // 2):
            xor ^= int(s[i * 2:i * 2 + 2], 16)
        inner_list.append(s + hexnum(xor, 1))

    out = []
    for s in inner_list:
        inner = "0A0012" + hexnum(len(s) // 2, 1) + s + "1800"
        outer = ("FE01" + hexnum(len(inner) // 2 + 8, 2) + "7531"
                 + hexnum(_seq, 2) + inner)
        _seq = 1 if _seq >= 15 else _seq + 1
        out.append(outer)

    frames = []
    for f in out:
        for i in range(0, len(f), 40):          # 20 字节一片
            frames.append(bytes.fromhex(f[i:i + 40]))
    return frames


def cmd_a2() -> str:
    """握手/心跳"""
    return "A2"


def cmd_a5(code: str) -> str:
    """短指令：c0=读OBU编号  c2=读电量"""
    return "A5" + hexnum(len(code) // 2, 1) + code.upper()


def cmd_a3(sub: str, data_hex: str) -> str:
    """A3 读：长度字段是小端 2 字节"""
    return "A3" + sub.upper() + hexnum(len(data_hex) // 2, 2, big_endian=False) + data_hex.upper()


def make_tlv(items: list) -> str:
    """80 | 总长 | (序号 长度 内容)…"""
    body = "".join(hexnum(i + 1, 1) + hexnum(len(x) // 2, 1) + x.upper()
                   for i, x in enumerate(items))
    total = len(body) // 2
    head = f"{total:02x}".upper()
    if total > 128:
        head = f"{0x80 + len(head) // 2:02x}".upper() + head
    return "80" + head + body


def resolve_tlv(h: str) -> list:
    """解析 80|len|(idx len data)…"""
    h = h.upper()
    n = int(h[2:4], 16)
    pos = 4
    if n > 128:
        pos += 2 * (n - 128)
    out = []
    while pos < len(h):
        pos += 2                            # 序号
        ln = int(h[pos:pos + 2], 16)
        pos += 2
        out.append(h[pos:pos + 2 * ln])
        pos += 2 * ln
    return out


def ascii_from_hex(h: str) -> str:
    try:
        return "".join(chr(int(h[i:i + 2], 16)) for i in range(0, len(h) - 1, 2))
    except ValueError:
        return h


# ETC 卡片类型（字段是十六进制码）
CARD_TYPES = {
    "15": "储值卡",
    "16": "储值卡",
    "17": "记账卡",
    "18": "联名卡",
    "19": "员工卡",
}


def decode_plate(h: str) -> str:
    """车牌字段是 GBK 编码的字节串，末尾可能带填充/其它数据"""
    try:
        raw = bytes.fromhex(h)
    except ValueError:
        return h
    for enc in ("gbk", "utf-8"):
        try:
            s = raw.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            s = None
    if s is None:
        s = raw.decode("gbk", errors="ignore")
    keep = []
    for ch in s:
        if "\u4e00" <= ch <= "\u9fff" or (ch.isascii() and ch.isalnum()):
            keep.append(ch)
        elif keep:
            break                       # 车牌结束，后面的填充/其它字段丢掉
    return "".join(keep)


def parse_battery(data_hex: str):
    """A5 C2 应答：应用数据是 ASCII 数字串；每个字节 XOR 0x30 得到一位数字。
    小程序只把整串原样展示（如 "36"）。这里按「末两位 = 百分比」取值。
    返回 (百分比 或 None, 原始数字串/原始hex)"""
    if not data_hex or len(data_hex) < 8 or data_hex[2:4] != "00":
        return None, data_hex
    payload = data_hex[8:]
    if len(payload) < 2:
        return None, ""                      # OBU 回了空数据
    try:
        raw = bytes.fromhex(payload)
    except ValueError:
        return None, data_hex
    if any(b < 0x30 or b > 0x39 for b in raw):
        # 不是 ASCII 数字串：退一步看是不是单个原始字节表示百分比
        if len(raw) == 1 and 0 < raw[0] <= 100:
            return raw[0], f"单字节 0x{raw[0]:02X}"
        return None, "0x" + payload
    digits = "".join(chr(b) for b in raw)
    val = int(digits[-2:]) if len(digits) >= 2 else int(digits)
    return (val if val <= 100 else None), digits


class Session:
    """连接、组包、握手、收发"""

    def __init__(self, client, profile: dict, debug: bool = False, rawlog: str = None):
        self.client = client
        self.profile = profile
        self.debug = debug
        self.rawlog = rawlog
        self.buf = ""
        self.total = 0
        self.burst = []
        self.result = asyncio.Queue()
        self.ready = asyncio.Event()
        self._bg = set()

    # ---------- 打印 ----------
    def log(self, *args):
        if self.debug:
            print(*args)

    # ---------- 发送 ----------
    async def _write(self, payload: bytes):
        self.log("  >>", payload.hex().upper())
        try:
            await self.client.write_gatt_char(
                self.profile["write"], payload, response=False)
        except Exception:
            # 有的模组只支持带响应写
            await self.client.write_gatt_char(
                self.profile["write"], payload, response=True)

    async def send_frames(self, frames: list):
        for f in frames:
            await self._write(f)
            await asyncio.sleep(0.01)

    async def send_app(self, app_hex: str):
        await self.send_frames(build_frames(app_hex))

    async def send_raw_hex(self, hexes: list):
        for h in hexes:
            await self._write(bytes.fromhex(h))

    # ---------- 接收 ----------
    def on_notify(self, _sender, data: bytearray):
        h = data.hex().upper()
        self.log("  <<", h)
        if not self.buf:
            if len(h) < 8:
                return
            self.total = 2 * int(h[4:8], 16)      # 该次应答的总长度（十六进制字符数）
        self.buf += h
        if len(self.buf) > self.total:
            self.buf, self.total = "", 0
            return
        if len(self.buf) < self.total:
            return

        frame, self.buf, self.total = self.buf, "", 0
        cmd = frame[8:12]
        self.log("  == frame", frame, "cmd", cmd)

        if cmd == "2711":                          # 鉴权请求
            self._spawn(self.send_raw_hex(FRAME_AUTH))
        elif cmd == "2713":                        # 初始化请求
            self._spawn(self._on_init())
        elif cmd == "2712":                        # 数据包
            self._on_data(frame)

    def _spawn(self, coro):
        task = asyncio.create_task(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def _on_init(self):
        await self.send_raw_hex(FRAME_INIT)
        await asyncio.sleep(0.24)
        await self.send_app(cmd_a2())
        await asyncio.sleep(4.0)
        await self.send_app(cmd_a2())

    @staticmethod
    def _extract(frame: str, first: bool, strat: str) -> str:
        """从完整应答帧里取出应用数据包（两种首包布局都试）"""
        if first and strat == "js":
            return (frame[16:24] + frame[26:])[8:-6]
        return frame[16:][8:-6]

    def _split(self, frames: list, strat: str):
        packed = []
        need = None
        if not frames:
            return packed, need
        first = self._extract(frames[0], True, strat)
        if len(first) < 8:
            return packed, need
        try:
            count = int(first[4:6], 16)
        except ValueError:
            return packed, need
        if count < 0x80:
            return packed, need
        need = count - 0x80 + 1
        if not 1 <= need <= 32:
            return packed, None
        packed = [first] + [self._extract(f, False, strat) for f in frames[1:]]
        return packed, need

    @staticmethod
    def _bcc_ok(packets: list) -> bool:
        for p in packets:
            if len(p) < 6:
                return False
            bcc = 0
            for i in range(1, len(p) // 2 - 1):
                bcc ^= int(p[i * 2:i * 2 + 2], 16)
            if bcc != int(p[-2:], 16):
                return False
        return True

    def _on_data(self, frame: str):
        """OBU 应答数据包：可能分多包，逐包 XOR 校验后拼接"""
        self.burst.append(frame)
        if self.rawlog:
            with open(self.rawlog, "a", encoding="utf-8") as fh:
                fh.write(frame + "\n")
        for strat in ("js", "alt"):
            packets, need = self._split(self.burst, strat)
            if need is None or len(packets) < need:
                continue
            if self._bcc_ok(packets):
                data_hex = "".join(p[8:-2] for p in packets)
                self.burst = []
                if len(data_hex) >= 4 and data_hex[2:4] == "00":
                    self.ready.set()
                self.result.put_nowait(("ok", data_hex))
                return
        if len(self.burst) > 32:
            self.burst = []
            self.result.put_nowait(("bcc", ""))

    async def wait_result(self, timeout: float = 5.0):
        try:
            return await asyncio.wait_for(self.result.get(), timeout)
        except asyncio.TimeoutError:
            return ("timeout", "")

    # ---------- 命令 ----------
    async def request(self, app_hex: str, timeout: float = 5.0, retry: int = 2):
        for attempt in range(retry + 1):
            await self.send_app(app_hex)
            status, data = await self.wait_result(timeout)
            if status == "ok":
                return data
            self.log(f"  .. 第 {attempt + 1} 次请求失败: {status}")
        return ""


def parse_card(data_hex: str):
    """按源码 readCardInfo 的字段偏移解析"""
    if len(data_hex) < 11 or data_hex[2:4] != "00":
        return None
    items = resolve_tlv(data_hex[10:])
    if len(items) != 4:
        return None
    basic, balance = items[2], items[3][:-4] if len(items[3]) > 4 else ""
    return {
        "card_no": basic[20:40],
        "card_type": basic[16:18],
        "signed_date": basic[40:48],
        "expired_date": basic[48:56],
        "plate": decode_plate(basic[56:80]),
        "plate_color": basic[82:84],
        "balance_raw": balance,
    }


def fmt_date(h: str) -> str:
    if len(h) == 8 and h.isdigit():
        return f"{h[:4]}-{h[4:6]}-{h[6:]}"
    return h


def fmt_balance(h: str) -> str:
    """余额 = 十六进制分值；记账卡无钱包余额时给出提示"""
    if not h:
        return "—"
    try:
        val = int(h, 16) / 100
    except ValueError:
        return h
    if val > 20000:
        return f"—（无钱包余额，原始 0x{h}）"
    return f"{val:.2f} 元"


async def scan_devices(timeout: float = 8.0):
    print(f"扫描中（{timeout:.0f} 秒）…")
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    rows = []
    for addr, (dev, adv) in found.items():
        rows.append({
            "addr": addr,
            "name": adv.local_name or dev.name or "(无名)",
            "rssi": adv.rssi,
            "uuids": [u.lower() for u in (adv.service_uuids or [])],
        })
    return rows


def match_profile(uuids: list, profile: dict) -> bool:
    short = profile["service"][4:8]           # 例：FEE7 / FF17
    for u in uuids:
        if u == profile["service"] or u[4:8] == short:
            return True
    return False


async def probe(addr_or_name: str):
    """连上后打印全部服务和特征，用于确认设备到底暴露了什么"""
    devs = await BleakScanner.discover(timeout=8.0, return_adv=True)
    target = None
    for addr, (dev, adv) in devs.items():
        name = (adv.local_name or dev.name or "")
        if addr.lower() == addr_or_name.lower() or name.lower() == addr_or_name.lower():
            target = dev
            break
    if target is None:
        print(f"未找到设备 {addr_or_name}，先跑 --scan 看看地址/名称")
        return
    print(f"连接 {target.address} …")
    async with BleakClient(target, timeout=20) as client:
        print("已连接，服务列表：")
        for svc in client.services:
            print(f"  [服务] {svc.uuid}  {svc.description}")
            for ch in svc.characteristics:
                print(f"    └ 特征 {ch.uuid}  props={','.join(ch.properties)}")


async def sniff(addr_or_name: str, seconds: float = 15.0):
    """被动监听：连上后订阅所有可通知特征，把收到的原始数据打出来（不主动发指令）"""
    devs = await BleakScanner.discover(timeout=8.0, return_adv=True)
    target = None
    for addr, (dev, adv) in devs.items():
        name = (adv.local_name or dev.name or "")
        if addr.lower() == addr_or_name.lower() or name.lower() == addr_or_name.lower():
            target = dev
            break
    if target is None:
        print(f"未找到设备 {addr_or_name}")
        return

    print(f"连接 {target.address} …")
    async with BleakClient(target, timeout=20) as client:
        print(f"已连接，监听 {seconds:.0f} 秒（Ctrl+C 结束）\n")
        tasks = []
        for svc in client.services:
            for ch in svc.characteristics:
                if "notify" in ch.properties or "indicate" in ch.properties:
                    def make_cb(uuid):
                        def cb(_sender, data: bytearray):
                            print(f"[{uuid[4:8]}] {len(data):>2}B  {data.hex().upper()}")
                        return cb
                    await client.start_notify(ch.uuid, make_cb(ch.uuid))
                    tasks.append(ch.uuid)
        # 顺便读一下只读特征
        for svc in client.services:
            for ch in svc.characteristics:
                if "read" in ch.properties:
                    try:
                        val = await client.read_gatt_char(ch.uuid)
                        print(f"[读] {ch.uuid[4:8]} = {bytes(val).hex().upper()}"
                              f"  ({ascii_from_hex(bytes(val).hex())!r})")
                    except Exception as e:
                        print(f"[读] {ch.uuid[4:8]} 失败: {e}")
        print()
        await asyncio.sleep(seconds)
        for u in tasks:
            try:
                await client.stop_notify(u)
            except Exception:
                pass
        print("\n监听结束")


async def blind_probe(addr_or_name: str, seconds: float = 12.0):
    """对未知协议的 BLE 串口设备试读：按 ETC 帧格式发 A5 C0，看是否有应答"""
    devs = await BleakScanner.discover(timeout=8.0, return_adv=True)
    target = None
    for addr, (dev, adv) in devs.items():
        name = (adv.local_name or dev.name or "")
        if addr.lower() == addr_or_name.lower() or name.lower() == addr_or_name.lower():
            target = dev
            break
    if target is None:
        print(f"未找到设备 {addr_or_name}")
        return

    print(f"连接 {target.address} …（试读模式：会向设备写入帧，有风险，仅用于自家设备）")
    async with BleakClient(target, timeout=20) as client:
        wr = nt = None
        gap = ("00001800-0000-1000-8000-00805f9b34fb",
               "00001801-0000-1000-8000-00805f9b34fb")
        for svc in client.services:
            if svc.uuid.lower() in gap:
                continue
            for ch in svc.characteristics:
                if ch.uuid.lower()[4:8].startswith("2a"):   # 跳过标准 GAP/GATT 特征
                    continue
                if wr is None and ("write" in ch.properties or "write-without-response" in ch.properties):
                    wr = ch
                if nt is None and ("notify" in ch.properties or "indicate" in ch.properties):
                    nt = ch
        if wr is None:
            print("该设备没有可写特征，无法试读")
            return
        print(f"写特征 {wr.uuid[4:8]}  收特征 {nt.uuid[4:8] if nt else '(无)'}")

        if nt:
            await client.start_notify(
                nt.uuid, lambda _s, d: print(f"  << {len(d):>2}B  {d.hex().upper()}"))

        for label, app in (("A5 C0 读编号", cmd_a5("C0")), ("A2 握手", cmd_a2())):
            print(f"发送 {label}")
            for f in build_frames(app):
                await client.write_gatt_char(wr.uuid, f, response=False)
                await asyncio.sleep(0.01)
            await asyncio.sleep(3.0)
        await asyncio.sleep(seconds)
        print("\n试读结束（以上 << 为设备回传的原始数据）")


async def run(args):
    profile = PROFILES[args.service]
    rows = await scan_devices(args.timeout)

    print("\n发现的 BLE 设备：")
    for r in sorted(rows, key=lambda x: -(x["rssi"] or -999)):
        mark = "  <== 目标" if match_profile(r["uuids"], profile) else ""
        uu = ",".join(u[4:8] for u in r["uuids"]) or "-"
        print(f"  {r['addr']:<20} {r['name'][:22]:<24} RSSI {r['rssi']:>4}  "
              f"服务短码[{uu}]{mark}")

    candidates = [r for r in rows if match_profile(r["uuids"], profile)]
    if not candidates and args.watch > 0:
        deadline = asyncio.get_event_loop().time() + args.watch
        print(f"\n等待 {profile['service'][4:8]} 设备出现（最多 {args.watch:.0f} 秒，Ctrl+C 取消）")
        while not candidates and asyncio.get_event_loop().time() < deadline:
            await asyncio.sleep(3)
            rows = await scan_devices(5.0)
            candidates = [r for r in rows if match_profile(r["uuids"], profile)]
            if not candidates:
                print("  …仍在等待")
    if not candidates:
        print(f"\n没有扫到带 {profile['service'][4:8]} 服务的设备。")
        print("提示：OBU 通常需要按压按键/插拔卡唤醒后才会广播 5~10 分钟；")
        print("      也可以先用 --probe <MAC> 查看某台设备暴露了哪些服务。")
        return

    target = candidates[0]
    print(f"\n连接 {target['addr']} ({target['name']}) …")

    dev = None
    for addr, (d, adv) in (await BleakScanner.discover(timeout=3.0, return_adv=True)).items():
        if addr.lower() == target["addr"].lower():
            dev = d
            break
    if dev is None:
        print("设备已离开，请重试")
        return

    async with BleakClient(dev, timeout=20) as client:
        sess = Session(client, profile, args.debug, args.rawlog)
        await client.start_notify(profile["notify"], sess.on_notify)
        print("已连接，等待 OBU 握手…")

        # 有的 OBU 不会主动发初始化请求，这里补一帧 A2 主动触发
        await sess.send_app(cmd_a2())
        try:
            await asyncio.wait_for(sess.ready.wait(), timeout=6.0)
            print("握手完成\n")
        except asyncio.TimeoutError:
            print("握手超时（可能不是该协议的 OBU，或需要按一下 OBU 按键）\n")

        async def flush():
            while not sess.result.empty():
                sess.result.get_nowait()

        # 1) OBU 编号
        await flush()
        data = await sess.request(cmd_a5("C0"))
        obu_id = ascii_from_hex(data[8:]) if data and data[2:4] == "00" else ""
        print(f"OBU 编号 : {obu_id or '读取失败 ' + (data or '')}")

        # 2) 电量
        await flush()
        data = await sess.request(cmd_a5("C2"))
        if data and data[2:4] == "00":
            batt = "".join(str(int(data[i:i + 2], 16) ^ 0x30) for i in range(0, len(data) - 1, 2))
            print(f"OBU 电量 : {batt}")
        else:
            print(f"OBU 电量 : 读取失败 {data}")

        # 3) 卡片信息
        await flush()
        data = await sess.request(cmd_a3("00", make_tlv(CARD_APDUS)), timeout=8.0)
        info = parse_card(data) if data else None
        if not info:
            print(f"卡片信息 : 读取失败 {data}")
        else:
            print("卡片信息 :")
            print(f"  卡号     : {info['card_no']}  (BCD 数字)")
            print(f"  卡类型   : {info['card_type']}")
            print(f"  车牌     : {info['plate'].strip()}  颜色码 {info['plate_color']}")
            print(f"  签发行日期: {fmt_date(info['signed_date'])}")
            print(f"  到期日期 : {fmt_date(info['expired_date'])}")
            print(f"  余额     : {fmt_balance(info['balance_raw'])}")

        await client.stop_notify(profile["notify"])


def main():
    ap = argparse.ArgumentParser(description="ETC OBU 蓝牙读取工具")
    ap.add_argument("--scan", action="store_true", help="只扫描并列出设备")
    ap.add_argument("--probe", metavar="MAC|名称", help="连接指定设备并列出服务")
    ap.add_argument("--sniff", metavar="MAC|名称", help="被动监听指定设备发出的原始数据")
    ap.add_argument("--blind", metavar="MAC|名称", help="对未知设备试读（按 ETC 帧格式发一帧 A5C0）")
    ap.add_argument("--service", default="artc", choices=list(PROFILES),
                    help="artc=FEE7 协议（默认），yt=粤通 FF17 协议")
    ap.add_argument("--timeout", type=float, default=8.0, help="扫描时长（秒）")
    ap.add_argument("--debug", action="store_true", help="打印收发的每个十六进制帧")
    ap.add_argument("--rawlog", metavar="文件", help="把收到的原始应答帧追加写入文件")
    ap.add_argument("--watch", type=float, default=0, help="持续等待设备出现，单位秒（0=不等待）")
    args = ap.parse_args()

    try:
        if args.scan:
            rows = asyncio.run(scan_devices(args.timeout))
            for r in sorted(rows, key=lambda x: -(x["rssi"] or -999)):
                uu = ",".join(u for u in r["uuids"]) or "-"
                print(f"{r['addr']:<20} {r['name'][:22]:<24} RSSI {r['rssi']:>4}  {uu}")
        elif args.probe:
            asyncio.run(probe(args.probe))
        elif args.sniff:
            asyncio.run(sniff(args.sniff))
        elif args.blind:
            asyncio.run(blind_probe(args.blind))
        else:
            asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\n已中断")


if __name__ == "__main__":
    main()





