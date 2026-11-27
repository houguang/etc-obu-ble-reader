# ETC 小程序源码分析报告

分析时间：2026-11-27
分析对象：`C:\Users\houguang\Downloads\` 下 4 个解包目录

---

## 一、先纠正一个包的对象

| 目录 | 实际内容 | 蓝牙代码 |
|---|---|---|
| `wx91d27dbf599dff74_unpacked` | **京东小程序**（域名全部是 jd.com：api.m.jd.com / wq.jd.com / oilcard.m.jd.com 等） | **0 处**，全包搜不到 bluetooth / createBLEConnection |
| `wxb17f5d5d01db8949_unpacked` | **ETC 业务小程序**（域名 etczs.net，含票根 pss.txffp.com、发票 piaogen 页面） | **469 处**，含 5 家 OBU 厂商 SDK |
| `wx069ba97219f66d99_unpacked` | 只有 4 个框架 js，无业务代码 | 0 |
| `wx2b03c6e691cd7370_unpacked` | 只有 appservice/pageframe + components，无蓝牙 | 0 |

结论：**`wx91d27dbf599dff74` 里没有 ETC 接口也没有蓝牙代码，你要找的东西在 `wxb17f5d5d01db8949_unpacked`。** 下文全部基于后者。

---

## 二、接口地址

### 1. 环境配置（`internal/etc.js`，原始源码明确写的）

```js
$env: "__production__",
$request_url:               "https://api.etczs.net",              // PHP 主网关
$request_url_recon:         "https://apply.etczs.net",            // 激活/发行/续期
$request_url_java:          "https://api.etczs.net",              // Java 服务
$request_url_java_pack_manage: "https://gw.etczs.net",            // 套餐管理
$request_url_switch:        "https://front-file.etczs.net",       // 开关/配置
$request_url_swoole:        "https://sw.etczs.net",                // swoole 长连接服务
$bi_url:                    "https://bigdata2.etczs.net",         // 埋点
$cos_url:                   "https://etc-file.etczs.net",         // 文件/图片
$faq_cos_url:               "https://wecos.etczs.net",            // 静态资源 FAQ（1810 处引用，多为图片）
$request_url_etc_tolls:     "https://etctoll.etczs.net",          // 通行费/扣费
$socket_url:                "wss://chatkf-session.etczs.net",     // 客服 WebSocket
$chatkf_host:               "https://chatkf.etczs.net",           // 客服
```

测试环境分支（非 production/stag）：`bd-test.etczs.net`（埋点）、`dev.api.etczs.net`（通知）。

票根（发票）独立网关：

```js
$pg_request_url: "https://pss.txffp.com/pss/app/common/wxaapi",
$pg_notice_url:  "https://gw.etczs.net"
```

其它外部依赖：`apis.map.qq.com`（腾讯地图逆地址）、`creditcardapp.bankcomm.com`、`c.pingan.com`、`auth.fenqile.com`、`h5.xiaodoukj.com`、`image.yidianlingyi.cn`、`web-cos.golcer.cn`。

### 2. 请求封装

- 路径全部写成相对形式 `"/xxx/yyy"`，由拦截器拼 `$request_url`；个别接口在 apis 层直接写全 `$request_url_recon + "/activate/..."`。
- `apis/bluetooth.js` 的请求会额外合并 `OFFLINE_INFO`（本地缓存的离线信息），激活类请求还会带 `x-activate-authorize` 头（来自 `user.proxyActInfo.authorizeCode`，代理激活授权码）。
- 版本号 `$version: "7.0.261107"`，`$app_id: 1`。

### 3. 接口总览

全包共提取到 **1007 条唯一业务路径**，已导出为 `endpoints_all.txt`（路径 + 出现次数，制表符分隔）。按模块前缀分布：

| 前缀 | 用途 | 条数量级 |
|---|---|---|
| `/api/etc-invoice-business/...` | 发票（卡费/服务费/货车费/补偿） | 最多 |
| `/api/invoice-main/piaogen/...` | 票根发票、卡绑定、抬头 | 多 |
| `/api/activity/...`、`/api/activity-mgmt/...` | 拉新、邀请奖励、抽奖、优惠券 | 多 |
| `/api/etc-saleafter-main/saleafter/...` | 售后、设备检测、重新激活 | 多 |
| `/api/apply/frontend/...` | 申办、银行、设备引导、订单 | 中 |
| `/api/member-pro/...`、`/api/etc-coupon/...` | 会员、优惠券 | 中 |
| `/activate/*`、`/renew/*` | OBU 激活、续期、序列号扫描 | 少但关键 |
| `/api/tolls/...`、`/api/activity/tolls/bill/...` | 通行账单 | 少 |

**和蓝牙/设备强相关的接口（可直接用）**

```
POST https://apply.etczs.net/activate/activate-apply        获取激活密钥
POST https://apply.etczs.net/activate/activate-ui           获取车辆信息(含激活UI)
POST https://apply.etczs.net/activate/activate-result-notify 激活结果回执
POST https://apply.etczs.net/activate/activate-error-report  激活错误上报
POST https://apply.etczs.net/activate/card-renew-apply       卡续期
POST https://apply.etczs.net/activate/serial-scan            序列号扫描
POST /apply/activate-apply       (ETC 卡激活密钥, 粤通)
POST /apply/activate-succeed     (激活成功回执)
POST /apply/activate-failed      (激活失败)
POST /apply/allow-activate       (激活放行)
POST /common/jin-yi-crypt        (金溢加解密)
POST /common/jin-yi-crypt-yue-tong (粤通金溢加解密)
POST /protobuf/encode            (protobuf 编码)
POST /apply-taxi-company/activate-apply|activate-succeed  (出租车公司)
POST /api/etc-saleafter-main/saleafter/check/device-check    设备检测
POST /api/etc-saleafter-main/saleafter/check/device-check-v2 设备检测 v2
GET  /api/etc-saleafter-main/saleafter/check/device-check-record 检测记录
GET  /api/etc-saleafter-main/saleafter/check/device-tutorial 检测教程
GET  /api/apply/frontend/device-guide/get-guide-by-device    按设备取安装引导
```

---

## 三、蓝牙相关代码

### 1. 模块地图（`pages/deviceTesting/`，即「设备检测」页）

| 厂商 | 模块 | 广播服务 | 写特征 | 通知特征 |
|---|---|---|---|---|
| 埃特斯 / 杰通(artc) | `utils/artc/artcBleUtil.js` + `internal/JieTongArtcBle.js` | `FEE7` | `FEC7` | `FEC8` |
| 金溢(jinyi) | `utils/jinyi/utils/GenvictBleUtil.js` | `FEE7` | `FEC7` | `FEC8` |
| 埃特斯二代 / 粤通(artc2) | `utils/artc2/utils/artcNSBleUtilYueTong.js` | `FF17` | `FF02` | `FF03` |
| 万集(wanji) | `utils/wanji/utils/wjBleAPI.js` | 动态取服务列表 | — | — |
| 云星宇 / 聚利(JL) | `utils/yunxingyu/utils/JLObuSDK/*` | 动态取服务列表 | — | — |

完整 UUID：

```
服务(扫描/连接校验): 0000FEE7-0000-1000-8000-00805F9B34FB   (也写作 "FEE7")
写  特征:            0000FEC7-0000-1000-8000-00805F9B34FB   (Write)
通知特征:            0000FEC8-0000-1000-8000-00805F9B34FB   (Notify)

粤通/artc2:
服务:                0000FF17-0000-1000-8000-00805F9B34FB
写  特征:            0000FF02-0000-1000-8000-00805F9B34FB
通知特征:            0000FF03-0000-1000-8000-00805F9B34FB

源码中出现的另一个自定义 UUID(另一路业务):
01D91D30-84B1-44B9-AD0C-64E2DFF0E8F0
```

### 2. 连接流程（artcBleUtil.js 原文逻辑）

1. `wx.startBluetoothDevicesDiscovery({ services: ["FEE7"] })` —— **只扫广播里带 FEE7 服务的设备**，靠这一条就把 OBU 和别的设备区分开。
2. `wx.stopBluetoothDevicesDiscovery()` → `wx.createBLEConnection({deviceId})`，整体 20 秒超时（回调码 100）。
3. `wx.getBLEDeviceServices` 校验存在 `FEE7`；失败返回 5。
4. `wx.getBLEDeviceCharacteristics` 校验同时存在 `FEC7`(写) 和 `FEC8`(通知)；失败返回 6/7。
5. 对 `FEC8` 打开 `notifyBLECharacteristicValueChange`；失败返回 8。

### 3. 发送（下行）

```js
wx.writeBLECharacteristicValue({
  deviceId, serviceId: "0000FEE7-...", characteristicId: "0000FEC7-...",
  value: Uint8Array
})
```

- 长帧按 40 个十六进制字符（20 字节）切片逐包发送，失败重试 3 次、间隔 200ms，仍失败回调 14。
- 每帧自增序号 1..15，循环使用。

### 4. 帧格式

内层：

```
"0a0012" + 长度(1B) + 应用数据 + "1800"
```

外层：

```
"fe01" + 总长(2B) + "7531" + 序号(2B) + 内层
```

应用数据（多包时）：

```
"33" + 包号(1B) + (首包 ? 0x80 + 总包数 : 剩余包数)(1B) + 本包长度(1B) + 数据 + XOR 校验(1B)
```

### 5. 收包与应答

- 首包从第 5、6 字节取总长度：`T = 2 * parseInt(hex.slice(4,8), 16)`，累加到 `T` 为止；超长报错 12。
- 命令字在 `hex.slice(8,12)`：

| 命令 | 含义 | 应答 |
|---|---|---|
| `2711` | 鉴权请求 | `fe0100184e2100010a06080012024f4b1206313233313234` |
| `2713` | 初始化请求 | `fe0100164e2300020a06080012024f4b10001800` + `2000`，240ms 后发 A2，4s 后再发一次 A2 |
| `2712` | 数据包 | 多包时首包版本号 `p = byte - 128 + 1`，逐包 XOR(BCC) 校验；拼包后去掉前 8 hex 与末 2 hex（校验位） |

### 6. 命令集（A2~A8、AB，`artcDataUtil.js`）

| 命令 | 作用 | 构造 |
|---|---|---|
| `A2` | 握手/心跳 | 负载 `"a2"` |
| `A3` | 读（APDU 透传） | `"a3" + 子命令 + 长度(2B) + 数据` |
| `A4` | 写 | 同上 |
| `A5` | 短指令 | `"a5" + 长度(1B) + 指令码` |
| `A6/A7/A8/AB` | 其它控制/密钥类 | 长度 + 数据 |

`A5` 的两个实际用途（`JieTongArtcBle.js`）：

- `A5 C0` → 读 OBU 编号：返回包 `slice(8)` 起按 ASCII 解码即 OBU ID。
- `A5 C2` → 读电量：逐字节 `48 ^ byte` 累加得到电量值。

`A3` 读卡（子命令 `00`，数据为 TLV 打包的 APDU 序列）：

```
00A40000023F00      SELECT MF
00A40000021001      SELECT DF/EF 0010(卡基本信息)
00B095002B          READ BINARY 0x95，43 字节
805C000204          GET BALANCE（电子钱包余额）
```

返回解析（`s = resolveTLV(resp.slice(10))`，共 4 段）：

- `s[2]` 卡基本信息：`[20:40]` 卡号、`[16:18]` 卡类型、`[40:48]` 签发行日期、`[48:56]` 到期日、`[56:80]` 车牌 ASCII、`[82:84]` 车牌颜色
- `s[3]` 余额（去掉末 4 位）

TLV 打包规则（`makeTLV`）：`80 + 总长 + Σ[序号(1B) + 长度(1B) + 内容]`，总长 >128 时用 `80 + 长度字节数 + 长度`。

### 7. 错误码

`2` 停止扫描失败 · `3` 连接失败 · `4` 取服务失败 · `5` 无 FEE7 · `6` 取特征失败 · `7` 缺 FEC7/FEC8 · `8` 订阅失败 · `9` 鉴权失败 · `10` 初始化失败 · `11` 握手失败 · `12` 数据长度越界 · `13` BCC 校验不通过 · `14` 发送失败 · `100` 20 秒超时

---

## 四、和你手上设备的关系（重要）

这个 app 认的是上面那几组 UUID（FEE7/FEC7/FEC8 或 FF17/FF02/FF03）。

而你 PC 上刚连上的 **EDIFIER BLE**（`B4:E7:B3:EA:4F:4E`）只暴露了：

```
00001800-...（通用访问）
4809F701-1A48-11E9-AB14-D663BD873D93（私有服务）
```

**`4809F701` 这套 UUID 在整个 ETC 包里一次都没出现**，说明它不是这套 App 能驱动的 OBU 型号，Windows 端也就没有任何现成协议可用。真正的 ETC OBU 插上/连上后，广播里应该能看到 `FEE7` 或 `FF17` 服务。

排查建议：把 OBU 通电后再扫一次（贴在前挡风玻璃上的那种，需要按压/插卡唤醒，很多型号只在唤醒后 5~10 分钟内广播），看广播服务是不是 FEE7 或 FF17；如果始终只有 4809F701，那多半是别的蓝牙设备串号了。

---

## 五、附带文件

- `endpoints_all.txt` —— 1007 条接口路径全量清单（路径 + 出现次数）
