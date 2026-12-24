"""Constants for the AllCPP (无差别同人站) ticket API."""

from __future__ import annotations

APP_NAME = "CPP抢票助手"

# AllCPP serves the SPA and legacy ticket APIs from different hosts but shares
# authentication cookies at the ``.allcpp.cn`` domain level.
WEB_BASE = "https://www.allcpp.cn"
USER_BASE = "https://user.allcpp.cn"
CP_BASE = "https://cp.allcpp.cn"

HOME_URL = f"{CP_BASE}/"
LOGIN_URL = f"{CP_BASE}/#/login/main"
TICKET_DETAIL_URL = f"{CP_BASE}/#/ticket/detail?event={{event_id}}"
TICKET_ORDER_URL = f"{CP_BASE}/#/ticket/orderDetail?orderId={{order_id}}"
TICKET_ORDER_UNPAID_URL = f"{CP_BASE}/#/ticket/orderUnpaid?orderId={{order_id}}"
USER_TICKETS_URL = f"{CP_BASE}/#/user/tickets"
PURCHASE_AGREEMENT_URL = "https://docs.allcpp.cn/CPP购票协议.html"

DEFAULT_INTERVAL_MS = 800
MIN_INTERVAL_MS = 250
MAX_INTERVAL_MS = 5000
DEFAULT_DURATION_MINUTES = 20
MAX_DURATION_MINUTES = 120
DEFAULT_HTTP_TIMEOUT = 12.0

# The browser build signs ticket purchases with a fixed client identifier and
# salt.  Kept in one place so it is easy to update if AllCPP rotates it.
TICKET_SIGN_PREFIX = "2x052A0A1u222"
TICKET_SIGN_SUFFIX = "2sFRs"
NONCE_ALPHABET = "ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz2345678"
NONCE_LENGTH = 32

# ``ApiCodeGetPhoneCode`` in the current web bundle signs phone numbers with
# MD5(phone + "sms") before requesting an SMS code.
SMS_SIGN_SALT = "sms"

# Candidates for the login response cookie names used by the legacy ticket API.
AUTH_COOKIE_NAMES = ("JSESSIONID", "token")

# GET /api/tk/getList.do type values used by the web UI (0 = unpaid / all?).
UNPAID_ORDER_TYPE = 0

BLOCKED_MESSAGE_HINTS = (
    "请完成人机校验",
    "人机校验",
    "安全验证",
    "滑块",
)

AUTH_MESSAGE_HINTS = (
    "请先登录",
    "未登录",
    "登录已过期",
    "重新登录",
    "请登录",
)

SOLD_OUT_HINTS = (
    "库存不足",
    "余票不足",
    "已售罄",
    "售罄",
    "无票",
    "已抢光",
    "已售完",
)

NOT_STARTED_HINTS = (
    "未开始",
    "未开售",
    "尚未开售",
    "还未开售",
    "不在售卖时间",
    "不在售票时间",
    "开票时间未到",
)

LIMIT_HINTS = (
    "限购",
    "购买上限",
    "超过购买",
    "已购买",
    "已经购买",
    "达到上限",
)

EXISTING_ORDER_HINTS = (
    "尚未完成订单",
    "有未完成订单",
    "重复购买",
    "重复订单",
    "已经下单",
    "订单已存在",
)

RATE_LIMIT_HINTS = (
    "频繁",
    "操作过快",
    "稍后再试",
    "请求过多",
    "通道拥挤",
    "当前请求较多",
    "下单请求过多",
    "下单过于频繁",
    "被系统限制",
    "下单过快",
)

TERMINAL_MESSAGE_HINTS = (
    "活动已结束",
    "活动收摊",
    "不支持购买",
    "不支持该票",
    "不支持此票",
    "不支持退",
    "项目不可售",
    "参数错误",
    "实名信息",
    "观演人",
    "黑名单",
    "账号异常",
    "账号被",
)

PAY_CHANNELS = {
    "wechat": "微信支付（H5/扫码）",
    "alipay": "支付宝",
}

DEFAULT_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7",
    "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
    "ErrorWrap": "json",
    "Origin": CP_BASE,
    "Referer": CP_BASE + "/",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
}

__all__ = [
    "APP_NAME",
    "AUTH_COOKIE_NAMES",
    "AUTH_MESSAGE_HINTS",
    "BLOCKED_MESSAGE_HINTS",
    "CP_BASE",
    "DEFAULT_DURATION_MINUTES",
    "DEFAULT_HEADERS",
    "DEFAULT_HTTP_TIMEOUT",
    "DEFAULT_INTERVAL_MS",
    "EXISTING_ORDER_HINTS",
    "HOME_URL",
    "LIMIT_HINTS",
    "LOGIN_URL",
    "MAX_DURATION_MINUTES",
    "MAX_INTERVAL_MS",
    "MIN_INTERVAL_MS",
    "NONCE_ALPHABET",
    "NONCE_LENGTH",
    "NOT_STARTED_HINTS",
    "PAY_CHANNELS",
    "RATE_LIMIT_HINTS",
    "PURCHASE_AGREEMENT_URL",
    "SMS_SIGN_SALT",
    "SOLD_OUT_HINTS",
    "TERMINAL_MESSAGE_HINTS",
    "TICKET_DETAIL_URL",
    "TICKET_ORDER_UNPAID_URL",
    "TICKET_ORDER_URL",
    "TICKET_SIGN_PREFIX",
    "TICKET_SIGN_SUFFIX",
    "UNPAID_ORDER_TYPE",
    "USER_BASE",
    "USER_TICKETS_URL",
    "WEB_BASE",
]
