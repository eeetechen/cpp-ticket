"""Data models shared by the AllCPP client, runner and UI."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from .constants import DEFAULT_DURATION_MINUTES, DEFAULT_INTERVAL_MS

CN_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def _first(mapping: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return default


def mask_secret(value: str, *, visible: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= visible:
        return "*" * len(value)
    return value[:visible] + "…" + ("*" * min(8, max(4, len(value) - visible)))


def mask_phone(value: str) -> str:
    text = _text(value)
    if len(text) >= 7:
        return text[:3] + "****" + text[-4:]
    if len(text) >= 3:
        return text[:1] + "***" + text[-1:]
    return text or "-"


def mask_idcard(value: str) -> str:
    text = _text(value)
    if not text:
        return "未提供证件号"
    if "*" in text:
        return text
    compact = "".join(ch for ch in text if ch.isalnum())
    if len(compact) <= 4:
        return "*" * len(text)
    return compact[:3] + "*" * max(4, len(compact) - 7) + compact[-4:]


_TIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y%m%d %H%M%S",
    "%Y%m%d%H%M%S",
)


def parse_time_ms(value: Any) -> int | None:
    """Convert an AllCPP time value to epoch milliseconds.

    The API uses a mix of epoch milliseconds and local Beijing-time strings.
    ``None`` and the sentinel values used for "not set" are returned as
    ``None`` so the caller can keep a manual start time.
    """

    if value in (None, "", 0, "0", "null", "None"):
        return None
    if isinstance(value, datetime):
        parsed = value if value.tzinfo else value.replace(tzinfo=CN_TZ)
        return int(parsed.timestamp() * 1000)
    if isinstance(value, (int, float)):
        number = int(value)
        if number <= 0:
            return None
        # AllCPP's millisecond timestamps are 13 digits.  Accept seconds too so
        # a platform change or manually entered value still works.
        return number * 1000 if number < 10_000_000_000 else number
    text = _text(value).strip()
    if not text:
        return None
    if re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        try:
            return parse_time_ms(float(text))
        except (TypeError, ValueError):
            return None

    iso = text.replace("Z", "+00:00")
    if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", iso):
        candidate = iso.replace("/", "-")
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=CN_TZ)
            return int(parsed.timestamp() * 1000)
    for fmt in _TIME_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return int(parsed.replace(tzinfo=CN_TZ).timestamp() * 1000)
    return None


def format_time_ms(value: int | None) -> str:
    if not value:
        return ""
    return datetime.fromtimestamp(value / 1000, CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _image_url(value: Any, *, fallback: str = "") -> str:
    if isinstance(value, dict):
        text = _text(value.get("picUrl"))
    else:
        text = _text(value)
    if not text:
        return fallback
    if text.startswith("http://") or text.startswith("https://"):
        return text
    if text.startswith("//"):
        return "https:" + text
    if text.startswith("upload/"):
        return "https://imagecdn3.allcpp.cn/" + text
    if re.match(r"^\d+\.(?:png|jpe?g|gif)$", text, re.IGNORECASE):
        return "https://imagecdn3.allcpp.cn/upload/" + text
    return "https://imagecdn3.allcpp.cn/upload" + ("" if text.startswith("/") else "/") + text


@dataclass(slots=True)
class Credentials:
    """Persisted AllCPP login state.

    AllCPP's web ticket APIs expect both a ``token`` and a ``JSESSIONID``
    cookie.  The extra cookies are retained because the anti-bot gateway also
    uses them, but only for this local process and never sent anywhere else.
    """

    token: str = ""
    account: str = ""
    user_id: int = 0
    nickname: str = ""
    account_status: int = 0
    cookies: dict[str, str] = field(default_factory=dict)
    updated_at: float = 0.0
    verified: bool = False

    @property
    def is_logged_in(self) -> bool:
        return bool(self.token or self.cookies.get("token")) and bool(self.cookies)

    @property
    def jsessionid(self) -> str:
        return self.cookies.get("JSESSIONID") or ""

    def auth_cookies(self) -> dict[str, str]:
        cookies = {str(k): str(v) for k, v in self.cookies.items() if k and v}
        if self.token:
            cookies["token"] = self.token
        return cookies

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["cookies"] = dict(self.auth_cookies())
        return data

    @classmethod
    def from_dict(cls, data: Any) -> Credentials:
        if not isinstance(data, dict):
            return cls()
        raw_cookies = data.get("cookies")
        cookies: dict[str, str] = {}
        if isinstance(raw_cookies, dict):
            cookies = {_text(k): _text(v) for k, v in raw_cookies.items() if k}
        elif isinstance(raw_cookies, list):
            for item in raw_cookies:
                if not isinstance(item, dict):
                    continue
                name = _text(item.get("name"))
                if name:
                    cookies[name] = _text(item.get("value"))
        token = _text(data.get("token")) or cookies.get("token", "")
        if token:
            cookies["token"] = token
        return cls(
            token=token,
            account=_text(data.get("account")),
            user_id=_int(data.get("user_id")),
            nickname=_text(data.get("nickname")),
            account_status=_int(data.get("account_status")),
            cookies=cookies,
            updated_at=float(data.get("updated_at") or 0),
            verified=_bool(data.get("verified")),
        )

    def safe_summary(self) -> str:
        if not self.is_logged_in:
            return "未登录"
        name = self.nickname or self.account or "CPP 账号"
        account = f"（{self.account}）" if self.account and self.nickname else ""
        return f"已登录：{name}{account}"


@dataclass(slots=True)
class EventInfo:
    id: int
    name: str
    type_id: int = 0
    type_name: str = ""
    short_name: str = ""
    city: str = ""
    area: str = ""
    venue: str = ""
    address: str = ""
    start_ms: int | None = None
    end_ms: int | None = None
    logo_url: str = ""
    description: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def date_range(self) -> str:
        start = format_time_ms(self.start_ms)
        end = format_time_ms(self.end_ms)
        if start and end:
            return f"{start} ~ {end}"
        return start or end or "时间待定"

    @property
    def place(self) -> str:
        parts = [self.city, self.area, self.venue or self.address]
        return " · ".join(part for part in parts if part) or "地点待定"

    @property
    def detail_url(self) -> str:
        from .constants import TICKET_DETAIL_URL

        return TICKET_DETAIL_URL.format(event_id=self.id)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> EventInfo:
        return cls(
            id=_int(_first(data, "id", "eventMainId", "eventId")),
            name=_text(_first(data, "name", "eventName")),
            type_id=_int(data.get("typeId")),
            type_name=_text(data.get("typeName")),
            short_name=_text(data.get("shortName")),
            city=_text(data.get("cityName")),
            area=_text(data.get("areaName")),
            venue=_text(_first(data, "enterAddress", "address")),
            address=_text(data.get("address")),
            start_ms=parse_time_ms(_first(data, "enterTime", "startTime")),
            end_ms=parse_time_ms(_first(data, "endTime", "endTimeMs")),
            logo_url=_image_url(_first(data, "logoPic", "appLogoPic")),
            description=_text(_first(data, "description", "intro")),
            raw=dict(data),
        )


@dataclass(slots=True)
class TicketType:
    id: int
    name: str
    price: int = 0
    description: str = ""
    remainder: int = 0
    purchase_num: int = 0
    lock_num: int = 0
    sell_start_ms: int | None = None
    sell_end_ms: int | None = None
    realname_auth: bool = False
    square: str = ""
    ticket_main_id: int = 0
    enabled: int = 0
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def price_yuan(self) -> str:
        value = self.price / 100
        return f"{value:.2f}".rstrip("0").rstrip(".")

    @property
    def available_remainder(self) -> int:
        # ``lockNum`` is included in ``remainderNum`` in the web UI's display;
        # the stock check in the original page only compares remainderNum with
        # the requested count, while limit checks use purchaseNum - lockNum.
        return max(0, self.remainder)

    @property
    def stock_text(self) -> str:
        if self.remainder <= 0:
            return "售罄"
        return f"余票 {self.remainder}"

    @property
    def sale_start_text(self) -> str:
        return format_time_ms(self.sell_start_ms) if self.sell_start_ms else ""

    @property
    def label(self) -> str:
        parts = [self.name or f"票档 {self.id}", f"¥{self.price_yuan}", self.stock_text]
        if self.square:
            parts.append(self.square)
        if self.realname_auth:
            parts.append("需实名")
        return "｜".join(parts)

    def is_on_sale(self, now_ms: int | None = None) -> bool:
        if not self.sell_start_ms:
            return True
        current = now_ms or int(datetime.now(CN_TZ).timestamp() * 1000)
        return self.sell_start_ms <= current

    def available_for(self, count: int, now_ms: int | None = None) -> bool:
        if count <= 0:
            return False
        if self.enabled not in (0, 1, 2, 3, None):
            return False
        if self.sell_start_ms and not self.is_on_sale(now_ms):
            return True
        if self.remainder < count:
            return False
        remaining_limit = (self.purchase_num or 0) - (self.lock_num or 0)
        if self.purchase_num and remaining_limit < count:
            return False
        return True

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> TicketType:
        price = _int(_first(data, "ticketPrice", "price"))
        realname = _first(data, "realnameAuth", "realname", default=False)
        return cls(
            id=_int(_first(data, "id", "ticketTypeId")),
            name=_text(_first(data, "ticketName", "name")),
            price=price,
            description=_text(_first(data, "ticketDescription", "description")),
            remainder=_int(_first(data, "remainderNum", "remainder")),
            purchase_num=_int(_first(data, "purchaseNum", "purchaseLimit")),
            lock_num=_int(_first(data, "lockNum", "lock")),
            sell_start_ms=parse_time_ms(data.get("sellStartTime")),
            sell_end_ms=parse_time_ms(data.get("sellEndTime")),
            realname_auth=_bool(realname),
            square=_text(_first(data, "square", "day")),
            ticket_main_id=_int(_first(data, "ticketMainId", "mainId")),
            enabled=_int(data.get("enabled")),
            raw=dict(data),
        )


@dataclass(slots=True)
class Purchaser:
    id: int
    realname: str = ""
    idcard: str = ""
    mobile: str = ""
    valid_type: int = 0
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def label(self) -> str:
        parts = [self.realname or "未命名购票人"]
        if self.idcard:
            parts.append(mask_idcard(self.idcard))
        if self.mobile:
            parts.append(mask_phone(self.mobile))
        return " · ".join(parts)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Purchaser:
        return cls(
            id=_int(_first(data, "id", "purchaserId")),
            realname=_text(_first(data, "realname", "trueName", "name")),
            idcard=_text(_first(data, "idcard", "idCard", "idcardNo")),
            mobile=_text(_first(data, "mobile", "phone")),
            valid_type=_int(_first(data, "validType", "cardType")),
            raw=dict(data),
        )


@dataclass(slots=True)
class OrderReceipt:
    channel: str
    order_id: int = 0
    order_code: str = ""
    pay_url: str = ""
    pay_html: str = ""
    message: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def qr_payload(self) -> str:
        """The web UI turns ``result.code`` directly into a QR code."""

        return self.order_code


@dataclass(slots=True)
class TicketData:
    event: EventInfo
    tickets: list[TicketType] = field(default_factory=list)
    ticket_main: dict[str, Any] = field(default_factory=dict, repr=False)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def name(self) -> str:
        return self.event.name or _text(self.ticket_main.get("eventName"))

    def find(self, ticket_id: int) -> TicketType | None:
        for ticket in self.tickets:
            if ticket.id == ticket_id:
                return ticket
        return None

    @property
    def earliest_start_ms(self) -> int | None:
        starts = [ticket.sell_start_ms for ticket in self.tickets if ticket.sell_start_ms]
        return min(starts) if starts else None


@dataclass(slots=True)
class RunConfig:
    event_id: int
    ticket_type_id: int
    ticket_name: str = ""
    event_name: str = ""
    count: int = 1
    purchaser_ids: list[int] = field(default_factory=list)
    start_time: str = ""
    interval_ms: int = DEFAULT_INTERVAL_MS
    duration_minutes: int = DEFAULT_DURATION_MINUTES
    payment_channel: str = "wechat"
    submit_at_start: bool = True
    square: str = ""
    fast_phase_minutes: float = 3.0
    camping_interval_ms: int = 1000
    auto_switch_to_camping: bool = True
    skip_fast_phase: bool = False
    jitter_ratio: float = 0.25
    max_tickets: int = 0
    auto_open_payment: bool = False

    def normalized(self) -> RunConfig:
        ids = list(dict.fromkeys(int(v) for v in (self.purchaser_ids or []) if int(v) > 0))
        channel = self.payment_channel if self.payment_channel in {"wechat", "alipay"} else "wechat"
        return RunConfig(
            event_id=int(self.event_id),
            ticket_type_id=int(self.ticket_type_id),
            ticket_name=str(self.ticket_name or "").strip(),
            event_name=str(self.event_name or "").strip(),
            count=max(1, min(4, int(self.count or 1))),
            purchaser_ids=ids,
            start_time=str(self.start_time or "").strip(),
            interval_ms=max(250, min(5000, int(self.interval_ms or DEFAULT_INTERVAL_MS))),
            duration_minutes=max(
                1, min(120, int(self.duration_minutes or DEFAULT_DURATION_MINUTES))
            ),
            payment_channel=channel,
            submit_at_start=bool(self.submit_at_start),
            square=str(self.square or "").strip(),
            fast_phase_minutes=max(0.0, min(60.0, float(self.fast_phase_minutes or 0))),
            camping_interval_ms=max(500, min(10000, int(self.camping_interval_ms or 1000))),
            auto_switch_to_camping=bool(self.auto_switch_to_camping),
            skip_fast_phase=bool(self.skip_fast_phase or not self.submit_at_start),
            jitter_ratio=max(
                0.0,
                min(
                    1.0,
                    float(self.jitter_ratio if self.jitter_ratio is not None else 0.25),
                ),
            ),
            max_tickets=max(0, min(100, int(self.max_tickets or 0))),
            auto_open_payment=bool(self.auto_open_payment),
        )

    @property
    def group_key(self) -> str:
        return f"{self.event_id}:{self.square or 'all'}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunConfig:
        ids = data.get("purchaser_ids") or []
        if not isinstance(ids, list):
            ids = []
        return cls(
            event_id=_int(data.get("event_id")),
            ticket_type_id=_int(data.get("ticket_type_id")),
            ticket_name=_text(data.get("ticket_name")),
            event_name=_text(data.get("event_name")),
            count=_int(data.get("count"), 1),
            purchaser_ids=[_int(value) for value in ids],
            start_time=_text(data.get("start_time")),
            interval_ms=_int(data.get("interval_ms"), DEFAULT_INTERVAL_MS),
            duration_minutes=_int(data.get("duration_minutes"), DEFAULT_DURATION_MINUTES),
            payment_channel=_text(data.get("payment_channel"), "wechat") or "wechat",
            submit_at_start=_bool(data.get("submit_at_start", True)),
            square=_text(data.get("square")),
            fast_phase_minutes=float(
                data.get("fast_phase_minutes")
                if data.get("fast_phase_minutes") is not None
                else 3.0
            ),
            camping_interval_ms=_int(data.get("camping_interval_ms"), 1000),
            auto_switch_to_camping=_bool(data.get("auto_switch_to_camping", True)),
            skip_fast_phase=_bool(data.get("skip_fast_phase", False)),
            jitter_ratio=float(
                data.get("jitter_ratio") if data.get("jitter_ratio") is not None else 0.25
            ),
            max_tickets=_int(data.get("max_tickets")),
            auto_open_payment=_bool(data.get("auto_open_payment", False)),
        )


@dataclass(slots=True)
class RunResult:
    success: bool = False
    state: str = "idle"
    message: str = ""
    order: OrderReceipt | None = None
    qr_path: str = ""
    pay_url: str = ""
    pay_html_path: str = ""
    elapsed_seconds: float = 0.0
    attempts: int = 0
    uncertain: bool = False

    @property
    def order_id(self) -> int:
        return self.order.order_id if self.order else 0

    @property
    def order_detail_url(self) -> str:
        from .constants import TICKET_ORDER_UNPAID_URL, TICKET_ORDER_URL

        if not self.order_id:
            return ""
        if self.order and self.order.channel == "alipay":
            return TICKET_ORDER_URL.format(order_id=self.order_id)
        # WeChat orders remain unpaid until the QR code is scanned.
        return TICKET_ORDER_UNPAID_URL.format(order_id=self.order_id)


__all__ = [
    "CN_TZ",
    "Credentials",
    "EventInfo",
    "OrderReceipt",
    "Purchaser",
    "RunConfig",
    "RunResult",
    "TicketData",
    "TicketType",
    "format_time_ms",
    "mask_idcard",
    "mask_phone",
    "mask_secret",
    "parse_time_ms",
]
