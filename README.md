# CPP抢票助手 (cpp-ticket) v1.0

面向 **无差别同人站（AllCPP / CPP）** 的本地抢票工具。`v1.0`（`master` 分支）采用 **Go 后端 + Vue 3 前端** 前后端分离架构重写，前端产物通过 Go `//go:embed` 直接打包进**单个可执行二进制文件**，彻底告别 Python / Gradio 环境依赖，开箱即用。

> **免责声明与安全边界**
> 本项目为非官方开源工具，仅供个人学习与自用。
> 自动化请求可能违反 AllCPP 或主办方规则，存在限流、风控或账号受限风险，请遵守当地法律法规并合理控制请求频率，严禁代抢牟利、倒卖或商业化使用。
> 本工具**不破解验证码、不代答题、不伪造设备证明、不自动付款**，也不保证一定购票成功。

---

## 版本与分支说明

| 分支 | 版本 | 技术栈 | 状态 |
| --- | --- | --- | --- |
| `master`（当前） | **v1.0** | **Go + Vue 3 (TS + Vite) + `go:embed` 单文件** | 主力维护分支 |
| `old/v0.1` | v0.1 | Python + Gradio（原 `main` 分支） | 历史归档，不再新增功能 |

### v1.0 相对 v0.1 的主要升级

- **零 Python 依赖，单文件交付**：前端构建进 `web/dist` 后由 `go:embed` 直接嵌入 `bin/cpp-ticket`（约 8MB），无需配置 Python 虚拟环境。
- **彻底移除 HAR 抓包登录**：仅保留更安全直观的 **原生 iOS App 短信登录** 与 **浏览器 Cookie 导入** 两种方式。
- **基于实战日志重构抢票引擎**：
  - **通道拥挤不退避**：针对开票高峰期网关高频返回「通道拥挤，请稍后再试」（HTTP 403 / 200），不再做 `2s → 4s → 8s → 30s` 指数退避，严格按自定义间隔持续发射（最低支持 `50ms`，默认 `300ms`）；普通限流退避默认关闭且可按需勾选。
  - **毫秒级精准开抢**：多节点 4-时间戳 SNTP 多次采样取最低 RTT，开售前 `T-15s` 强制重校时钟消除长时间挂机漂移，支持 `0–500ms` 提前发射补偿网络 RTT，配合最后 `3ms` 高精度自旋等待。
  - **固定周期节拍 + 长连接预热**：按请求发起时刻扣除 RTT 计算下一次周期（Fixed-Rate Pacing），并在 `T-10s` 复检时预热 HTTP/1.1 Keep-Alive TLS 长连接，首单免去冷握手耗时。
  - **精准防重复下单**：使用 Go `httptrace` 识别请求是否已写入网络——建连/TLS 阶段失败安全重试；请求发出后若遇 5xx、读超时、断线或响应模糊，立即标记「结果不确定」并停单，防止重复锁单。
  - **SSE 实时遥测与干净退出**：通过 `/api/run/stream` 实时推送日志（2000 行环形缓冲 + 倒计时节流）与 RTT / 拥挤计数 / 校时偏移；按 `Ctrl+C` 立即取消活跃 SSE 连接并安全停止任务。

---

## 核心功能

1. **原生 iOS App 协议登录与下单**
   - 原生短信登录流程：匿名会话初始化 → 手机号状态检查 → 发送短信验证码 → 短信登录并校验用户状态（含答题状态提示）。
   - 备用方式：粘贴浏览器 Cookie（支持 `Cookie` 字符串或 JSON），按原生 App 协议校验后保存。
   - 下单走原生 App 支付宝建单接口 `POST https://www.allcpp.cn/api/ticket/pay/ali.do`，原生支持 `brotli` / `gzip` / `deflate` 解压、完整 iOS 设备头及毫秒签名。
2. **多票档并发抢票与拖拽分配购票人**
   - 支持同时多选多个票档（如 DAY1 + DAY2），每选一个票档即生成一张独立票档配置框，运行时按票档独立并发抢票（互不阻塞）。
   - 每个票档可单独设置购买张数，直接将上方「常用购票人」拖入右侧框中（支持框内拖拽排序、点击增删、一键清空与「同步到其他票档」）。
   - 支持**毫秒级**开售时间（北京时间 UTC+8，如 `2026-12-24 20:00:00.000`）。
3. **多渠道结果通知（Web 界面直接配置）**
   - 支持本机通知（macOS 系统通知 + Glass 提示音）及 **ntfy / Bark / Server酱 Turbo / PushPlus / Telegram** 远程推送。
   - 支持自定义触发事件（下单成功 / 结果不确定 / 需人工处理 / 失败 / 手动停止）与一键发送测试通知。
   - 通知内容严格脱敏，不包含账号、手机号、购票人信息、订单号或支付参数。

---

## 快速开始

### 环境要求

- **Go** `1.22+`
- **Node.js** `18+`（推荐 `pnpm`，也兼容 `npm`）

### 1. 一键构建单文件二进制

```bash
chmod +x build.sh
./build.sh
```

也可以使用 `Makefile`：

```bash
make build
```

构建完成后会在 `bin/cpp-ticket` 生成包含完整 Vue 3 前端的独立可执行文件。

### 2. 启动运行

```bash
./bin/cpp-ticket
```

启动后默认监听 `http://127.0.0.1:17880` 并自动打开浏览器。常用启动参数：

```bash
./bin/cpp-ticket --port 17890            # 指定监听端口
./bin/cpp-ticket --host 127.0.0.1        # 指定监听地址
./bin/cpp-ticket --no-browser            # 启动时不自动打开浏览器
./bin/cpp-ticket --data-dir ~/.cpp-alt   # 自定义本地私有数据目录
./bin/cpp-ticket --version               # 查看版本信息
```

按 `Ctrl+C` 可立即安全退出服务。

---

## 使用流程

界面分为三个标签页，按操作顺序排列：

1. **账号与通知（首页）**
   - 使用中国大陆手机号完成「原生 App 短信登录」（或展开备用方式粘贴浏览器 Cookie）。
   - 配置本机通知与 `ntfy` 等远程推送渠道，建议点击「保存并发送测试通知」确认送达。
2. **抢票工作台**
   - 输入活动 ID（如 `7454`）或 AllCPP 活动链接，点击「加载活动」。
   - 点击勾选一个或多个目标票档；在每个票档框内设定数量，并将上方常用购票人拖入右侧框中。
   - 核对右侧汇总卡片后，设置毫秒级开售时间、自定义重试间隔（ms）、提前发射（ms）与预热秒数，提前点击「开始抢票」。
   - 下单成功后该票档自动停止并推送通知，**请立即打开手机官方 CPP App →「我的票单」→「待付款」完成支付**。
3. **使用说明**
   - 内置快速操作指南、实战参数建议与安全注意事项。

---

## 本地开发与测试

### 前后端分离热更新开发

终端 1 启动 Go 后端服务：

```bash
make dev-backend
```

终端 2 启动 Vue 3 开发服务器（自动将 `/api` 代理至 `http://127.0.0.1:17880`）：

```bash
make dev-frontend
```

### 运行测试与类型检查

```bash
# Go 竞态检测与单元测试
go test -race ./...

# Vue TypeScript 类型检查
cd web && pnpm exec vue-tsc --noEmit
```

---

## 本地私有数据与隐私安全

v1.0 完全兼容 v0.1 的 `~/.cpp-ticket/` 目录格式，可直接复用已保存的登录态与通知配置。所有敏感文件均采用原子写入并强制设置 **`0600`（仅当前用户可读写）** 权限：

| 路径 | 用途 | 安全保护 |
| --- | --- | --- |
| `~/.cpp-ticket/credentials.json` | 原生 App Cookie 与 Token | `0600`，不输出到日志或接口 |
| `~/.cpp-ticket/app_profile.json` | 非敏感设备头配置 | `0600` |
| `~/.cpp-ticket/notifications.json` | 通知开关与远程推送密钥 | `0600`，切勿提交 Git |
| `~/.cpp-ticket/settings.json` | 最近使用的活动与策略参数 | 仅存本机 |
| `~/.cpp-ticket/pay/app_order_*.json` | 下单成功后保存的 `orderInfo` 原始回执 | `0600`，切勿分享 |

---

## 项目结构

```text
cpp-ticket/
├── cmd/cpp-ticket/main.go       # Go 单文件入口（CLI 参数、优雅退出、自动开浏览器）
├── internal/
│   ├── protocol/                # iOS App 协议常量、设备头、MD5 签名与错误提示词
│   ├── models/                  # 活动、票档、购票人、毫秒时间解析与脱敏视图
│   ├── store/                   # 0600 私有配置原子持久化与 Cookie 解析
│   ├── notify/                  # 本机通知与 ntfy/Bark/Server酱/PushPlus/Telegram
│   ├── cppclient/               # 原生 App 客户端、短信登录、多样本 SNTP、Brotli 与 httptrace
│   ├── runner/                  # 多票档并发抢票引擎（拥挤不退避、固定节拍、SSE 广播）
│   └── server/                  # REST API、SSE 实时流与 go:embed SPA 托管
├── web/                         # Vue 3 + TypeScript + Vite 前端工程
│   ├── embed.go                 # //go:embed all:dist 嵌入定义
│   └── src/                     # 页面组件、API 封装、类型定义与样式
├── build.sh                     # 一键构建前端并嵌入 Go 单文件脚本
└── Makefile                     # 构建、开发、测试与清理快捷命令
```

---

## 致谢与许可

- Fork 自：[mengmengjiang1999/cpp-ticket](https://github.com/mengmengjiang1999/cpp-ticket)
- 协议与实现参考：[mikumifa/biliTickerBuy](https://github.com/mikumifa/biliTickerBuy)、[miaowuawa/RanaRun](https://github.com/miaowuawa/RanaRun)
- 开源协议：[PolyForm Noncommercial License 1.0.0](LICENSE)
