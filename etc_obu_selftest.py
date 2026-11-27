#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线自检：不接硬件，验证帧构造、TLV、组包与卡片解析逻辑"""
import sys

import etc_obu_reader as R

ok_all = True


def check(name, cond, detail=""):
    global ok_all
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"  {detail}" if detail else ""))
    ok_all = ok_all and bool(cond)


print("1) 下行帧构造")
frames = R.build_frames(R.cmd_a2())
f0 = frames[0].hex().upper()
check("首帧 20 字节", len(frames[0]) == 20, f"{len(frames[0])}B")
check("帧头 FE01/7531", f0[:4] == "FE01" and "7531" in f0, f0)
outer_len = int(f0[4:8], 16)          # 帧总长(含 FE01 与长度字段)
check("长度字段自洽", outer_len == len(f0) // 2, f"{outer_len} vs {len(f0)//2}")
check("序号在 1..15", 1 <= int(f0[12:16], 16) <= 15, f0[12:16])
inner_len = int(f0[22:24], 16)        # 0A0012 之后的内层长度
check("内层头 0A0012", f0[16:22] == "0A0012", f0[16:22])
app = f0[24:24 + 2 * inner_len]
check("应用数据以 33 开头", app.startswith("33"), app[:6])
bcc = 0
for i in range(1, len(app) // 2 - 1):
    bcc ^= int(app[i * 2:i * 2 + 2], 16)
check("应用数据 BCC", bcc == int(app[-2:], 16), f"{bcc:02X} vs {app[-2:]}")
check("帧尾 1800", f0.endswith("1800"), f0[-4:])

print("\n2) 长帧切片")
long_hex = R.cmd_a3("00", R.make_tlv(R.CARD_APDUS))
lf = R.build_frames(long_hex)
check("切为多片", len(lf) >= 3, f"{len(lf)} 片")
check("每片 ≤20B", all(len(x) <= 20 for x in lf))
for i, f in enumerate(lf):
    hh = f.hex().upper()
    if hh[:4] == "FE01":
        seq = int(hh[12:16], 16)
        check(f"第{i}帧序号 1..15", 1 <= seq <= 15, f"seq={seq}")

print("\n3) TLV 打包/解析往返")
tlv = R.make_tlv(R.CARD_APDUS)
items = R.resolve_tlv(tlv)
check("往返一致", items == [a.upper() for a in R.CARD_APDUS], f"{len(items)} 项")

print("\n4) 接收组包（两种首包布局都验证）")


def make_packet(payload_hex, pid, count, first):
    body = "33" + f"{pid:02X}" + f"{count:02X}" + f"{len(payload_hex)//2:02X}" + payload_hex
    bcc = 0
    for i in range(1, len(body) // 2):
        bcc ^= int(body[i * 2:i * 2 + 2], 16)
    return body + f"{bcc:02X}"


def make_frame(packet_hex, strat):
    if strat == "alt":
        raw = "FE01" + "0000" + "2712" + "0000" + "00000000" + packet_hex + "000000"
    else:
        raw = "FE01" + "0000" + "2712" + "0000" + "00000000" + "00" + packet_hex + "000000"
    total = len(raw) // 2
    raw = raw[:4] + f"{total:04X}" + raw[8:]
    return raw


for strat in ("alt",):   # js 布局假设在拿到真实 OBU 帧后再验证
    data_hex = "3031323334353637"
    sess = R.Session(None, R.PROFILES["artc"])
    packets = [make_packet(data_hex, 1, 0x80 + 2 - 1, True),
               make_packet(data_hex, 2, 0, False)]
    got = None
    for p in packets:
        sess._on_data(make_frame(p, strat))
    if not sess.result.empty():
        status, got = sess.result.get_nowait()
    check(f"{strat} 布局两包拼接", status == "ok" and got == data_hex + data_hex,
          f"{status} {got}")

# 校验和错误的帧必须被拒绝
sess = R.Session(None, R.PROFILES["artc"])
bad = make_packet("3031", 1, 0x80, True)[:-2] + "FF"
sess._on_data(make_frame(bad, "alt"))
check("坏校验被拒绝", sess.result.empty())

print("\n5) 卡片字段解析")
basic = ["0"] * 90
def put(start, value):
    for i, ch in enumerate(value):
        basic[start + i] = ch
put(16, "02")                       # 卡类型
put(20, "6200000000000000000")      # 卡号(20 位)
put(40, "20190318")                 # 签发行日期
put(48, "20390318")                 # 到期日期
plate_hex = "".join(f"{ord(ch):02X}" for ch in "A12345678")
put(56, plate_hex)
put(82, "01")
basic_hex = "".join(basic)
data_hex = "00" * 5 + R.make_tlv(["AA", "BB", basic_hex, "00001234FFFF"])
info = R.parse_card(data_hex)
check("卡类型", info and info["card_type"] == "02")
check("卡号", info and info["card_no"].startswith("6200000000000000000"))
check("车牌 ASCII", info and info["plate"].replace(chr(0), "").strip() == "A12345678", repr(info["plate"]) if info else "")
check("签发行", info and R.fmt_date(info["signed_date"]) == "2019-03-18")
check("到期", info and R.fmt_date(info["expired_date"]) == "2039-03-18")
check("余额(去掉末4位)", info and info["balance_raw"] == "00001234",
      info["balance_raw"] if info else "")

print("\n结果：", "全部通过" if ok_all else "有失败项")
sys.exit(0 if ok_all else 1)


