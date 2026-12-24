# CPP抢票助手 · 原生 App 下单版

面向 **无差别同人站（AllCPP / CPP）** 的本地抢票工具。这个 fork 保留
[mengmengjiang1999/cpp-ticket](https://github.com/mengmengjiang1999/cpp-ticket) 的界面与执行框架，把默认下单和登录路径改成
**模拟 iOS App 的原生协议**；开票检测、失败重试、成功通知和购票人选择参考原生上游
[mikumifa/biliTickerBuy](https://github.com/mikumifa/biliTickerBuy) 的成熟做法，并按 AllCPP 的接口重新实现。

> **非官方工具，仅供个人学习与自用。**
> 自动化抢票可能违反 AllCPP 及主办方的规则，存在限流、风控或账号限制的风险。
> 请遵守当地法律和平台规则、控制请求频率；严禁代抢牟利、倒卖或商业化。
> 本工具不破解验证码、不代答、不伪造设备证明、不代付款，也不保证买到票。

## 这个分支有什么

- **网页可原生登录与通知配置**：首页「账号与通知」按本人抓包实现原生 App 短信流程：初始化匿名设备会话 → 检查手机号 →
  原生发送验证码 → 短信登录并校验账号；会话只保存到本机。旧浏览器 Cookie 与 `.har` 抓包导入保留在「备用方式」。同页可直接配置本机通知与 **ntfy / Bark / Server酱 / PushPlus / Telegram** 远程推送并一键测试。
- **多票档并发抢票与毫秒级开售**：工作台支持多选票档（如同时选 DAY1 与 DAY2），每选一个票档生成一个独立票档框，支持独立设置数量并**直接拖拽常用购票人**进入对应票档右侧框；开售时间精确到毫秒（如 `2026-12-24 20:00:00.000`），多票档并发抢票互不阻塞。
- **原生 iOS App 协议下单**：使用抓包中的 `appVersion`、`deviceVersion`、`deviceSpec`、`equipmentType`、
  `appHeader`、`mobileSource`、`User-Agent` 和原样 Cookie；POST `https://www.allcpp.cn/api/ticket/pay/ali.do`，
  JSON body 使用毫秒时间戳、5 位 nonce、反向转大写 MD5 签名。签名和下单参考 [RanaRun](https://github.com/miaowuawa/RanaRun)。
- **开售检测与复检**：到点前默认提前 10 秒重新核对官方票档和开售时间，官方推迟则跟着等；`stock` 模式持续检测
  “尚未开票 / 已开售但余票不足 / 余票足够”，检测到就绪立即提交。手动指定的第二波时间不会被接口旧时间改回去。
- **失败重试**：未开播/未开售、售罄、系统繁忙、连接超时与非不确定网络错误按间隔重试；403/429/通道拥挤指数退避
  （2 → 4 → 8 → 16 → 30 秒，单次封顶 30 秒）。人机校验/答题、限购/重复订单停止；5xx、读超时、断线、无法确认的
  下单响应标为“结果不确定”并立即停止，避免重复下单。
- **抢票结果通知**：默认开启 macOS 本机通知 + Glass 提示音（非 macOS 终端响铃）；可选 Bark、Server酱 Turbo、
  PushPlus、ntfy、Telegram。每渠道逐次指数退避重试、有超时；通知只含通用结果和官方 App 提示，不含账号、
  购票人、订单号、token 或支付信息；通知失败绝不影响已创建订单。
- **购票人选择**：网页勾选、终端 `purchasers`/`buyers` 查看、`prepare` 向导逐位选择并保持顺序；实名票档人数必须
  等于数量；`preflight` 只读复核购票人仍属于本人账号。
- **支付宝手动支付交接**：成功后把接口返回的 `orderInfo` 保存到本机私有文件（`0600`），**不打印支付载荷**；
  请立刻在手机官方 CPP App 的「我的票单 → 待付款」付款。本分支不内置自动付款或第三方支付链接转换。
- **演练保护**：`./cpp-app run` 不加 `--live` 只显示配置，不联网、不下单；`preflight` 只读。

## 最快上手：打开本地网页登录

在项目目录执行：

```bash
./cpp-ui
```

浏览器会打开 `http://127.0.0.1:17880`：

1. 顶部应用栏会直接显示当前登录状态；首页默认为「账号与通知」，包含 **原生 App 短信登录（推荐）** 与 **结果通知设置（ntfy 等远程推送）**：
   填手机号 → 点「发送验证码」→ 输入短信验证码 → 点「原生 App 登录」（也可展开「备用方式」直接导入 `.har` 抓包或浏览器 Cookie）。
   会发真实短信，请不要连续点击；接收的短信验证码只填在本机页面。
2. 切换到第二个标签页「抢票工作台」，左侧填活动 ID `7454` 或活动链接，点「加载活动」。
3. 在票档多选框中选择一个或多个票档（每多选一个下方即新增一个独立票档框），设置各票档数量，刷新并将常用购票人直接拖入对应票档右侧框中（拖入顺序即提交顺序），右侧「待下单核对」卡片会实时汇总金额与实名就绪状态。
4. 在工作台右侧核对北京时间（支持毫秒，如 `2026-12-24 20:00:00.000`）、重试间隔、开售前复检秒数与最长运行时间，开售前 5–10 分钟点击「开始抢票」。支付方式为原生 App 支付宝下单。
5. 成功后会触发本机及已配置的远程通知（可在首页「账号与通知」开关提示音、配置 ntfy 并一键测试），**立刻打开官方 CPP App →「我的票单」→「待付款」核对并付款**。

说明：本机已有有效抓包会话时，直接打开网页就能看到已登录；`./cpp-ui --port 17881` 可换端口，`--no-browser` 不自动开浏览器。
macOS 第一次本机通知可能需要在系统设置允许“脚本编辑器/Terminal/终端”发通知；静音可关闭提示音。

## 命令行：更精确的准备、预检与通知测试

```bash
# 本机已导入抓包登录态，先只读检查；如需改用短信登录：./cpp-app login
./cpp-app status
./cpp-app tickets --event 7454
./cpp-app buyers                # 也可用 ./cpp-app purchasers；只在本机终端显示实名资料

# 交互向导：选票档、数量、实名购票人（逐位选择）、开始时间、模式、间隔/时长
./cpp-app prepare

# 只读预检；不会提交订单
./cpp-app preflight

# 演练：不联网、不下单
./cpp-app run

# 确认无误后才加 --live：真实提交订单并可能占用额度
./cpp-app run --live
```

参数版准备（把 `<购票人ID>` 换成本人的 ID；`--warmup-seconds 10` 是默认开售前复检）：

```bash
./cpp-app prepare \
  --event 7454 --ticket 6525 --count 1 --buyer-id '<购票人ID>' \
  --start '2026-12-24 20:00:00' --mode submit --interval-ms 500 \
  --duration-minutes 15 --warmup-seconds 10
```

- `submit`：到点直接提交，并在开售前 `warmup-seconds` 秒复检官方票档与开售时间；适合已知时间的预售。
- `stock`：先低频轮询票档，接口确认已开售且余票足够才提交；适合回流/捡漏，默认间隔 1500ms。
- `--warmup-seconds 0` 可关闭开售前复检；手动 `--start` 的二开计划时间即使接口仍显示旧时间也不会被改回。

### 通知设置（默认无需配置）

```bash
./cpp-app notify status        # 只显示渠道，不显示 token
./cpp-app notify test          # 发一条测试通知，不代表抢票结果；默认会响一声

# 例：加一个 Bark（手机推送），token 只写进本机私有文件；别把 token 截图/上传
./cpp-app notify set --bark-token '<你的 Bark key>'
./cpp-app notify test

# 其他渠道：Server酱 Turbo / PushPlus / ntfy / Telegram
./cpp-app notify set --serverchan-key '<SendKey>'
./cpp-app notify set --pushplus-token '<token>'
./cpp-app notify set --ntfy-url 'https://ntfy.sh/<你的私有topic>'
./cpp-app notify set --telegram-bot-token '<token>' --telegram-chat-id '<chat_id>'

# 关闭本机声音/通知；控制触发事件（默认 success,uncertain,blocked）；清除全部远程渠道
./cpp-app notify set --no-sound
./cpp-app notify set --no-local
./cpp-app notify set --events success,uncertain,blocked,failed,stopped
./cpp-app notify set --clear-remote
```

远程 token 保存在 `~/.cpp-ticket/notifications.json`（权限 `0600`）。命令行参数可能进入 shell 历史，公共电脑建议改在本机终端运行并事后清理。
通知正文固定为通用提示，例如成功时为“原生 App 已返回下单成功。请立即打开官方 CPP App → 我的票单 → 待付款 完成支付。”

详细步骤、今晚/明晚二开处理、各状态处置见 **[App 模式操作手册](docs/APP_MODE.md)**；协议证据见 **[接口说明](docs/API.md)**。

## 数据目录与隐私

| 路径 | 内容 | 保护 |
| --- | --- | --- |
| `~/.cpp-ticket/credentials.json` | App Cookie/token | 权限 `0600`，等同账号密码，勿分享 |
| `~/.cpp-ticket/app_profile.json` | 非秘密设备头 | 权限 `0600` |
| `~/.cpp-ticket/app_config.json` | 票档/数量/时间/重试/实名购票人 ID | 权限 `0600`，含个人数据 |
| `~/.cpp-ticket/notifications.json` | 通知渠道 token/URL 与偏好 | 权限 `0600`，勿提交 Git |
| `~/.cpp-ticket/pay/app_order_*.json` | 成功后的 orderInfo/原始结果 | 权限 `0600`，含支付材料，勿分享 |
| 工作目录 `Stream-*.har` | 原始抓包与凭据 | 由你保管，本项目不上传，用后建议删除 |

数据目录可用环境变量 `CPP_TICKET_DATA_DIR` 修改。仓库与测试不含真实 token、手机号、订单或支付信息。

## 首次从源码安装 / 测试

需要 Python 3.11 或 3.12（当前目录已有可用 `.venv`）。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m pytest tests -q   # 167 项
.venv/bin/ruff check .
.venv/bin/ruff format --check cpp_ticket tests main.py app_cmd/ticker.py
```

依赖包含 `brotli`（抓包 App 请求声明 `Accept-Encoding: br`）。测试用模拟服务器/FakeSession/假通知渠道，不发送真实短信、不发真实通知、不提交真实订单。

## 重要边界与已验证范围

- **真实下单未试跑**：真实只读验证了账号、原生活动/票档/购票人、匿名设备会话与手机号检查；真实下单会使订单生效并占额度，
  因此只做参考向量和模拟测试，正确性依据 RanaRun 与公开 CP33 套件的 2026-12-17 历史实战记录，不保证平台未来不升级。
- **原生短信登录**：匿名设备会话初始化、已注册手机号检查已在真实接口只读验证；发送验证码与短信登录请求按 2026-12-24
  抓包的 URL、表单字段、Cookie/设备头实现并用模拟响应测试，**开发过程中没有向你真实发送短信或使用真实验证码完成登录**。
  若真实短信登录受平台调整影响，旧的抓包导入 `./cpp-app import-har` 仍可使用；不要反复点发送。
- **通知**：各远程渠道的请求格式、重试与隐私清理用模拟响应测试，未配置你的远程 token 做真实推送；本机通道用模拟 subprocess 测试，
  未在开发中主动弹窗打扰。首次 `notify test` 或真实成功时可确认系统通知权限。
- 原生 App 下单目前只实现支付宝（`ali.do`）；微信、自动付款、优惠券、选座、拼团、加购等不在范围内。
- 同账号/票档只跑一个单任务，不要在网页和多个终端同时启动；结果不确定时绝对不要重跑，先查官方 App 的待付款。
- 订单/支付信息有时效，开售后请留在手机官方 App 前；本工具不会自动付款。

## 项目结构（主要新增/变更）

```text
cpp-app                     原生 App 命令行入口包装脚本
cpp-ui                      打开本地网页界面的包装脚本
cpp_ticket/app_auth.py      根据登录抓包实现的原生匿名会话/短信发送/短信登录
cpp_ticket/app_signing.py   App 毫秒时间戳 / 5 位 nonce / 反转大写 MD5 签名
cpp_ticket/app_protocol.py  iOS 设备头配置模型与抓包默认值
cpp_ticket/app_client.py    原生 App 客户端：事件、票档、下单、支付宝 orderInfo
cpp_ticket/notify.py        本机 + Bark/Server酱/PushPlus/ntfy/Telegram 通知与安全重试
cpp_ticket/har_import.py    Stream HAR 安全导入
cpp_ticket/app_cli.py       login / import-har / status / tickets / buyers / prepare / preflight / notify / run
cpp_ticket/runner.py        开售复检、余票检测、失败重试、防重复下单、私有支付交接、通知触发
app_cmd/ticker.py           Gradio 网页：原生短信登录、选票/选实名购票人、通知与 App 下单
cpp_ticket/store.py         私有凭据/设备配置/通知配置/JSON 写入
docs/APP_MODE.md            详细操作手册与排错
tests/test_*.py             原有 Web 测试 + 新增 App/登录/通知/CLI/开售复检测试
```

## 后续规划（Planned Features）

- **Golang 前后端一体化重构与单文件打包**：在原生 App 下单流程实战验证稳定后，计划使用 Go 重写后端服务与现代化前端界面，并通过 `embed.FS` 将前端静态资源直接打包进单个 Go 可执行文件中，实现零 Python 环境依赖、跨平台开箱即用。

## 致谢与许可

- 本项目 fork 自：[mengmengjiang1999/cpp-ticket](https://github.com/mengmengjiang1999/cpp-ticket)
- 原生上游与功能参考：[mikumifa/biliTickerBuy](https://github.com/mikumifa/biliTickerBuy)（同为 PolyForm Noncommercial 1.0.0；
  本分支按 AllCPP 原生 App 接口重新实现开售复检、重试策略、结果通知和购票人选择，未复制其 B 站业务代码或代理池）
- 原生 App 签名、下单与历史实战参考：[miaowuawa/RanaRun](https://github.com/miaowuawa/RanaRun)、`zzy2670/CP33-CPP-Helper`；
  未复制 RanaRun 的支付转换私钥/模块
- 许可证：[PolyForm Noncommercial License 1.0.0](LICENSE)；请保留原许可、版权、致谢与 `Required Notice`

本项目与 AllCPP / 无差别同人站、COMICUP、哔哩哔哩官方均无关联。平台名称、接口与页面内容的相关权利归其各自权利人所有。
