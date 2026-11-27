# ETC OBU 蓝牙读取工具

在 PC（Windows）上通过蓝牙 BLE 直连 ETC 车载单元（OBU），读取设备与卡片信息：**OBU 编号、电量、ETC 卡号、卡类型、车牌、有效期、卡余额**。

无需拆机、无需读卡器，OBU 放在旁边按住按键唤醒即可。协议来自对微信 ETC 小程序的实现还原（服务 `FEE7 / FEC7 / FEC8`，埃特斯-杰通 ARTС 那一套）。

![界面截图](docs/screenshot.png)

## 下载即用（推荐，不用装 Python）

到 [Releases](https://github.com/houguang/etc-obu-ble-reader/releases/latest) 下载 `etc-obu-ble-reader-*-exe.zip`，解压后：

- **`ETC-OBU-Reader.exe`** —— 双击就能用（首次运行 Windows 会提示「已保护你的电脑」，点「更多信息」→「仍要运行」；exe 未签名属正常）
- **`ETC-OBU-CLI.exe`** —— 命令行版，用法同下面的 `etc_obu_reader.py`

包里带一份 `使用说明.txt`，图文步骤都在里面。

## 功能

- **图形界面**（`etc_obu_gui.py`）：扫描设备 → 连接 → 读取全部 / 单项读取 → 结果面板 + 十六进制通信日志
- **命令行工具**（`etc_obu_reader.py`）：扫描、探针、被动监听、盲发试读、完整读取，可 `--debug` 抓每一个收发帧
- **离线自检**（`etc_obu_selftest.py`）：不接硬件也能验证帧构造、TLV 组包、校验、字段解析

## 环境

- Windows 10/11，自带蓝牙适配器（CSR 狗、Intel 内置均可）
- Python **3.12**（tkinter 需要完整版安装，Microsoft Store 版可能缺 Tcl）
- 依赖只有一个：

```bash
pip install bleak
```

从源码跑或自己打包 exe，执行 `build_exe.ps1` 即可（需要 `pip install pyinstaller`）。

## 使用

图形界面：

```bash
python etc_obu_gui.py
```

协议下拉框保持「自动匹配 (FEE7/FF17)」，`扫描设备` → 选中带 `fee7 ← 目标` 的那一行 → `连接` → `读取全部`。

> OBU 只在唤醒窗口内可连接。搜得到但连不上（`DeviceNot Found`）说明它处于休眠广播，按一下 OBU 按键或插拔一次卡再连即可。

命令行：

```bash
python etc_obu_reader.py                 # 扫描 + 连接 + 读取全部
python etc_obu_reader.py --scan          # 只列出周边 BLE 设备
python etc_obu_reader.py --probe A0:3C:31:19:89:4B    # 连接并列服务特征
python etc_obu_reader.py --debug        # 打印每个十六进制收发帧
python etc_obu_reader.py --rawlog frames.txt          # 原始应答落盘
python etc_obu_selftest.py               # 离线自检（18 项）
```

## 协议速查

| 项目 | 值 |
|---|---|
| 服务 / 写 / 通知（ARTС） | `0000FEE7-…` / `0000FEC7-…` / `0000FEC8-…` |
| 服务 / 写 / 通知（粤通二代） | `0000FF17-…` / `0000FF02-…` / `0000FF03-…` |
| 外层帧 | `FE01` + 总长(2B 大端) + `7531` + 序号(2B) + 内层 |
| 内层帧 | `0A0012` + 长度 + 应用数据 + `1800` |
| 应用数据 | `33` + 包号 + 剩余包数 + 长度 + 内容 + XOR 校验 |
| 握手 | `A2`；鉴权应答 `2711` → `FE0100184E21…`；初始化 `2713` → `FE0100164E23…` |

命令：

- `A5 C0` 读 OBU 编号 → 应答 `B5 00 xx C0` + ASCII 数字
- `A5 C2` 读电量 → 应答 `B5 00 xx C2` + ASCII 数字（末两位为百分比）
- `A3 00` + TLV 读卡（APDU：`00A40000023F00`、`00A40000021001`、`00B095002B`、`805C000204`）

卡片字段偏移（对 TLV 第 3 段）：`card_type[16:18]`、`card_no[20:40]`、`signed_date[40:48]`、`expired_date[48:56]`、`plate[56:80]`（GBK，如 `BDFA` = 晋）、`plate_color[82:84]`；余额取第 4 段去掉末 4 位。

> 电量那一格偶尔会显示一串很长的数字并在括号里标注「未解出百分比」——那是把帧头一起参与 XOR 的原始串，OBU 没有回真实电量时就会出现，属于设备侧状态，不是解析错误。

## 已知限制

- 只覆盖 ARTС（FEE7）与粤通二代（FF17）两套；万集、聚利方案的 OBU 服务 UUID 不同，需要另做适配
- 记账卡没有电子钱包，余额一律显示为「无钱包余额」
- 不同省份发行的插卡式 1 代机，字段长度可能略有差异，遇到异常请开 `--debug --rawlog` 抓帧反馈

## 免责声明

本项目仅用于读取**自己名下**的 ETC 设备信息，便于查看电量与卡片状态。请勿用于伪造、篡改交易数据或绕过任何收费系统。**不要拆卸 OBU**——防拆开关一旦触发，设备会被标记失效，必须回发行方重新激活。

## License

MIT
