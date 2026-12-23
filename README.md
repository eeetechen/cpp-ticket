# 小芒抢票助手（xiaomang-ticket）

基于 `b_ticket`（其上游为 [biliTickerBuy](https://github.com/mikumifa/biliTickerBuy)）的界面、打包与
macOS 适配思路重构出来的小芒演出抢票工具。**原 `b_ticket` 项目未被修改**，本仓库是独立 fork 的
新项目。

> 非官方工具，仅供个人学习与自用。请遵守小芒平台规则、当地法律及 [LICENSE](LICENSE) 中的
> 非商业使用条款。使用自动化抢票可能触发平台风控，责任自负。

界面预览（浅色 / 深色模式均强制高对比可读）：

| 首页 | 演出加载 |
| --- | --- |
| ![首页](docs/screenshot.png) | ![演出加载](docs/screenshot-event.png) |
| ![深色首页](docs/screenshot-dark.png) | ![深色演出加载](docs/screenshot-dark-event.png) |

## 功能

- 手机短信验证码登录；也支持从浏览器登录态导入 `HDCN` / `uuid`（在平台要求滑块验证时使用）。
- 输入小芒演出链接或商品 ID 加载演出与票档，查看场次、价格、库存提示；
  开售时间根据商品信息（`online_time_ms` / 开售倒计时）**自动填写**，可手动修改。
- 演出与票档配置支持**导出 / 导入**（JSON）：含演出与全部票档快照、所选票档/数量/
  观演人及开售、重试等设置，可在另一台电脑或稍后恢复；「开始抢票」页也可直接
  导入，并显示**要抢的演出、票档、数量、开售时间**概要供开抢前核对。
- 加载实名观演人、按顺序选择观演人；支持下单预检。
- 开售时间按北京时间（UTC+8）精确等待；可选“开售瞬间直接下单重试”或仅在有票时下单（蹲回流）。
- 自动处理订单队列（`/order/create` → `/order/query`），必要时回退到直接下单接口。
- 下单成功后自动获取支付宝/微信 H5 支付码并显示二维码（只生成支付信息，不会自动付款）。
- 订单队列已提交后不会盲目重复下单；网络结果不确定时停止重试，避免重复订单。
- macOS 与 Windows 共用一套代码；提供 PyInstaller 打包配置与 GitHub Actions 构建流程。

## 快速使用

### 直接下载桌面版

在仓库的 **Releases** 页面下载对应平台压缩包：

| 平台 | 文件 |
| --- | --- |
| macOS Apple Silicon | `xiaomang-ticket-macos-arm64.zip` |
| macOS Intel | `xiaomang-ticket-macos-x64.zip` |
| Windows x64 | `xiaomang-ticket-windows-x64.zip` |

- macOS：解压后把 `XiaomangTicket.app` 拖入“应用程序”。未签名应用首次打开如被拦截，请右键选择
  “打开”，或在“系统设置 → 隐私与安全性”中允许。
- Windows：解压后运行 `XiaomangTicket.exe`。如被 SmartScreen 拦截，可选择“更多信息 → 仍要运行”。
- 启动后会自动打开本地页面 `http://127.0.0.1:17870`。程序不会上传登录态到任何第三方服务。

更详细的平台说明、端口/数据目录和从源码构建方法见 [PLATFORMS.md](PLATFORMS.md)。

### 从源码运行（macOS / Windows）

需要 Python 3.11 或 3.12。

```bash
# macOS / Linux
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python main.py ui

# Windows PowerShell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe main.py ui
```

也可以安装命令行入口：

```bash
.venv/bin/pip install -e .
.venv/bin/xmt ui
```

常用参数：

```text
xmt ui --port 17870          # 指定端口
xmt ui --no-browser          # 不自动打开浏览器
xmt ui --host 127.0.0.1      # 默认只监听本机
xmt --version
```

## 使用步骤

1. **登录**：在“账号登录”输入手机号并获取验证码。若触发滑块验证，在浏览器登录
   `https://m.ecom.mgtv.com/login` 后，将 `HDCN` 和 `uuid` cookie（或整段 cookie）导入。
2. **加载演出**：在“演出与票档”粘贴小芒演出链接/ID，点击“加载演出”，选择票档和数量。
3. **选择实名观演人**：点击“刷新观演人”，勾选观演人。多选时按顺序使用 `idcard_ids`，
   开售后观演人信息通常无法修改。
4. **开售时间自动填写**：加载演出时会读取商品信息中的开售时间
   （`online_time_ms` 绝对时间，或 `status=-4` 的开售倒计时），自动填入
   “开始抢票”页的开售时间框（格式 `2026-12-31 20:00:00`，北京时间）；
   商品信息未提供开售时间时该框留空，表示立即运行。你也可以手动修改这个值。
5. **开始抢票**：程序会先做订单预检，再提交订单。成功后请立即支付。

配置可复用：在“演出与票档”页底部点「导出配置」生成 JSON 文件（保存在
`xmt_data/exports/`，页面会给出下载入口）。导入有两个入口，效果相同：

- **“开始抢票”页顶部「导入抢票配置」**（推荐，开抢前最后一步）：导入后页面
  直接显示要抢的演出、票档、数量、开售时间与重试设置概要，并回填全部字段；
- “演出与票档”页底部「导入配置」：回填演出、票档、数量、观演人与设置，
  演出信息区同步刷新。

登录态也可迁移：在“账号登录”页「导出登录态 / 导入登录态」之间搬运
ticket/uuid（文件等同账号密码，仅限本人可信设备，用完即删）。

抢票前请先在小芒 App/网页中完成实名认证、添加常用观演人；如活动需要预填备注/抢票信息，
请先在官方页面完成“抢票设置”。

## 当前限制

- 不支持自动破解滑块/图形验证码。遇到平台要求验证时，请先在浏览器登录/操作后再导入最新登录态。
- 不自动付款；支付码可能因支付渠道、风控或订单状态而生成失败，订单仍会保留。
- 不支持选座、优惠券/红包、拼团、定金预售、加购赠品等非标准流程；不保证所有活动都能下单。
- 强制自定义备注/图片类信息暂不提供填写界面，但会尝试使用官方“抢票设置”中已保存的预填值。
- 仅支持单任务；停止时若订单已提交到队列，会等待当前队列结果，避免丢单。
- 接口来自小芒 H5 端逆向，平台更新后可能需要调整；请理性设置重试间隔。

## 开发与测试

```bash
.venv/bin/python -m pip install -e . pytest ruff
.venv/bin/python -m pytest tests -q
.venv/bin/ruff check .
```

测试覆盖请求签名、登录参数 AES 加密、订单队列/回退逻辑、订单载荷与本地凭据存储；不依赖真实账号。
接口细节与逆向说明见 [docs/API.md](docs/API.md)。

### 自行打包

GitHub Actions 的 `Build desktop apps` 工作流会在 push `v*` tag 或手动触发时构建 Windows x64、
macOS arm64、macOS x64 三个发行包，并上传为 Actions artifact；带 tag 时自动创建 GitHub Release。
本地 macOS 可执行：

```bash
.venv/bin/pip install "pyinstaller~=6.20.0"
.venv/bin/pyinstaller main.spec
```

## 项目结构

```text
main.py                 CLI 入口（默认 ui）
app_cmd/ticker.py       Gradio 界面与事件处理
xiaomang/client.py      小芒 HTTP 客户端与签名请求
xiaomang/crypto.py      xm_dig_v1 / dysign / masign / AES
xiaomang/orders.py      订单预检结果 → 下单载荷
xiaomang/runner.py      定时、库存/队列、重试与支付码
xiaomang/store.py       本机登录态/设置保存
tests/                  单元测试与公开 API 样例
```

## 致谢与许可

- 上游 B 站项目：[biliTickerBuy](https://github.com/mikumifa/biliTickerBuy)
- 本项目的直接 fork 来源：`b_ticket`（macOS 适配版）
- 许可证：[PolyForm Noncommercial License 1.0.0](LICENSE)，请保留原许可与版权声明。

本项目与小芒/芒果 TV 官方无关联。平台名称、接口与页面内容的相关权利归其各自权利人所有。
