"""Data models shared by the client, runner and UI."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from .constants import (
    DEFAULT_VERSION,
    DEFAULT_VERSION_MA_BIG,
    DEFAULT_VERSION_MA_SI,
    ORDER_DETAIL_URL,
    SUPPORTED_GOODS_TYPES,
)

CN_DISPLAY_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def mask_secret(value: str, *, visible: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= visible:
        return "*" * len(value)
    return value[:visible] + "…" + ("*" * min(8, max(4, len(value) - visible)))


@dataclass(slots=True)
class Credentials:
    """Persisted Xiaomang login state and device identity."""

    ticket: str = ""
    uuid: str = ""
    phone: str = ""
    area_code: str = "86"
    nickname: str = ""
    device_id: str = ""
    session_id: str = ""
    version: str = DEFAULT_VERSION
    version_ma_big: str = DEFAULT_VERSION_MA_BIG
    version_ma_si: str = DEFAULT_VERSION_MA_SI
    xmtail: str = ""
    cookies: dict[str, str] = field(default_factory=dict)
    updated_at: float = 0.0

    @property
    def is_logged_in(self) -> bool:
        return bool(self.ticket and self.uuid)

    @property
    def country_code(self) -> str:
        code = self.area_code.strip().lstrip("+").strip()
        return code or "86"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data

    @classmethod
    def from_dict(cls, data: Any) -> Credentials:
        if not isinstance(data, dict):
            return cls()
        cookies = data.get("cookies")
        if not isinstance(cookies, dict):
            cookies = {}
        return cls(
            ticket=_text(data.get("ticket")),
            uuid=_text(data.get("uuid")),
            phone=_text(data.get("phone")),
            area_code=_text(data.get("area_code"), "86") or "86",
            nickname=_text(data.get("nickname")),
            device_id=_text(data.get("device_id")),
            session_id=_text(data.get("session_id")),
            version=_text(data.get("version")),
            version_ma_big=_text(
                data.get("version_ma_big"), DEFAULT_VERSION_MA_BIG
            )
            or DEFAULT_VERSION_MA_BIG,
            version_ma_si=_text(data.get("version_ma_si"), DEFAULT_VERSION_MA_SI)
            or DEFAULT_VERSION_MA_SI,
            xmtail=_text(data.get("xmtail")),
            cookies={_text(k): _text(v) for k, v in cookies.items()},
            updated_at=float(data.get("updated_at") or 0),
        )

    def safe_summary(self) -> str:
        if not self.is_logged_in:
            return "未登录"
        account = self.nickname or self.phone or "小芒账号"
        phone = f"（{self.phone}）" if self.phone and self.nickname else ""
        return f"已登录：{account}{phone} · uuid {mask_secret(self.uuid, visible=6)}"


@dataclass(slots=True)
class TicketSku:
    sku_id: int
    price: int
    spec1: str = ""
    spec2: str = ""
    spec3: str = ""
    spec4: str = ""
    store_count: int = 0
    store_count_text: str = ""
    buy_limit_count: int = 0
    buy_limit_tips: str = ""
    ticket_act_id: int | None = None
    ticket_sku_id: str = ""
    ticket_type: int | None = None
    realname_scope: int = 0
    idcard_buy_num: int = 0
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def title(self) -> str:
        parts = [part.strip() for part in (self.spec1, self.spec2, self.spec3, self.spec4)]
        return " / ".join(part for part in parts if part) or f"票档 {self.sku_id}"

    @property
    def price_yuan(self) -> str:
        value = self.price / 100
        return f"{value:.2f}".rstrip("0").rstrip(".")

    @property
    def label(self) -> str:
        stock = self.store_count_text or ("有货" if self.buy_limit_count > 0 else "无货")
        return f"{self.title}｜¥{self.price_yuan}｜{stock}"

    def is_available(self, product_status: int | None = None) -> bool:
        if product_status in {-1, -2, -4}:
            return False
        if self.buy_limit_count <= 0:
            return False
        text = self.store_count_text or ""
        return not any(word in text for word in ("无货", "售罄", "缺货", "已抢光"))

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> TicketSku:
        ticket = data.get("xiaomang_ticket_info") or {}
        if not isinstance(ticket, dict):
            ticket = {}
        return cls(
            sku_id=_int(data.get("sku_id")),
            price=_int(data.get("price")),
            spec1=_text(data.get("spec1")),
            spec2=_text(data.get("spec2")),
            spec3=_text(data.get("spec3")),
            spec4=_text(data.get("spec4")),
            store_count=_int(data.get("store_count")),
            store_count_text=_text(data.get("store_count_text")),
            buy_limit_count=_int(data.get("buy_limit_count")),
            buy_limit_tips=_text(data.get("buy_limit_tips")),
            ticket_act_id=_int_or_none(ticket.get("act_id")),
            ticket_sku_id=_text(ticket.get("sku_id")),
            ticket_type=_int_or_none(ticket.get("ticket_type")),
            realname_scope=_int(ticket.get("realname_scope")),
            idcard_buy_num=_int(ticket.get("idcard_buy_num")),
            raw=dict(data),
        )


@dataclass(slots=True)
class TicketProduct:
    goods_id: int
    goods_name: str
    goods_type: int
    status: int
    sale_text: str
    online_time_sec: int
    server_time_ms: int
    online_time_ms: int = 0
    ticket_info: dict[str, Any] = field(default_factory=dict)
    skus: list[TicketSku] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def is_ticket(self) -> bool:
        return self.goods_type in SUPPORTED_GOODS_TYPES and bool(self.ticket_info)

    @property
    def event_date(self) -> str:
        return _text(self.ticket_info.get("date"))

    @property
    def place(self) -> str:
        return _text(self.ticket_info.get("place"))

    @property
    def min_price(self) -> int:
        prices = [sku.price for sku in self.skus if sku.price > 0]
        return min(prices) if prices else 0

    @property
    def max_price(self) -> int:
        prices = [sku.price for sku in self.skus if sku.price > 0]
        return max(prices) if prices else 0

    @property
    def realname_required(self) -> bool:
        scope = _int(self.ticket_info.get("realname_scope"))
        per_ticket = _int(self.ticket_info.get("idcard_buy_num"))
        return scope > 0 or per_ticket > 0

    def sale_start_ms(self) -> int | None:
        """Absolute sale-start timestamp (epoch ms) when the platform publishes it.

        The H5 client renders “MM月DD日 HH:mm 开抢” from ``online_time_ms`` and
        shows a live countdown from ``online_time_sec`` while ``status == -4``.
        Returns ``None`` when the product gives no sale-time information (for
        example it is already on sale).
        """

        if self.online_time_ms > 0:
            ms = self.online_time_ms
            # Defensive: accept payloads that report seconds instead of ms.
            if ms < 10**12:
                ms *= 1000
            return int(ms)
        if self.status == -4 and self.online_time_sec > 0:
            base = (
                self.server_time_ms
                if self.server_time_ms > 0
                else int(time.time() * 1000)
            )
            return int(base + self.online_time_sec * 1000)
        return None

    @staticmethod
    def format_sale_start(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000, CN_DISPLAY_TZ).strftime(
            "%Y-%m-%d %H:%M:%S"
        )

    def find_sku(self, sku_id: int | str) -> TicketSku | None:
        try:
            target = int(str(sku_id).strip())
        except (TypeError, ValueError):
            return None
        return next((sku for sku in self.skus if sku.sku_id == target), None)

    def available_skus(self) -> list[TicketSku]:
        return [sku for sku in self.skus if sku.is_available(self.status)]

    def describe(self) -> str:
        lines = [
            f"### {self.goods_name}",
            f"- 商品 ID：`{self.goods_id}`",
            f"- 类型：{'演出票务' if self.is_ticket else '普通商品'}",
        ]
        if self.event_date:
            lines.append(f"- 演出时间：{self.event_date}")
        if self.place:
            lines.append(f"- 场馆：{self.place}")
        if self.skus:
            low, high = self.min_price / 100, self.max_price / 100
            price = f"¥{low:.0f}" if low == high else f"¥{low:.0f} ~ ¥{high:.0f}"
            lines.append(f"- 票档价格：{price}")
        status_text = self.sale_text or ("在售" if self.status == 0 else "状态未知")
        lines.append(f"- 商品状态：`{self.status}` {status_text}")
        sale_ms = self.sale_start_ms()
        if sale_ms:
            lines.append(f"- 开售时间（北京时间）：{self.format_sale_start(sale_ms)}")
        elif self.online_time_sec > 0:
            lines.append(f"- 页面倒计时：约 {self.online_time_sec} 秒后开售")
        if self.skus:
            lines.append("")
            lines.append("| 票档 | 价格 | 库存提示 | buy_limit_count |")
            lines.append("| --- | ---: | --- | ---: |")
            for sku in self.skus:
                lines.append(
                    f"| {sku.title} | ¥{sku.price_yuan} | "
                    f"{sku.store_count_text or '-'} | {sku.buy_limit_count} |"
                )
        return "\n".join(lines)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> TicketProduct:
        skus = [
            TicketSku.from_api(item)
            for item in (data.get("sku_list") or [])
            if isinstance(item, dict)
        ]
        return cls(
            goods_id=_int(data.get("goods_id")),
            goods_name=_text(data.get("goods_name")),
            goods_type=_int(data.get("goods_type")),
            status=_int(data.get("status")),
            sale_text=_text(data.get("sale_text")),
            online_time_sec=_int(data.get("online_time_sec")),
            server_time_ms=_int(data.get("server_time_int")),
            online_time_ms=_int(data.get("online_time_ms")),
            ticket_info=dict(data.get("ticket_info") or {}),
            skus=skus,
            raw=dict(data),
        )


@dataclass(slots=True)
class OrderDetails:
    order_id: str = ""
    forder_id: str = ""
    pay_price: int = 0
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def order_detail_url(self) -> str:
        if not self.order_id:
            return ""
        url = ORDER_DETAIL_URL.format(order_id=self.order_id)
        if self.forder_id:
            url += f"?forder_id={self.forder_id}"
        return url


@dataclass(slots=True)
class PaymentChannel:
    pay_code: str
    pay_name: str
    raw: dict[str, Any] = field(default_factory=dict)


def _candidate_order_dict(data: Any) -> dict[str, Any]:
    if isinstance(data, dict):
        if isinstance(data.get("data"), dict) and "order_list" in data["data"]:
            return data["data"]
        return data
    return {}


def parse_order_details(data: Any) -> OrderDetails:
    """Extract order ids/price from the different response wrappers."""

    order = _candidate_order_dict(data)
    if not order:
        return OrderDetails()

    order_list = order.get("order_list")
    first_order = order_list[0] if isinstance(order_list, list) and order_list else {}
    if not isinstance(first_order, dict):
        first_order = {}

    order_id = _text(
        first_order.get("order_id_str")
        or first_order.get("order_id")
        or order.get("order_id_str")
        or order.get("order_id")
    )
    forder_id = _text(
        order.get("forder_id_str")
        or order.get("forder_id")
        or first_order.get("forder_id_str")
        or first_order.get("forder_id")
    )
    return OrderDetails(
        order_id=order_id,
        forder_id=forder_id,
        pay_price=_int(order.get("pay_price") or order.get("real_pay_price")),
        raw=dict(order),
    )


__all__ = [
    "Credentials",
    "OrderDetails",
    "PaymentChannel",
    "TicketProduct",
    "TicketSku",
    "mask_secret",
    "parse_order_details",
]
