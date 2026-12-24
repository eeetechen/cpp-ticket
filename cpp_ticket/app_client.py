"""AllCPP native mobile App client.

This extends the existing client with the iOS protocol observed in the
2026-12-24 Stream capture and the public RanaRun implementation:

* native device headers instead of browser/Origin/Fetch headers;
* the native event-detail route;
* ``POST /api/ticket/pay/ali.do`` with a signed JSON body;
* an Alipay ``orderInfo`` payment payload, without attempting automatic
  payment or reusing third-party payment-conversion code.

The session, profile, ticket catalogue and buyer list were confirmed from the
capture/reference code.  The order request itself is implemented from
RanaRun and is covered by mock tests; it is not sent by tests.  Verifying it
against a live sale would require creating a real order, so the live purchase
must remain an explicit user action.
"""

from __future__ import annotations

from typing import Any

from requests import Response, Session

from .app_protocol import DEFAULT_APP_DEVICE, AppDeviceProfile
from .app_signing import sign_app_ticket_now
from .client import CppClient, _message_from_text, _parse_json_response
from .constants import (
    APP_EVENT_DETAIL_PATH,
    APP_EVENT_PARAM,
    APP_JSON_CONTENT_TYPE,
    APP_ORDER_PATH,
    DEFAULT_HTTP_TIMEOUT,
    WEB_BASE,
)
from .exceptions import (
    CppApiError,
    CppNetworkError,
    CppProtocolError,
)
from .models import (
    Credentials,
    EventInfo,
    OrderReceipt,
    TicketType,
)


def _positive_int(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


class AppCppClient(CppClient):
    """AllCPP client that uses the native iOS App order protocol."""

    protocol = "app"

    def __init__(
        self,
        credentials: Credentials | None = None,
        *,
        profile: AppDeviceProfile | None = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
        session: Session | None = None,
    ) -> None:
        super().__init__(credentials, timeout=timeout, session=session)
        self.profile = profile or DEFAULT_APP_DEVICE

    def _headers(self, *, content_type: str | None = None) -> dict[str, str]:
        headers = self.profile.headers()
        if content_type:
            # RanaRun posts JSON without a charset parameter; keep that exact
            # while still allowing the base client's form requests if needed.
            headers["Content-Type"] = (
                APP_JSON_CONTENT_TYPE
                if content_type.lower().startswith("application/json")
                else content_type
            )
        return headers

    def get_event(self, event_id: int) -> EventInfo:
        """Read event details using the native App route and parameter name."""

        response = self._send(
            "GET",
            f"{WEB_BASE}{APP_EVENT_DETAIL_PATH}",
            params={APP_EVENT_PARAM: int(event_id)},
            include_auth=True,
        )
        data = self._decode_json(response, purpose="event")
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            data = data["result"]
        if not isinstance(data, dict) or not (data.get("eventMainId") or data.get("id")):
            raise CppApiError("未找到该 CPP 活动，请检查活动 ID")
        event = EventInfo.from_api(data)
        if not event.id:
            raise CppApiError("活动数据缺少 ID")
        return event

    def purchase(
        self,
        ticket: TicketType,
        *,
        event_id: int,
        count: int,
        purchaser_ids: list[int] | None = None,
        channel: str = "alipay",
    ) -> OrderReceipt:
        """Submit a native App Alipay order using a signed JSON body.

        RanaRun's working iOS flow uses ``/api/ticket/pay/ali.do`` and reads
        ``result.orderInfo``.  The returned ``orderInfo`` is payment material:
        it is placed in ``OrderReceipt.pay_payload`` and never logged by this
        client.  A 5xx response, malformed success response, read timeout or
        dropped connection is marked *uncertain* so the runner stops instead of
        creating duplicate orders.
        """

        del event_id  # Kept for compatibility with CppClient.purchase.
        if channel not in {"alipay", "auto"}:
            raise CppApiError(
                "原生 App 下单当前仅支持支付宝（ali.do）通道；请将支付方式设为支付宝或 auto"
            )
        quantity = int(count)
        if quantity <= 0:
            raise CppApiError("购票数量必须大于 0")
        ids = [str(int(value)) for value in (purchaser_ids or []) if int(value) > 0]
        # Use the calibrated clock maintained by CppClient, so a system clock
        # skew corrected by NTP/HTTP does not invalidate the signature.
        signed = sign_app_ticket_now(ticket.id, timestamp_ms=int(self.now() * 1000))
        payload: dict[str, Any] = {
            "timeStamp": str(signed.timestamp),
            "nonce": signed.nonce,
            "sign": signed.signature,
            "ticketTypeId": str(ticket.id),
            "count": quantity,
            "purchaserIds": ",".join(ids),
        }

        response: Response = self._send(
            "POST",
            f"{WEB_BASE}{APP_ORDER_PATH}",
            json_body=payload,
            uncertain_on_error=True,
        )
        if response.status_code >= 500:
            error_payload = _parse_json_response(response)
            if isinstance(error_payload, dict):
                message, _ = self._error_message(error_payload)
            else:
                message = _message_from_text(response.text)
            raise CppNetworkError(
                message or f"AllCPP 下单服务异常（HTTP {response.status_code}）",
                uncertain=True,
            )

        if response.status_code >= 400:
            # Let the shared client classify explicit HTTP errors (401/403,
            # 429, other 4xx) before we inspect a normal 200 JSON body.
            data = self._decode_json(response, purpose="order", uncertain=True)
        else:
            data = _parse_json_response(response)
            if data is None:
                if self._is_html(response):
                    # Raises the same precise auth/HTML protocol error as the
                    # web client; an HTML login page cannot be a valid order.
                    self._decode_json(response, purpose="order", uncertain=True)
                raise CppProtocolError("无法解析 App 下单响应", uncertain=True)
        if not isinstance(data, dict):
            raise CppProtocolError("无法解析 App 下单响应", uncertain=True)
        failure = self._failure_flag(data)
        message, code = self._error_message(data)
        if failure is False or response.status_code >= 400:
            if message:
                self._raise_for_message(message, code)
            raise CppApiError("App 下单失败", code=code)

        result = data.get("result")
        if isinstance(result, dict):
            order_info = str(
                result.get("orderInfo") or result.get("orderinfo") or result.get("payInfo") or ""
            )
            order_id = _positive_int(
                result.get("orderId") or result.get("orderid") or result.get("orderID")
            )
            inner_message = str(result.get("message") or result.get("description") or "")
        else:
            order_info = ""
            order_id = 0
            inner_message = ""

        if failure is True:
            # An explicit App success is authoritative even if a future build
            # changes the shape of ``result``.  Never resubmit it.
            if not isinstance(result, dict):
                result = {}
            return OrderReceipt(
                channel="alipay",
                order_id=order_id,
                pay_payload=order_info,
                message=message or inner_message,
                raw=dict(result),
            )

        if isinstance(result, dict) and (order_info or order_id):
            return OrderReceipt(
                channel="alipay",
                order_id=order_id,
                pay_payload=order_info,
                message=message or inner_message,
                raw=dict(result),
            )
        if inner_message:
            self._raise_for_message(inner_message, code)
        # A 200 response with no explicit success/failure flag and no order
        # evidence is ambiguous (the server might have created an order).
        # Never turn an unrecognised message such as "success" into a retry.
        raise CppProtocolError("App 下单响应缺少明确的成功标识", uncertain=True)


__all__ = ["AppCppClient"]
