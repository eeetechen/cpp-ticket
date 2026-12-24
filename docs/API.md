# AllCPP 接口说明（原生 App 默认，网页端保留作对照）

本文记录 `cpp-ticket` 用到的 AllCPP 接口，方便维护。**当前分支默认使用原生 iOS App 协议**；
文末保留原网页端 H5 接口作历史对照。原生协议来自本人 Stream 抓包的只读分析以及 RanaRun 的公开研究，
**可能随平台更新而变化**。请勿用于绕过验证码、设备指纹、访问控制，也不要对平台进行高频压力测试。

## 原生 App 协议（当前默认路径）

### 证据与边界

- `2026-12-24` 的 Stream 抓包为 iOS App `3.27.8`、设备 `27.0.1`，包含已登录账号信息、原生活动详情、票档、
  常用购票人和请求头/ Cookie，**不包含实际下单请求**。
- `GET /rest/my`、`GET /api/event/getEventMainDetail.do`、`GET /allcpp/ticket/getTicketTypeList.do`、
  `GET /allcpp/user/purchaser/getList.do` 已用导入会话真实只读验证。
- 原生登录前半段已真实只读验证：`GET /api/event/getRecommendEventMain.do?type=0` 能初始化匿名设备 Cookie；
  `GET /api/checkAccount/phone` 能识别抓包中已注册手机号。发送短信与提交验证码按抓包实现并模拟测试，
  开发中没有发真实短信，真实短信送达/验证码登录后段需用户在本人设备完成一次验证。
- 下单 endpoint、签名算法、JSON 请求体和 `result.orderInfo` 来自 [RanaRun](https://github.com/miaowuawa/RanaRun)
  的 `utils/signer/gen.py`、`utils/ticket/purchase.py`、`utils/urls.py`，并与公开 CP33 套件
  `zzy2670/CP33-CPP-Helper` 内置 RanaRun 的 2026-12-17 实战交接记录交叉核对；
  **本项目没有对真实账号发过下单请求**。真实开售先用测试/只读预检验证，任何协议变更都可能使锁单失败。

### 认证与设备头

登录 Cookie 在 `.allcpp.cn` 域共享，核心是 `token` 和 `JSESSIONID`，并保留 App 匿名设备 Cookie
（抓包中为 `JALKSJFJASKDFJKALSJDFLJSF`）以及网关 Cookie（`acw_tc`、`cdn_sec_tc`）。
抓包请求的 `token` 值带双引号发送（值中含 `+`、`/`、`=`），HAR 导入器保留原始引号与值，不自行解码/重编码。

原生 App 请求头（抓包值，`cpp_ticket/app_protocol.py` 提供默认值与 HAR 覆盖）：

```text
appVersion: 3.27.8
equipmentType: 0
deviceVersion: 27.0.1
deviceSpec: iOS
mobileSource: iOS
appHeader: mobile
User-Agent: CPP/3.27.8 (iPhone; iOS 27.0.1; Scale/3.00)
Accept: */*
Accept-Language: zh-Hans-CN;q=1
Accept-Encoding: gzip, deflate, br
Connection: keep-alive
```

不发送网页 SPA 的 `Origin`、`Referer`、`Sec-Fetch-*` 或 `ErrorWrap`。下单 POST 显式带
`Content-Type: application/json`。本项目仅重放本人账号的普通请求签名，**不会伪造设备证明或绕过任何校验**。

### 原生 App 手机号短信登录（网页/CLI 使用）

抓包显示 App 登录前先通过公开接口获得匿名设备 Cookie，再在同一个会话中发短信、查账号并登录：

```http
GET https://www.allcpp.cn/api/event/getRecommendEventMain.do?type=0
```

该公开请求使用原生设备头，响应会设置 `.allcpp.cn` 下长期的 `JALKSJFJASKDFJKALSJDFLJSF` 设备 Cookie，
以及 `acw_tc`、`cdn_sec_tc`、`JSESSIONID`。抓包中发短信前已有该设备 Cookie，本项目新登录时现取而不是硬编码。

```http
GET https://user.allcpp.cn/api/checkAccount/phone?country=86&phone=<手机号>
GET https://user.allcpp.cn/api/code/phone?country=86&phone=<手机号>
POST https://user.allcpp.cn/api/login/phone/code
Content-Type: application/x-www-form-urlencoded

country=86&phone=<手机号>&phoneCode=<短信验证码>
```

- 发短信是原生 GET，不带旧网页的签名字段；成功正文如 `SUCCESS:提交成功！`，失败/限流会返回 HTTP/JSON 错误。
- 登录表单字段为 `country`、`phone`、`phoneCode`，在请求体而不是 URL 查询串；请求和后续请求共用同一会话 Cookie。
- 成功响应 JSON 含 `token`，并 `Set-Cookie` 更新 `JSESSIONID`/`token`。抓包后续请求的 `token` Cookie 是带双引号的
  原 token 值（token 本身可能含 `+`、`/`、`=`）；客户端写入正式凭据时同样用带引号值，并保留从 www 域取得的
  `JSESSIONID`/网关 Cookie/匿名设备 Cookie，随后调用 `/rest/my` 校验。
- Cookie 的域名/优先级与原始引号由 `cpp_ticket/app_auth.py` 处理；错误信息不包含手机号、验证码、token 或带查询参数的 URL。
- 网页端连续“发送验证码 → 输入验证码登录”必须复用同一个 `AppAuthClient`（内存中的待验证会话），重启页面/进程后需重新发送。

### 只读接口

```http
GET https://user.allcpp.cn/rest/my
GET https://www.allcpp.cn/api/event/getEventMainDetail.do?eventmainid=7454
GET https://www.allcpp.cn/allcpp/ticket/getTicketTypeList.do?eventMainId=7454
GET https://www.allcpp.cn/allcpp/user/purchaser/getList.do
```

与原网页接口的差异：原生活动详情路径是 `/api/event/getEventMainDetail.do`，参数全小写 `eventmainid`；
票档与购票人路径沿用原路径但携带 App 头/Cookie。已登录的原生票档响应为 `{ticketMain, ticketTypeList}`，
购票人响应为数组，字段与原模型兼容。

### 原生支付宝下单（参考实现路径，未真实下单验证）

```http
POST https://www.allcpp.cn/api/ticket/pay/ali.do
Content-Type: application/json

{
  "timeStamp": "<13 位 Unix 毫秒时间戳字符串>",
  "nonce": "<5 位大写字母，字母表 ABCDEFGHJKMNPQRSTWXYZ>",
  "sign": "<32 位小写 MD5 hex>",
  "ticketTypeId": "6525",
  "count": 1,
  "purchaserIds": "<逗号分隔的实名购票人 ID；无实名可为空字符串>"
}
```

每次提交生成新 nonce 与毫秒时间戳，签名为：

```text
raw = "cpp2C0T2y5u0m7a2d9l" + timeStamp + nonce + ticketTypeId + "mKSEDLushKSIJSISHMNFEDNSUYQEAVJSfwp"
sign = md5( raw[::-1].upper() )  # 先整体反转再转大写，UTF-8 编码，hex 小写
```

签名代码见 `cpp_ticket/app_signing.py`，测试向量与 RanaRun `generate_signature` 一致。
成功响应参考形状（字段名以当时平台为准）：

```json
{
  "isSuccess": true,
  "message": "success",
  "result": {
    "orderInfo": "Alipay SDK orderInfo 字符串（支付材料，勿公开）",
    "orderId": 123456
  }
}
```

`orderInfo` 是支付材料，客户端放在 `OrderReceipt.pay_payload`（`repr` 隐藏）并在成功时保存到本机
`pay/app_order_*.json`（权限 0600），**不打印，不自动付款，不内置第三方的支付链接转换私钥/脚本**。
请立刻打开官方 CPP App「我的票单 → 待付款」核对并付款。

### 错误、限流与防重复

- `isSuccess: false` 且 `message` 明确：库存不足/余票不足等可隔间隔重试；尚未开售/开票时间未到可重试；
  “拥挤/通道拥挤/频繁/稍后再试”按限流处理；限购、已购买、重复、订单已存在停止；答题/人机校验/账号异常停止。
- HTTP 403 且为通道拥堵/限流语义时按限流退避，不应误判为登录失效；HTTP 401 或普通 403 仍按认证/风控失败。
- HTTP 5xx、读超时、连接中断、非 JSON/HTML 且无法确认、200 但缺少明确 `isSuccess` 及订单证据：均视为
  **结果不确定**，立即停止，不重发；用户必须到官方 App「待付款」核实。
- `TicketRunner` 对限流采用 2 → 4 → 8 → 16 → 30 秒指数退避（封顶 30 秒）；`stock` 模式低频轮询余票。
  不要通过多进程/多账号叠加绕过限流。

## 原网页端接口（兼容保留）

## 域名

| 用途 | 域名 |
| --- | --- |
| 活动详情、票档、购票人、下单 | `https://www.allcpp.cn` |
| 登录、账号信息、短信 | `https://user.allcpp.cn` |
| Web SPA | `https://cp.allcpp.cn` |

浏览器 SPA 会携带 `.allcpp.cn` 域下的 Cookie 跨域访问 `user.allcpp.cn` 与 `www.allcpp.cn`。
本工具使用两个核心 Cookie：

- `token`：账号令牌，登录成功响应的 JSON/Set-Cookie 中返回；
- `JSESSIONID`：传统票务接口的会话 Cookie。

请求统一带 `ErrorWrap: json` 等浏览器头。**不带 `ErrorWrap` 时，未登录请求可能返回登录 HTML；
带上后则更常返回 JSON/HTML 重定向，便于客户端判断。**

## 登录

### 账号密码登录

```http
POST https://user.allcpp.cn/api/login/normal
Content-Type: application/x-www-form-urlencoded

account=<手机号/邮箱/账号>
password=<密码>
phoneAccountBindToken=
thirdAccountBindToken=
```

成功响应 JSON 含 `token`，`Set-Cookie` 设置 `token` 与 `JSESSIONID`。失败时可能返回 HTTP 500，
正文为：

```json
{"code": -998, "description": "账号不存在,或者密码错误", "success": false}
```

### 发送短信验证码

当前 SPA 调用：

```http
GET https://user.allcpp.cn/api/code/phone/web?country=86&phone=13800000000&sign=<md5(phone+"sms")>
```

`sign` 为 `md5(f"{phone}sms")`。返回纯文本/JSON，成功包含 `SUCCESS`/`提交成功`。
旧版 `/api/code/phone?country=&phone=` 仅作为回退。

### 短信验证码登录

```http
POST https://user.allcpp.cn/api/login/phone/code?country=86&phone=...&phoneCode=...&thirdAccountBindToken=
Content-Type: application/x-www-form-urlencoded

（空 body）
```

当前 SPA 将参数放在 query，POST 空 body。成功后同样返回 `token` 并设置 Cookie。

### 账号信息

```http
GET https://user.allcpp.cn/rest/my
```

需要 `token` Cookie。返回用户对象，关键字段：

- `id`
- `nickname`
- `account` / `phone`
- `accountStatus`：`1` 为正常；`2` 表示尚未完成答题，不能购票。

## 活动与票档

### 活动详情（公开）

```http
GET https://www.allcpp.cn/allcpp/event/getEventMainModel.do?eventMainId=7454
```

主要字段：`id`、`name`、`typeName`、`cityName`、`areaName`、`enterAddress`、`enterTime`、
`endTime`、`logoPic.picUrl`、`description`。注意 `description` 是活动介绍 HTML，不是错误信息。

### 票档列表

```http
GET https://www.allcpp.cn/allcpp/ticket/getTicketTypeList.do?eventMainId=7454
```

在带上 `ErrorWrap: json` 时当前可匿名访问；未登录情况下旧接口可能重定向到登录页。

响应结构：

```json
{
  "ticketMain": {
    "id": 2033,
    "name": "COMICUP 33 游客票",
    "eventName": "COMICUP 33",
    "eventMainId": 7454,
    "type": 0
  },
  "ticketTypeList": [
    {
      "id": 6525,
      "ticketName": "DAY1 普通票",
      "ticketPrice": 10800,
      "ticketDescription": "...",
      "remainderNum": 4,
      "purchaseNum": 4,
      "lockNum": 0,
      "sellStartTime": 1798020000000,
      "realnameAuth": true,
      "square": "DAY1"
    }
  ]
}
```

- 价格单位为分。
- `sellStartTime` 可能是毫秒时间戳，也可能是北京时间字符串；`cpp_ticket.models.parse_time_ms`
  两种都支持。
- `remainderNum` 为剩余数量；`purchaseNum` 为每人限购；`lockNum` 为当前已锁定/占用数量。
- `realnameAuth` 为 true 时，下单需要提供与数量一致的实名购票人 ID。
- `square` 用于区分多日票（如 `DAY1`、`DAY2`）。

### 实名购票人

```http
GET https://www.allcpp.cn/allcpp/user/purchaser/getList.do
```

需要登录。返回数组，每项含 `id`、`realname`、`idcard`、`mobile`、`validType`。

## 下单

### 请求签名

购票请求每次生成 32 位随机 nonce 和秒级时间戳：

```text
sign = md5("2x052A0A1u222" + timestamp + nonce + ticketTypeId + "2sFRs")
```

先按字符串拼接，再对 UTF-8 字节取 MD5 十六进制摘要。nonce 字符集与网页端一致：

```text
ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz2345678
```

`cpp_ticket/signing.py` 中包含实现与测试向量。

### 微信支付（当前 Web 流程）

```http
POST https://www.allcpp.cn/allcpp/ticket/buyTicketWeixin.do
    ?ticketTypeId=6525
    &count=1
    &nonce=<nonce>
    &timeStamp=<timestamp>
    &sign=<sign>
    &payType=1
    &purchaserIds=1,2
```

当前 `cp.allcpp.cn` Web SPA 的订单页使用 `payType=1`（H5 支付流程），而不是旧 PC 页面的 `payType=0`。
`payType=0` 的旧接口在 2026-12-23 开售时返回过“当前渠道暂不支持下单”，不要再用作主路径。
`purchaserIds` 用逗号连接；不需要实名时可省略。POST body 为空。

成功响应可能是：

```json
{
  "isSuccess": true,
  "result": {
    "orderid": 123456,
    "mweburl": "https://pay.example/wechat?..."
  }
}
```

前端会跳转到 `result.mweburl`（并附加 `redirect_url`），退而使用 `result.body`。本工具把
`mweburl`/URL 形式的 `body` 作为支付链接；若 `result.code` 仍是二维码 payload，也兼容保存为二维码。
旧的 `result.code`（`weixin://...`）不再作为唯一成功标志。

### 支付宝（当前 Web 流程）

```http
POST https://www.allcpp.cn/allcpp/ticket/buyTicketAliWapPay.do
    ?ticketTypeId=6525
    &count=1
    &nonce=<nonce>
    &timeStamp=<timestamp>
    &sign=<sign>
    &purchaserIds=1,2
```

当前 Web SPA 使用 `buyTicketAliWapPay`，成功时 `result.body` 是一个支付宝 H5 付款 URL（不再是旧
`buyTicketAlipay` 返回的自动提交 HTML 表单）。旧接口 `buyTicketAlipay` 仅保留在旧 PC 页面代码里。
`ticketInfo` 参数属于旧 PC 流程，当前 WAP 接口不使用。

### 错误/风控响应

- `isSuccess: false` 且带 `message`：显式拒绝。常见消息包括“库存不足”“尚未开售”“限购”“请完成人机校验”“通道拥挤，请稍后再试”。
- “当前渠道暂不支持下单”可能是开售瞬间旧 PC 渠道/未就绪的瞬态错误，不应作为永久终止；当前工具会继续重试。
- HTTP 302/重定向到 `/login` 或返回登录 HTML：登录态失效。
- HTTP 500 且带 JSON：本工具在下单流程中将其视为**结果不确定**，停止重试，避免重复订单。
- 网络读超时/连接中断：同样视为结果不确定。

本工具不会自动完成 `aliyun` 滑块（`NoCaptcha`）或答题。遇到“请完成人机校验”时会停止并提示：

> 到 CPP 官网/App 手动完成验证，重新登录或导入最新 Cookie 后再试。

## 待付款订单

```http
GET https://www.allcpp.cn/api/tk/getList.do?type=0&sort=0&index=1&size=30
```

需要登录。响应 `result.data` 为数组，字段包括 `id`、`eventName`、`ticketName`、`square`、
`ticketCount`、`state` 等。以下单成功后返回的 `orderid` 可在此列表中核对是否出现。

## 参考行为

- 活动链接格式：`https://cp.allcpp.cn/#/ticket/detail?event=7454`；
  旧活动页格式：`https://www.allcpp.cn/allcpp/event/eventMain.do?eventMainId=7454`。
- 票档列表会按 `ticketMainId`、`square`、价格、ID 排序，以便界面稳定显示。
- 下单成功后本工具会尝试查询待付款列表；查询失败只记录警告，不影响已成功创建的订单。

## 更新记录

- 2026-12-24：新增原生 iOS App 默认客户端、HAR 导入、原生签名/JSON 下单与官方 App 支付交接；
  只真实只读验证了会话/票档/购票人，下单路径来自 RanaRun 并用 mock 测试。
- 2026-12-24（后续）：按抓包补齐原生登录（匿名设备 Cookie 初始化、手机号检查已真实只读验证；短信发送/验证码登录
  后段模拟测试未真发短信）；新增开售前票档/时间复检、通知渠道与购票人别名，均不改变真实下单安全边界。
- 2026-12-23：整理自当前 CPP Web SPA 的公开打包文件与只读接口探测；当前票档接口在带上
  `ErrorWrap: json` 时可匿名读取。若平台后续修改字段或新增校验，需要同步更新客户端。
