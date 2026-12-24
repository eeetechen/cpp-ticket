"""Constants for the AllCPP (无差别同人站) ticket API."""

from __future__ import annotations

APP_NAME = "CPP抢票助手"

# Native iOS App protocol observed in the 2026-12-24 Stream capture (App 3.27.8).
# The web endpoints and H5 signing above remain available for reference and
# older tests, but the native mobile protocol is the default ordering path.
APP_VERSION = "3.27.8"
APP_DEVICE_VERSION = "27.0.1"
APP_DEVICE_SPEC = "iOS"
APP_MOBILE_SOURCE = "iOS"
APP_EQUIPMENT_TYPE = "0"
APP_HEADER_VALUE = "mobile"
APP_USER_AGENT = "CPP/3.27.8 (iPhone; iOS 27.0.1; Scale/3.00)"
APP_DEVICE_PROFILE_FILE = "app_profile.json"
APP_CONFIG_FILE = "app_config.json"
APP_NOTIFICATION_FILE = "notifications.json"

# Native App order endpoint and signing ingredients.  These were obtained from
# the public RanaRun iOS protocol research (miaowuawa/RanaRun); an order request
# was not replayed against a live account while adding this client.
APP_ORDER_PATH = "/api/ticket/pay/ali.do"
APP_SIGN_PREFIX = "cpp2C0T2y5u0m7a2d9l"
APP_SIGN_SUFFIX = "mKSEDLushKSIJSISHMNFEDNSUYQEAVJSfwp"
APP_NONCE_ALPHABET = "ABCDEFGHJKMNPQRSTWXYZ"
APP_NONCE_LENGTH = 5
APP_EVENT_DETAIL_PATH = "/api/event/getEventMainDetail.do"
APP_EVENT_PARAM = "eventmainid"
APP_JSON_CONTENT_TYPE = "application/json"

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
DEFAULT_WARMUP_SECONDS = 10
MAX_WARMUP_SECONDS = 300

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
    "开票时间未到",
    "尚未开票",
    "不在售卖时间",
    "不在售票时间",
)

LIMIT_HINTS = (
    "限购",
    "购买上限",
    "超过购买",
    "已购买",
    "已经购买",
    "达到上限",
    "重复",
    "订单已存在",
)

TERMINAL_MESSAGE_HINTS = (
    "活动已结束",
    "不支持购买",
    "不支持该票",
    "不支持此票",
    "不支持退",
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
    "APP_CONFIG_FILE",
    "APP_DEVICE_PROFILE_FILE",
    "APP_DEVICE_SPEC",
    "APP_DEVICE_VERSION",
    "APP_EQUIPMENT_TYPE",
    "APP_EVENT_DETAIL_PATH",
    "APP_EVENT_PARAM",
    "APP_HEADER_VALUE",
    "APP_JSON_CONTENT_TYPE",
    "APP_MOBILE_SOURCE",
    "APP_NOTIFICATION_FILE",
    "APP_NONCE_ALPHABET",
    "APP_NONCE_LENGTH",
    "APP_ORDER_PATH",
    "APP_SIGN_PREFIX",
    "APP_SIGN_SUFFIX",
    "APP_USER_AGENT",
    "APP_VERSION",
    "AUTH_COOKIE_NAMES",
    "AUTH_MESSAGE_HINTS",
    "BLOCKED_MESSAGE_HINTS",
    "CP_BASE",
    "DEFAULT_DURATION_MINUTES",
    "DEFAULT_HEADERS",
    "DEFAULT_HTTP_TIMEOUT",
    "DEFAULT_INTERVAL_MS",
    "DEFAULT_WARMUP_SECONDS",
    "HOME_URL",
    "LIMIT_HINTS",
    "LOGIN_URL",
    "MAX_DURATION_MINUTES",
    "MAX_INTERVAL_MS",
    "MAX_WARMUP_SECONDS",
    "MIN_INTERVAL_MS",
    "NONCE_ALPHABET",
    "NONCE_LENGTH",
    "NOT_STARTED_HINTS",
    "PAY_CHANNELS",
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
