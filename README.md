# CPP抢票助手 · Go + Vue 单文件原生 App 版

面向 **无差别同人站（AllCPP / CPP）** 的本地抢票工具。本分支（`feat/go-vue`）使用 **Go 后端 + Vue 3 (TypeScript + Vite) 前端** 前后端分离重构，完全不依赖 Python；前端构建产物通过 Go `//go:embed` 直接打包进单个可执行二进制文件中，开箱即用。

> **非官方工具，仅供个人学习与自用。**
> 自动化抢票可能违反 AllCPP 及主办方的规则，存在限流、风控或账号限制的风险。
> 请遵守当地法律和平台规则、控制请求频率；严禁代抢牟利、倒卖或商业化。
> 本工具不破解验证码、不代答、不伪造设备证明、不代付款，也不保证买到票。

## 核心特性

- **Go + Vue 前后端分离 + `go:embed` 单文件打包**：后端基于 Go 标准库 `net/http` + SSE 实时日志流，前端基于 Vue 3 + Vite + TypeScript；开发期支持独立热更新代理，发布期一键将 `web/dist` 嵌入单个 `bin/cpp-ticket` 二进制文件，无任何 Python 运行时依赖。
- **原生 iOS App 协议下单与登录**：
  - 首页「账号与通知」支持原生 App 短信登录（匿名会话初始化 → 手机号检查 → 短信发送 → 短信登录校验），备用方式支持粘贴浏览器 Cookie（已移除 HAR 抓包导入）。
  - 下单走原生 App 支付宝建单接口 `POST https://www.allcpp.cn/api/ticket/pay/ali.do`，支持 `brotli` / `gzip` / `deflate` 解压与完整 iOS 设备头及毫秒签名。
- **基于实战日志的成功率优化**：
  - **通道拥挤不退避**：针对开售高峰期网关高频返回「通道拥挤，请稍后再试」（HTTP 403 / 200），不再触发指数退避，严格按自定义间隔（支持低至 `50ms`）固定频率持续提交。
  - **开售前 T-15s 多样本 NTP 重校准 + 亚毫秒自旋**：避免长时间提前挂机产生时钟漂移，结合最后 3ms 无抖动自旋与可选「提前发射 (ms)」补偿网络 RTT。
  - **固定周期节拍（Fixed-Rate Pacing）与 TLS 长连接预热**：按请求开始时间扣除 RTT 计算下次发射时刻，并在 T-10s 复检时预热 HTTP Keep-Alive 长连接。
  - **精准防重复下单**：利用 Go `httptrace` 判断请求是否已发包；建连失败安全重试，已发包后的读超时/断线/5xx 立即标记「结果不确定」并停止，杜绝重复下单。
- **多票档并发 + 拖拽分配购票人**：
  - 支持同时多选多个票档（如 DAY1 + DAY2），每多选一个票档新增一个独立票档框。
  - 每个票档框可独立设置购买数量，并将上方「常用购票人」直接拖入右侧框中（支持框内拖拽排序、点击兜底、以及一键「同步到其他票档」）。
- **多渠道结果通知**：支持本机通知（macOS 通知 + Glass 提示音）及 **ntfy / Bark / Server酱 Turbo / PushPlus / Telegram** 远程推送；通知正文不含账号、购票人、订单号或支付信息。

## 快速构建与运行

需要 Go 1.22+ 与 Node.js 18+（推荐 pnpm）。

### 一键打包为单个二进制文件

```bash
chmod +x build.sh
./build.sh
```

运行打包好的单文件程序（自动打开浏览器 `http://127.0.0.1:17880`）：

```bash
./bin/cpp-ticket
```

常用参数：

```bash
./bin/cpp-ticket --port 17881          # 指定端口
./bin/cpp-ticket --no-browser          # 不自动打开浏览器
./bin/cpp-ticket --data-dir ~/.cpp-alt # 自定义私有数据目录
./bin/cpp-ticket --version             # 查看版本
```

### 前后端分离开发模式

终端 1 启动 Go API 服务：

```bash
make dev-backend
```

终端 2 启动 Vue 3 开发服务器（自动将 `/api` 代理至 `http://127.0.0.1:17880`）：

```bash
make dev-frontend
```

### 运行测试

```bash
go test -race ./...
```

## 本地私有数据与安全

兼容既有 `~/.cpp-ticket/` 目录，所有敏感文件采用原子写入并强制 `0600` 权限：

| 路径 | 内容 | 保护 |
| --- | --- | --- |
| `~/.cpp-ticket/credentials.json` | 原生 App Cookie / token | 权限 `0600`，勿分享 |
| `~/.cpp-ticket/app_profile.json` | 非秘密设备头 | 权限 `0600` |
| `~/.cpp-ticket/notifications.json` | 通知渠道配置与密钥 | 权限 `0600`，勿提交 Git |
| `~/.cpp-ticket/settings.json` | 上次使用的活动与策略参数 | 仅存本机 |
| `~/.cpp-ticket/pay/app_order_*.json` | 成功下单后的 `orderInfo` 原始结果 | 权限 `0600`，勿分享 |

## 目录结构

```text
cmd/cpp-ticket/main.go         Go 单文件入口（HTTP 服务 + 自动打开浏览器）
internal/protocol/             iOS App 协议常量、设备头与 MD5 签名
internal/models/               活动、票档、购票人、毫秒时间与脱敏模型
internal/store/                0600 私有配置持久化与 Cookie 解析
internal/notify/               本机与 ntfy/Bark/Server酱/PushPlus/Telegram 通知
internal/cppclient/            原生 App 客户端、短信登录、多样本 NTP、brotli 与 httptrace
internal/runner/               高并发 Go 抢票引擎（通道拥挤不退避、固定节拍、SSE 广播）
internal/server/               REST API、SSE 日志流与 go:embed 静态资源托管
web/                           Vue 3 + Vite + TypeScript 前端工程与 embed.go
build.sh / Makefile            前端构建并嵌入 Go 二进制的一键脚本
```

## 致谢与许可

- Fork 自：[mengmengjiang1999/cpp-ticket](https://github.com/mengmengjiang1999/cpp-ticket)
- 协议与架构参考：[mikumifa/biliTickerBuy](https://github.com/mikumifa/biliTickerBuy)、[miaowuawa/RanaRun](https://github.com/miaowuawa/RanaRun)
- 许可证：[PolyForm Noncommercial License 1.0.0](LICENSE)
