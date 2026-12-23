"""Constants for the reverse-engineered Xiaomang web API."""

from __future__ import annotations

API_BASE = "https://mgecom.api.mgtv.com"
SEARCH_BASE = "https://mgesq.api.mgtv.com"
ACCOUNT_BASE = "https://mgenuc.api.mgtv.com"
QUEUE_BASE = "https://mgexh.api.mgtv.com"
CDN_BASE = "https://mgecom.bz.mgtv.com"
TICKET_BASE = "https://mgeticket.api.mgtv.com"

APP_KEY = "xmweb"
APP_SECRET = "004936783f4854b1825a027e3d6f2cd6"
SMS_SIGN_SECRET = "2121mab10235cb"
INVOKER = "mecom"

# The H5 client encrypts the phone number and SMS code with this AES-ECB key.
AES_KEY = "mgeXmAesKey16bit"

MOBILE_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)

DEFAULT_VERSION = ""
DEFAULT_VERSION_MA_BIG = "2xiaomang"
DEFAULT_VERSION_MA_SI = "xm"

DEFAULT_INTERVAL_MS = 3000
DEFAULT_DURATION_MINUTES = 20
MAX_DURATION_MINUTES = 120

HOME_URL = "https://m.ecom.mgtv.com"
LOGIN_URL = "https://m.ecom.mgtv.com/login"
ORDER_DETAIL_URL = "https://m.ecom.mgtv.com/order-detail/{order_id}"
PRODUCT_URL = "https://m.ecom.mgtv.com/good-detail/{goods_id}"

SUPPORTED_GOODS_TYPES = {12, 29}

HEADER_REFERER = "https://m.ecom.mgtv.com/"
HEADER_ORIGIN = "https://m.ecom.mgtv.com"

# H5 payment-code identifiers.  The web client uses these values when
# ``pay_code_num`` is not supplied by the order/payment list endpoint.
H5_PAY_CODE_NUMS = {
    "alipay": "EComAlipayWapPay",
    "huabei": "EComAlipayWapPay",
    "wechat": "ECOMWEIXINH5PAY",
}
