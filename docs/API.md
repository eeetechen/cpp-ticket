# AllCPP 网页端接口说明（非官方整理）

本文记录 `cpp-ticket` 用到的 AllCPP 网页端接口，方便维护。接口来自公开网页/公开 SPA
打包文件的只读分析，**可能随平台更新而变化**。请勿用于绕过验证码、设备指纹、访问控制，
也不要对平台进行高频压力测试。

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

- 2026-12-23：整理自当前 CPP Web SPA 的公开打包文件与只读接口探测；当前票档接口在带上
  `ErrorWrap: json` 时可匿名读取。若平台后续修改字段或新增校验，需要同步更新客户端。
