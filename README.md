# CPP抢票助手 · 原生 App 下单版

面向 **无差别同人站（AllCPP / CPP）** 的本地抢票工具。这个 fork 基于
[mengmengjiang1999/cpp-ticket](https://github.com/mengmengjiang1999/cpp-ticket)，把默认下单路径从已经无法下单的
网页 H5 接口改成了 **模拟 iOS App 的原生协议**。网页协议代码和原有测试仍保留作对照。

> **非官方工具，仅供个人学习与自用。**
> 自动化抢票可能违反 AllCPP 及主办方的规则，存在限流、风控或账号限制的风险。
> 请遵守当地法律和平台规则、控制请求频率；严禁代抢牟利、倒卖或商业化。
> 本工具不破解验证码、不代答、不伪造设备证明、不代付款，也不保证买到票。

## 这个分支做了什么

- **原生 iOS App 协议**：使用抓包中的 `appVersion`、`deviceVersion`、`deviceSpec`、
  `equipmentType`、`appHeader`、`mobileSource` 与 `User-Agent`，而不是浏览器 `Origin`/`Referer`/`Sec-Fetch-*` 头。
- **HAR 会话导入**：从本人 Stream 抓包中选最新的已登录 AllCPP App 请求，保留原样 Cookie（包括 App 带引号的
  `token`）和非敏感设备头；登录态与设备配置只写入本机私有目录（POSIX 权限 `0600`）。
- **App 签名下单**：订单提交到 `POST https://www.allcpp.cn/api/ticket/pay/ali.do`，JSON body 使用毫秒时间戳、
  5 位 nonce、反向转大写 MD5 签名。算法和密钥常量参考 [RanaRun](https://github.com/miaowuawa/RanaRun)。
- **支付宝手动支付交接**：成功后把接口返回的 `orderInfo` 保存到本机私有文件，**不打印支付载荷**；
  请立刻在手机官方 CPP App 的「我的票单 → 待付款」完成付款。本分支不内置自动付款或第三方支付链接转换。
- **终端向导与预检**：`./cpp-app prepare` 交互选择票档、数量、实名购票人、时间与模式；`preflight` 只读检查配置；
  `run` 不加 `--live` 只演练，绝不发下单请求。
- **防重复下单**：HTTP 5xx、读超时、断线、无法解析或缺少明确成功标识的响应都按“结果不确定”处理并停止重试；
  遇到人机校验、答题、限购/重复订单也会停止；403/429 的限流拥堵会指数退避（2 → 4 → 8 → 16 → 30 秒，单次封顶 30 秒）。

## 最快上手（命令行，推荐）

在本目录执行：

```bash
# 第一次使用：导入自己的抓包并做只读校验（本机已导入过则跳过）
./cpp-app import-har "/path/to/Stream-导出.har"

# 只读检查：账号、当前票档（默认活动 7454 = COMICUP 33）
./cpp-app status
./cpp-app tickets --event 7454
./cpp-app purchasers          # 仅在本机终端显示常用购票人，勿截图分享

# 交互向导：依次选择票档、数量、实名购票人、开售时间、模式与间隔
./cpp-app prepare

# 只读预检；不会提交订单
./cpp-app preflight

# 演练：只显示配置，不联网下单
./cpp-app run

# 到确认无误、准备开抢时才加 --live；它会真实提交订单并可能占用购买额度
./cpp-app run --live
```

也可以用参数非交互准备（把 `<购票人ID>` 换成本人账号里的 ID）：

```bash
./cpp-app prepare \
  --event 7454 --ticket 6525 --count 1 --buyer-id '<购票人ID>' \
  --start '2026-12-24 20:00:00' --mode submit --interval-ms 500 --duration-minutes 15
```

- `submit`：到点直接提交订单，适合已知准确开售时间的预售。
- `stock`：先低频轮询票档，余票足够才提交，适合回流/捡漏；默认间隔 1500ms。
- 配置中含购票人 ID，保存在本机数据目录（默认 `~/.cpp-ticket/app_config.json`，权限 `0600`），
  不包含 Cookie/token，但也不要上传或分享。
- 本机数据目录可用环境变量 `CPP_TICKET_DATA_DIR` 改到自己的私有目录。

详细操作、今晚/明晚的时间处理、支付步骤和排错见 **[App 模式操作手册](docs/APP_MODE.md)**。
协议与证据边界见 **[接口说明](docs/API.md)**。

## 原桌面界面（也已切到原生 App 下单）

```bash
.venv/bin/python main.py ui
# 或指定端口：.venv/bin/python main.py ui --port 17880
```

- 打开 `http://127.0.0.1:17880`，界面中的活动、票档、购票人和下单操作现由 `AppCppClient` 执行。
- 支付方式固定为原生 App 的支付宝下单；成功后请到手机官方 CPP App 付款。
- 界面里的密码/短信/Cookie 登录仍走原账号接口；**最稳妥的是先在终端 `./cpp-app import-har <抓包>`**，
  让原生网关所需的设备 Cookie 一并导入。若界面登录后原生接口校验失败，请用命令行导入抓包，不要反复提交订单。
- 原网页 H5 下单实现保留在 `CppClient` 中，仅用于兼容旧测试/对照，不再是本分支的默认下单路径。

## 首次从源码安装

需要 Python 3.11 或 3.12（当前目录已带有可用的项目虚拟环境 `.venv`）。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m pytest tests -q
.venv/bin/ruff check .
```

本项目依赖包含 `brotli`，因为抓包中的 App 请求声明 `Accept-Encoding: gzip, deflate, br`，响应也确实使用 Brotli 压缩。

## 重要边界与风险

- **没有在真实开售中执行真实下单**：新增客户端只对真实接口做了只读验证；下单请求的正确性来自
  RanaRun 公开实现，以及公开 CP33 套件 `zzy2670/CP33-CPP-Helper` 内置 RanaRun 的 2026-12-17 交接记录，
  并用模拟服务器做了单元测试。平台随时可能更新签名或校验，
  首次真实使用仍存在失败/协议变更风险，不能保证锁单成功。
- 原生 App 下单目前只实现支付宝通道（`ali.do`）；微信、自动付款、优惠券、选座、拼团、加购等不在范围内。
- 同一活动/票档只跑一个单任务，不要在多个终端或界面重复启动；下单结果不确定时不要重跑，先查官方 App 的待付款。
- 订单/支付链接有时效，请开售后留在手机官方 App 前，收到成功提示立即核对并付款。
- 登录态、设备配置、配置和支付信息只保存在本机，不应提交到 Git 或发给别人；抓包本身含账号凭据，用完建议妥善删除。

## 开发与测试

```bash
.venv/bin/python -m pytest tests -q   # 122 项，覆盖原 Web 逻辑与新增 App 签名/客户端/HAR/CLI/安全分支
.venv/bin/ruff check .
.venv/bin/ruff format --check cpp_ticket tests main.py app_cmd/ticker.py
```

测试不访问真实账号、不提交真实订单：签名使用参考实现向量，HTTP 使用 FakeSession，CLI 用 FakeAppClient，
预检/演练不会调用下单。真实只读联调与下单安全分支见操作手册。

## 项目结构（本分支新增/变更）

```text
cpp-app                     原生 App 命令行入口包装脚本
cpp_ticket/app_signing.py   App 毫秒时间戳 / 5 位 nonce / 反转大写 MD5 签名
cpp_ticket/app_protocol.py  iOS 设备头配置模型与抓包默认值
cpp_ticket/app_client.py    原生 App 客户端：事件、票档、下单、支付宝 orderInfo
cpp_ticket/har_import.py    Stream HAR 安全导入（只选最新已登录 allcpp 请求）
cpp_ticket/app_cli.py       import-har / status / tickets / purchasers / prepare / preflight / run
cpp_ticket/runner.py        保留等待、轮询、防重复下单；新增私有支付交接与指数退避
cpp_ticket/store.py         私有凭据/设备配置/JSON 写入
docs/APP_MODE.md            今晚/明晚开票操作手册
tests/test_app_*.py         新增签名、客户端、CLI 测试
```

## 致谢与许可

- 上游项目：[mengmengjiang1999/cpp-ticket](https://github.com/mengmengjiang1999/cpp-ticket)
- 原生 App 签名与下单协议参考：[miaowuawa/RanaRun](https://github.com/miaowuawa/RanaRun)；未复制其支付转换私钥/模块
- 更早的界面与打包思路来源：`biliTickerBuy`、`b_ticket`、`xiaomang-ticket`
- 许可证：[PolyForm Noncommercial License 1.0.0](LICENSE)；请保留原许可、版权和致谢

本项目与 AllCPP / 无差别同人站、COMICUP 官方无关联。平台名称、接口与页面内容的相关权利归其各自权利人所有。
