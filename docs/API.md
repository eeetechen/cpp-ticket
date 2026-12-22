# 小芒 H5 接口与签名说明

本文记录本工具实现所依据的 H5 端协议，便于平台变更后维护。接口信息来自 2026 年 12 月公开的
`m.ecom.mgtv.com` 前端脚本（`index.bfe129b7.js` 及相关 chunk）和公开接口的抓包验证。
平台升级后实际参数/地址可能变化，请以实测为准。

## 1. 请求通用参数与 `xm_dig_v1`

除 `mgenuc` 登录接口外，主要接口在 `https://mgecom.api.mgtv.com`；搜索在
`https://mgesq.api.mgtv.com`；手机验证码/登录在 `https://mgenuc.api.mgtv.com`；
订单队列在 `https://mgexh.api.mgtv.com`。

每个由 Axios 发出的请求都带有公共参数：

```text
device, deviceid, did, osVersion, mod, mf, net, callback,
_support=10100001, osType=h5, h5osSys=ios, src="", origin=mweb,
rch="", source_channel="", uastr=<User-Agent>, smVersion=1.0.0,
app_key=xmweb
```

已登录时额外带 `uuid`、`ticket`（来自登录态）。H5 也会把这两个值写入 `.mgtv.com` 的 cookie
（`uuid`、`HDCN`）。

GET 请求把公共参数、业务参数一起放在 query；JSON POST 把公共参数合并进 JSON body；
表单 POST 把公共参数合并进 form body。

`xm_dig_v1` 的算法：

1. 解析 query（URL 解码、`+` 当空格），删除 `dysign`，保留其他字段；
2. 如果调用方传入了 JSON 对象 body，排序对象键后序列化成紧凑 JSON，作为 `body` 字段加入；
3. 删除空字符串/null 的顶层字段，按 key 排序，序列化成不 URL 编码的 `k=v` 形式；
4. 拼接 `&app_secret=004936783f4854b1825a027e3d6f2cd6`，整体转小写，取 MD5。

表单请求的 body 不参与签名（H5 先把表单转成 `URLSearchParams` 再调用签名器）。所有业务请求
最后把签名写入 query 的 `xm_dig_v1`。`xiaomang/crypto.py` 中的 `xm_dig_v1` 与 H5 的
`xP()` 行为一致，测试包含 H5 抓包向量。

## 2. `dysign` 与 `masign`

H5 在订单预检/下单接口上还会附加两个字段：

- `dysign`：`Base64(XXTEA(JSON, key))`，JSON 为
  `{"uuid":user_uuid,"reunixtime":server_seconds}`；
- `masign`：同结构但多一个随机 `salt`，并要求 Base64 文本满足平台版本字段给定的前后缀条件
  （当前 `version_ma_big=2xiaomang`、`version_ma_si=xm`）。

密钥是字符串的 MD5（小写十六进制）：

```text
dy: string xiaomang = "<uuid>|<version>";
ma: string ma = "<uuid>|<version>";
```

`version` 来自登录后 `GET /user/home/info` 的 `data.version`（H5 当前返回空字符串），
`version_ma_*` 也来自该响应。`reunixtime = floor(server_now_ms / 1000)`；`salt` 的 H5 表达式为：

```text
(floor(random() * 2**32) + 1) * 38833
```

XXTEA 与常见实现一致：字符串 UTF-8、数据末尾追加长度、key 为 MD5 十六进制字符串的字节。
`masign` 循环到 `candidate <= version_ma_big and version_ma_si in candidate` 为止
（H5 上限 100000 次）。

## 3. 登录

### 发送验证码

`GET https://mgenuc.api.mgtv.com/v3/GetMobileCode`

```text
invoker=mecom
operation=mobilecodelogin
mobile=AES-ECB-PKCS7-Base64(手机号)
smscode=86                      # 国家/地区码，不是短信验证码
xmencrypt=1
sign=md5(lower("invoker=mecom&mobile=<手机号>&operation=mobilecodelogin&secret_key=2121mab10235cb"))
```

AES 密钥固定为 `mgeXmAesKey16bit`。响应 code=200 或 106 视为发送成功；2199/2299 表示需要 H5
滑块验证。

### 验证码登录

`POST https://mgenuc.api.mgtv.com/MobileCodeLogin`

无 body，参数放在 query：

```text
invoker=mecom
mobile=AES(手机号)
smscode=86                      # 国家/地区码
mobilecode=AES(短信验证码)
xmencrypt=1
```

登录成功时 `data` 含 `uuid`、`ticket`；若 `relate_mobile=false`，需要先在官方 App 绑定手机号。
之后用 `GET /GetUserInfo?ticket=...&invoker=mecom&t=...` 校验并读取昵称。

## 4. 演出、票档与观演人

- `GET /goods/info/dynamic?goods_id=...&jd_province=&jd_city=&area_switch=0`：商品/票档/库存；
  `goods_type` 为 12 或 29 且带 `ticket_info` 时是演出票。
- `POST /search/commodity`：关键词搜索（`keyword/sugg/pageNum/pageSize/orderBy/order/forbidCorrection/filter/qsrc/origin_filter`）。
- `GET /idcard/list?act_id=...&ticket_sku_id=...`：可用的实名观演人；
  `act_id`、`ticket_sku_id` 来自商品详情的 `ticket_info.act_id` 与 SKU 的
  `xiaomang_ticket_info.sku_id`。
- `GET /ticket/setting?goods_id=...`：官方抢票预设置（地址、备注预填、预约等）。

票档库存按钮主要看 `buy_limit_count` 和 `store_count_text`：`buy_limit_count=0` 且显示无货
通常表示售罄/不可购买；开售前的 `status=-4` 可配合 `online_time_sec` 倒计时。

## 5. 下单

### 预检

`GET /order/goods/check`

```text
goods_id, sku_id, goods_num, coupon_code_id=0, dysign
```

响应提供订单类型、实名观演人要求、地址/联系人、备注预填与 `id_card` 等信息。H5 在下单前调用它，
本工具也在开售后、提交订单前刷新该接口。

### 订单队列

H5 优先调用：

`POST https://mgexh.api.mgtv.com/order/create?client_order_type=<order_type>`

JSON body 是公共参数合并后的订单载荷。响应 `data`：

```text
order_status=0      # 已出结果，order_result 为 {code,msg,data}
order_status=1/2    # 处理中/排队，使用 task_id 轮询
order_status=10000  # 回退到直接下单
```

轮询接口：`GET /order/query?task_id=...`。队列任务提交后，本工具不会因为用户点击“停止”而撤销
已提交的排队任务，会等待结果，避免丢单。

### 直接下单

`POST https://mgecom.api.mgtv.com/order/goods/order`

query 带 `client_order_type`、`dysign`、`masign`、`app_key`，JSON body 同样为公共参数合并后的
订单载荷。队列返回 10000 或明确不可用时才回退到这里，不在网络结果不确定时重试，防止重复下单。

### 订单载荷要点

- `goods_id`、`sku_id`（数字 SKU ID）、`goods_num`；
- `idcard_ids`：实名观演人 ID 逗号分隔，来自 `/idcard/list`；
- `contact_no`、`contact_iso_code`；`address_id`、`idcard`、`idname`（预检返回时携带）；
- `store_coupon`、`coupon_code_id_str`、`packet_code_id`、`use_credits`；
- `user_note_list`（每个子订单一个普通备注字符串）与 `custom_note`（每个子订单一个 `[{id,note}]`
  数组；H5 的字段名就是 `custom_note`，不是 `custom_note_list`）；
- `sessionid`、`order_source=8`（H5 浏览器）、`rch`、来源字段；
- `take_group=false`、`seat_ids=""` 等 H5 固定/可选字段。

## 6. 支付

- `GET /payment/list?forder_id=<forder_id>&browser_type=1` 获取支付渠道；
- `POST /payment/get_code?dysign=...`（form）：

  ```text
  order_id=<forder_id>
  pay_code=alipay|wechat|huabei
  pay_code_num=EComAlipayWapPay|ECOMWEIXINH5PAY
  return_url=<订单详情 URL>
  browser_type=1
  wechat_pay_type=0
  ```

响应可能是 `{is_quick_pay, data:{url}}`；本工具提取 URL 后生成二维码/链接供用户自行支付。
支付接口不会自动确认/取消订单。

## 7. 调试建议

- 先在不登录状态下验证商品与搜索接口；本工具用真实公开商品测试过签名与解析。
- 登录/下单需要真实账号，测试时请先在低风险场次验证，不要高频请求。
- 若接口返回 `"请重新登录"`，优先检查登录态/登录态过期；若返回 2199/2299，说明需要滑块验证，
  应改为浏览器登录后导入。
- 本工具只实现演出票务的标准下单链路，不保证所有特殊活动（选座、拼团、定金、复杂自定义备注等）
  均可下单。
