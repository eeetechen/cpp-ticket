"""HTTP client for the AllCPP (无差别同人站) web ticket APIs.

AllCPP is a browser SPA.  Ticket APIs live on ``www.allcpp.cn`` while account
APIs live on ``user.allcpp.cn``.  The legacy ticket endpoints authenticate with
two cookies set by the login API: ``token`` and ``JSESSIONID``.

This module intentionally performs only the same request signing as the public
web client.  It does not solve or bypass CAPTCHA / human verification.
"""

from __future__ import annotations

import hashlib
import json
import re
import socket
import struct
import time
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote

import requests
from requests import Response, Session

from .constants import (
    BLOCKED_MESSAGE_HINTS,
    DEFAULT_HEADERS,
    DEFAULT_HTTP_TIMEOUT,
    TICKET_DETAIL_URL,
    TICKET_ORDER_UNPAID_URL,
    TICKET_ORDER_URL,
    UNPAID_ORDER_TYPE,
    USER_BASE,
    WEB_BASE,
)
from .exceptions import (
    CppApiError,
    CppAuthError,
    CppChallengeError,
    CppError,
    CppExistingOrderError,
    CppLimitError,
    CppNetworkError,
    CppNotStartedError,
    CppProtocolError,
    CppRateLimitError,
    CppSoldOutError,
)
from .failure import (
    AUTH,
    CHALLENGE,
    EXISTING_ORDER,
    LIMIT,
    NOT_STARTED,
    RATE_LIMIT,
    SOLD_OUT,
    classify_message,
)
from .models import (
    Credentials,
    EventInfo,
    OrderReceipt,
    Purchaser,
    TicketData,
    TicketType,
)
from .signing import SignedTicketRequest, sign_ticket_now, sms_sign

_HTML_PREFIXES = ("<!doctype", "<html", "<head", "<body", "<?xml")


def _message_from_text(text: str) -> str:
    stripped = text.lstrip("\ufeff \r\n\t")
    if stripped.startswith("<"):
        # The legacy backend renders its error pages as a small HTML template.
        plain = re.sub(r"(?is)<(script|style).*?</\1>", " ", stripped)
        plain = re.sub(r"(?s)<[^>]+>", " ", plain)
        plain = re.sub(r"\s+", " ", plain).strip()
        for marker in ("系统异常", "请先登录", "请登录", "登录失败"):
            if marker in plain:
                return "登录态已失效，请重新登录" if "登录" in marker else marker
        for marker in ("success", "您已", "页面将在"):
            if marker in plain:
                return plain
        return ""
    return stripped.strip()


def _parse_json_response(response: Response) -> dict[str, Any] | list[Any] | None:
    text = response.text.lstrip("\ufeff")
    if not text.strip():
        return None
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return None
    if isinstance(parsed, (dict, list)):
        return parsed
    return None


class CppClient:
    """Small, dependency-light AllCPP client."""

    def __init__(
        self,
        credentials: Credentials | None = None,
        *,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
        session: Session | None = None,
    ) -> None:
        self.credentials = credentials or Credentials()
        self.timeout = timeout
        self.session = session or Session()
        self.server_offset = 0.0
        self._http_offset = 0.0
        self._time_source = "local"

    # ------------------------------------------------------------------
    # session / helpers
    # ------------------------------------------------------------------
    def set_credentials(self, credentials: Credentials) -> None:
        self.credentials = credentials

    def now(self) -> float:
        """Wall clock adjusted by the most recent AllCPP server Date header."""

        return time.time() + self.server_offset

    def _sync_server_time(self, response: Response) -> None:
        header = response.headers.get("Date")
        if not header:
            return
        try:
            server = parsedate_to_datetime(header)
        except (TypeError, ValueError):
            return
        if server.tzinfo is None:
            server = server.replace(tzinfo=UTC)
        self._http_offset = server.timestamp() - time.time()
        # HTTP Date is only second-precision and is usually rounded down.  Do
        # not apply its sub-second bias while the local clock looks sane.  It
        # still catches a grossly wrong system clock when NTP is unavailable.
        if self._time_source != "ntp":
            if abs(self._http_offset) >= 1.5:
                self.server_offset = self._http_offset
                self._time_source = "http"
            else:
                self.server_offset = 0.0
                self._time_source = "local"

    @staticmethod
    def _ntp_offset(packet: bytes, sent_at: float, received_at: float) -> float:
        """Calculate the SNTP clock offset from a 48-byte server response."""

        if len(packet) < 48:
            raise CppProtocolError("NTP 响应过短")
        fields = struct.unpack("!12I", packet[:48])
        mode = (fields[0] >> 24) & 0x7
        stratum = (fields[0] >> 16) & 0xFF
        if mode != 4 or stratum == 0:
            raise CppProtocolError("NTP 服务器未给出有效时间")
        seconds = fields[10] - 2208988800
        fraction = fields[11] / 2**32
        server_epoch = seconds + fraction
        return server_epoch - ((sent_at + received_at) / 2.0)

    def sync_time(self, *, timeout: float = 0.8) -> str:
        """Calibrate the clock with a small SNTP query when possible.

        Returns the source that was actually used: ``"ntp"``, ``"http"`` or
        ``"local"``.  UDP/123 is blocked on some networks, so failures quietly
        fall back to the local clock (with the coarse HTTP Date safeguard from
        :meth:`_sync_server_time`).  No external Python dependency is needed.
        """

        if self._time_source == "ntp":
            return "ntp"
        hosts = ("ntp5.aliyun.com", "time.cloudflare.com")
        for host in hosts:
            sock = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.settimeout(timeout)
                request = b"\x1b" + 47 * b"\x00"
                sent = time.time()
                sock.sendto(request, (host, 123))
                packet, _ = sock.recvfrom(48)
                received = time.time()
                offset = self._ntp_offset(packet, sent, received)
                if abs(offset) > 7 * 24 * 3600:
                    raise CppProtocolError("NTP 时间偏差异常")
                self.server_offset = offset
                self._time_source = "ntp"
                return "ntp"
            except (OSError, CppProtocolError, struct.error):
                continue
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
        return self._time_source

    def _headers(self, *, content_type: str | None = None) -> dict[str, str]:
        headers = dict(DEFAULT_HEADERS)
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def _cookies(self, *, include_auth: bool = True) -> dict[str, str] | None:
        if not include_auth:
            return None
        cookies = self.credentials.auth_cookies()
        return cookies or None

    def _send(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        data: Any = None,
        json_body: Any = None,
        include_auth: bool = True,
        session: Session | None = None,
        timeout: float | None = None,
        uncertain_on_error: bool = False,
    ) -> Response:
        use_session = session or self.session
        headers = self._headers(
            content_type=("application/json;charset=UTF-8" if json_body is not None else None)
        )
        cookies = self._cookies(include_auth=include_auth)
        try:
            response = use_session.request(
                method,
                url,
                params=params,
                data=data,
                json=json_body,
                headers=headers,
                cookies=cookies,
                timeout=timeout or self.timeout,
            )
        except requests.exceptions.ConnectTimeout as exc:
            raise CppNetworkError("连接 AllCPP 超时（请求未发出）") from exc
        except requests.exceptions.ReadTimeout as exc:
            raise CppNetworkError("读取 AllCPP 响应超时", uncertain=True) from exc
        except requests.exceptions.ConnectionError as exc:
            raise CppNetworkError(
                "网络连接中断",
                uncertain=uncertain_on_error,
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise CppNetworkError(
                f"网络请求失败：{exc}",
                uncertain=uncertain_on_error,
            ) from exc
        self._sync_server_time(response)
        return response

    def _is_html(self, response: Response) -> bool:
        content_type = (response.headers.get("content-type") or "").lower()
        if "text/html" in content_type or "application/xhtml" in content_type:
            return True
        text = response.text.lstrip("\ufeff \r\n\t")[:40].lower()
        return text.startswith(_HTML_PREFIXES)

    def _html_auth_error(self, response: Response) -> CppError:
        text = response.text
        final_url = (response.url or "").lower()
        if "/login" in final_url or "return_url=" in final_url:
            return CppAuthError("登录态已失效，请重新登录并导入最新 Cookie")
        if any(word in text for word in ("登录", "login", "Login")):
            return CppAuthError("登录态已失效，请重新登录并导入最新 Cookie")
        if any(word in text for word in ("人机", "验证", "滑块")):
            return CppChallengeError("AllCPP 要求完成人机校验；请到官网/APP 手动完成后再试")
        return CppProtocolError(
            "AllCPP 返回了网页而不是接口数据，可能触发了风控；请稍后重试或更新登录态",
            uncertain=response.request.method.upper() == "POST"
            if response.request is not None
            else False,
        )

    def _error_message(self, data: Any) -> tuple[str, Any]:
        if not isinstance(data, dict):
            return "", None
        code = data.get("code")
        if code is None:
            code = data.get("errorCode")
        message = data.get("message") or data.get("msg") or ""
        failure = data.get("isSuccess") is False or data.get("success") is False
        has_error_code = code not in (None, 0, "0", 200, "200")
        if not message and (failure or has_error_code):
            message = data.get("description") or ""
        return str(message), code

    def _failure_flag(self, data: Any) -> bool | None:
        if not isinstance(data, dict):
            return None
        for key in ("isSuccess", "success"):
            if key in data:
                return bool(data[key])
        return None

    def _has_payload(self, data: Any) -> bool:
        if not isinstance(data, dict):
            return bool(data)
        for key in (
            "result",
            "data",
            "token",
            "ticketTypeList",
            "ticketMain",
            "list",
            "id",
            "ticketName",
            "eventName",
            "remainderNum",
            "eventMainId",
        ):
            if key not in data:
                continue
            value = data.get(key)
            if key in {"result", "data"} and value in (None, 0, False, "", [], {}):
                continue
            if value is not None:
                return True
        return False

    def _raise_for_message(self, message: str, code: Any = None) -> None:
        text = str(message or "").strip()
        lower = text.lower()
        if "login" in lower:
            raise CppAuthError(text or "请先登录 AllCPP")
        kind = classify_message(text)
        if kind == CHALLENGE:
            raise CppChallengeError(text or "AllCPP 要求完成人机校验")
        if kind == AUTH:
            raise CppAuthError(text or "请先登录 AllCPP")
        if kind == EXISTING_ORDER:
            raise CppExistingOrderError(text)
        if kind == LIMIT:
            raise CppLimitError(text)
        if kind == SOLD_OUT:
            raise CppSoldOutError(text)
        if kind == NOT_STARTED:
            raise CppNotStartedError(text)
        if kind == RATE_LIMIT:
            raise CppRateLimitError(text)
        # Terminal and retryable API messages both surface as CppApiError;
        # the runner re-classifies them for its own retry policy.
        raise CppApiError(text or "AllCPP 接口返回错误", code=code)

    def _decode_json(
        self,
        response: Response,
        *,
        purpose: str,
        uncertain: bool = False,
    ) -> Any:
        if self._is_html(response):
            if purpose in {"ticket", "purchaser", "order"}:
                raise self._html_auth_error(response)
            text = response.text
            if "登录" in text or "login" in text.lower():
                raise CppAuthError("登录态已失效，请重新登录")
            raise CppProtocolError(
                "AllCPP 接口返回了 HTML 页面，可能触发了风控；请稍后重试",
                uncertain=uncertain,
            )
        data = _parse_json_response(response)
        if data is None:
            message = _message_from_text(response.text)
            if response.status_code >= 500:
                raise CppNetworkError(
                    message or "AllCPP 服务器错误",
                    uncertain=uncertain,
                )
            if response.status_code in (401, 403):
                raise CppAuthError(message or "登录态已失效，请重新登录")
            if response.status_code == 429:
                raise CppRateLimitError(message or "操作过于频繁，请稍后再试")
            if message:
                self._raise_for_message(message)
            raise CppProtocolError(
                f"AllCPP 返回了无法解析的响应（HTTP {response.status_code}）",
                uncertain=uncertain,
            )

        message, code = self._error_message(data)
        failure = self._failure_flag(data)
        if response.status_code == 401:
            raise CppAuthError(message or "登录态已失效，请重新登录")
        if response.status_code == 403:
            if any(hint in message for hint in BLOCKED_MESSAGE_HINTS):
                raise CppChallengeError(message)
            raise CppAuthError(message or "请求被拒绝，可能是登录态失效或风控")
        if response.status_code == 429:
            raise CppRateLimitError(message or "操作过于频繁，请稍后再试")
        if response.status_code >= 500:
            if message:
                self._raise_for_message(message, code)
            raise CppNetworkError(
                f"AllCPP 服务器错误（HTTP {response.status_code}）",
                uncertain=uncertain,
            )
        if response.status_code >= 400:
            if message:
                self._raise_for_message(message, code)
            raise CppProtocolError(
                f"AllCPP 请求失败（HTTP {response.status_code}）",
                uncertain=uncertain,
            )
        if failure is False:
            if message:
                self._raise_for_message(message, code)
            raise CppError("AllCPP 接口返回失败")
        if message and failure is not True and not self._has_payload(data):
            self._raise_for_message(message, code)
        return data

    # ------------------------------------------------------------------
    # authentication
    # ------------------------------------------------------------------
    def _extract_cookies(
        self,
        response: Response,
        *,
        session: Session,
        json_data: Any = None,
    ) -> dict[str, str]:
        cookies: dict[str, str] = {}
        for jar in (response.cookies, session.cookies):
            try:
                cookies.update({str(k): str(v) for k, v in jar.get_dict().items()})
            except (AttributeError, TypeError):
                continue
        token = ""
        if isinstance(json_data, dict):
            token = str(json_data.get("token") or "")
        if not token:
            token = cookies.get("token", "")
        if token:
            cookies["token"] = token
        return {k: v for k, v in cookies.items() if k and v}

    def _login_request(
        self,
        url: str,
        *,
        data: Any = None,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        content_type: str | None = None,
    ) -> tuple[Any, Session, Response]:
        session = Session()
        headers = self._headers(content_type=content_type)
        try:
            response = session.request(
                "POST",
                url,
                params=params,
                data=data,
                json=json_body,
                headers=headers,
                timeout=self.timeout,
            )
        except requests.exceptions.ConnectTimeout as exc:
            raise CppNetworkError("连接 AllCPP 登录服务超时") from exc
        except requests.exceptions.RequestException as exc:
            raise CppNetworkError(f"登录请求失败：{exc}") from exc
        self._sync_server_time(response)
        if self._is_html(response):
            text = response.text
            message = _message_from_text(text)
            if "登录" in text or "login" in text.lower():
                raise CppAuthError(message or "登录失败：登录态未生效")
            raise CppApiError(message or "登录失败：AllCPP 返回了网页")
        payload = _parse_json_response(response)
        if payload is None:
            message = response.text.strip()[:300]
            if response.status_code == 429:
                raise CppRateLimitError(message or "操作过于频繁，请稍后再试")
            if response.status_code >= 500:
                raise CppApiError(message or "登录服务暂时不可用")
            raise CppApiError(message or "登录失败：响应无法解析")
        message, code = self._error_message(payload)
        failure = self._failure_flag(payload)
        if response.status_code >= 400 or failure is False:
            self._raise_for_message(message or "登录失败", code)
        if message and not self._has_payload(payload):
            self._raise_for_message(message, code)
        return payload, session, response

    def _adopt_login(
        self,
        payload: Any,
        session: Session,
        response: Response,
    ) -> Credentials:
        if not isinstance(payload, dict) or not payload.get("token"):
            raise CppAuthError("登录接口没有返回 token，请稍后重试")
        self.session = session
        cookies = self._extract_cookies(response, session=session, json_data=payload)
        token = str(payload["token"])
        self.credentials = Credentials(
            token=token,
            account=str(payload.get("account") or payload.get("phone") or self.credentials.account),
            nickname=str(payload.get("nickname") or ""),
            cookies=cookies,
            updated_at=time.time(),
        )
        # Some responses are HTTP 200 but still do not carry the ticket-server
        # session cookie if the browser/proxy stripped it.  Verify now so the
        # UI can give a precise error instead of failing at the sale page.
        self.sync_user()
        return self.credentials

    def login(self, account: str, password: str) -> Credentials:
        """Log in with an account (phone/email) and password."""

        account = str(account or "").strip()
        password = str(password or "")
        if not account or not password:
            raise CppAuthError("请输入 AllCPP 账号和密码")
        payload, session, response = self._login_request(
            f"{USER_BASE}/api/login/normal",
            data={
                "account": account,
                "password": password,
                "phoneAccountBindToken": "",
                "thirdAccountBindToken": "",
            },
            content_type="application/x-www-form-urlencoded;charset=UTF-8",
        )
        # Preserve the submitted account if the API omits it.
        credentials = self._adopt_login(payload, session, response)
        if not credentials.account:
            credentials.account = account
        return credentials

    def send_sms_code(self, phone: str, country: str = "86") -> str:
        """Request an SMS login code.

        The current web client calls ``/api/code/phone/web`` with an MD5
        signature.  The legacy app endpoint is tried only if the current one
        is unavailable, so a working first request is never repeated.
        """

        phone = str(phone or "").strip()
        country = str(country or "86").strip().lstrip("+") or "86"
        if not phone:
            raise CppAuthError("请输入手机号")
        if country == "86" and not re.fullmatch(r"1\d{10}", phone):
            raise CppAuthError("请输入正确的 11 位中国大陆手机号")
        if country != "86" and not re.fullmatch(r"\d{5,15}", phone):
            raise CppAuthError("手机号格式不正确")

        errors: list[str] = []
        attempts = [
            (
                f"{USER_BASE}/api/code/phone/web",
                {"country": country, "phone": phone, "sign": sms_sign(phone)},
            ),
            (f"{USER_BASE}/api/code/phone", {"country": country, "phone": phone}),
        ]
        for index, (url, params) in enumerate(attempts):
            try:
                response = self._send(
                    "GET",
                    url,
                    params=params,
                    include_auth=False,
                    uncertain_on_error=False,
                )
            except CppNetworkError as exc:
                errors.append(str(exc))
                if index == len(attempts) - 1:
                    raise
                continue
            text = response.text.strip()
            data = _parse_json_response(response)
            if data is not None:
                message, code = self._error_message(data)
                failure = self._failure_flag(data)
                if response.status_code < 400 and failure is not False:
                    if message and not self._has_payload(data):
                        # Some deployments return {"message": "SUCCESS"}.
                        if "成功" in message or "success" in message.lower():
                            return message
                        self._raise_for_message(message, code)
                    return text or "验证码已发送"
                if message:
                    self._raise_for_message(message, code)
            if response.status_code < 400 and ("SUCCESS" in text.upper() or "成功" in text):
                return text
            if text:
                message = _message_from_text(text)
                if message:
                    errors.append(message)
                    # An explicit rate-limit message should not trigger a
                    # second send to the legacy endpoint.
                    if any(hint in message for hint in ("频繁", "稍后再试", "请求过多")):
                        self._raise_for_message(message)
                continue
            errors.append(f"HTTP {response.status_code}")
        raise CppApiError(errors[-1] if errors else "验证码发送失败")

    def login_with_code(self, phone: str, code: str, country: str = "86") -> Credentials:
        """Log in with an SMS verification code."""

        phone = str(phone or "").strip()
        code = str(code or "").strip()
        country = str(country or "86").strip().lstrip("+") or "86"
        if not phone or not code:
            raise CppAuthError("请输入手机号和验证码")
        if country == "86" and not re.fullmatch(r"1\d{10}", phone):
            raise CppAuthError("请输入正确的 11 位中国大陆手机号")
        # Current web build puts these fields in the query string and POSTs an
        # empty body.  The backend also accepts the older form encoding, but
        # following the live client avoids surprises.
        params = {
            "country": country,
            "phone": phone,
            "phoneCode": code,
            "thirdAccountBindToken": "",
        }
        payload, session, response = self._login_request(
            f"{USER_BASE}/api/login/phone/code",
            params=params,
            data={},
            content_type="application/x-www-form-urlencoded;charset=UTF-8",
        )
        credentials = self._adopt_login(payload, session, response)
        if not credentials.account:
            credentials.account = phone
        return credentials

    def verify_cookies(self, cookies: dict[str, str]) -> Credentials:
        """Validate imported browser cookies and return a Credentials object."""

        token = str(cookies.get("token") or "")
        if not token:
            raise CppAuthError("Cookie 中缺少 token，请从 cp.allcpp.cn 导出登录态")
        if not cookies.get("JSESSIONID"):
            # The legacy ticket service can still issue a session after a
            # token-authenticated request; verify before rejecting outright.
            pass
        credentials = Credentials(
            token=token,
            cookies={str(k): str(v) for k, v in cookies.items() if k},
            updated_at=time.time(),
        )
        old = self.credentials
        self.credentials = credentials
        try:
            self.sync_user()
        except Exception:
            self.credentials = old
            raise
        return self.credentials

    def sync_user(self) -> Credentials:
        """Refresh the account profile from ``/rest/my``."""

        if not self.credentials.is_logged_in:
            raise CppAuthError("请先登录 AllCPP 账号")
        response = self._send(
            "GET",
            f"{USER_BASE}/rest/my",
            include_auth=True,
        )
        data = self._decode_json(response, purpose="auth")
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            data = data["result"]
        if not isinstance(data, dict):
            raise CppProtocolError("无法解析 AllCPP 账号信息")
        user_id = int(data.get("id") or data.get("userId") or 0)
        if not user_id:
            raise CppAuthError("登录态未生效，请重新登录")
        self.credentials.user_id = user_id
        self.credentials.nickname = str(
            data.get("nickname") or data.get("nickName") or data.get("name") or ""
        )
        account = data.get("account") or data.get("phone") or data.get("mobile")
        if account:
            self.credentials.account = str(account)
        self.credentials.account_status = int(data.get("accountStatus") or data.get("status") or 0)
        self.credentials.verified = True
        self.credentials.updated_at = time.time()
        return self.credentials

    # ------------------------------------------------------------------
    # events and tickets
    # ------------------------------------------------------------------
    def get_event(self, event_id: int) -> EventInfo:
        response = self._send(
            "GET",
            f"{WEB_BASE}/allcpp/event/getEventMainModel.do",
            params={"eventMainId": int(event_id)},
            include_auth=False,
        )
        data = self._decode_json(response, purpose="event")
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            data = data["result"]
        if not isinstance(data, dict) or not (data.get("id") or data.get("name")):
            raise CppApiError("未找到该 CPP 活动，请检查活动 ID")
        event = EventInfo.from_api(data)
        if not event.id:
            raise CppApiError("活动数据缺少 ID")
        return event

    def search_events(self, keyword: str, *, size: int = 12) -> list[EventInfo]:
        keyword = str(keyword or "").strip()
        if not keyword:
            raise CppApiError("请输入要搜索的演出关键词")
        response = self._send(
            "GET",
            f"{WEB_BASE}/api/event/getEventMainList.do",
            params={
                "cityid": 0,
                "isnew": 1,
                "pageindex": 1,
                "pagesize": max(1, min(50, int(size))),
                "orderbyid": 0,
                "searchstring": keyword,
                "typeid": 0,
                "isonline": -1,
            },
        )
        data = self._decode_json(response, purpose="event")
        events: list[dict[str, Any]] = []
        if isinstance(data, dict):
            result = data.get("result") or data.get("data") or {}
            if isinstance(result, dict):
                events = list(result.get("list") or result.get("data") or [])
            elif isinstance(result, list):
                events = list(result)
        elif isinstance(data, list):
            events = list(data)
        return [EventInfo.from_api(item) for item in events if isinstance(item, dict)]

    def get_ticket_data(self, event_id: int, ticket_main_id: int | None = None) -> TicketData:
        response = self._send(
            "GET",
            f"{WEB_BASE}/allcpp/ticket/getTicketTypeList.do",
            params={
                "eventMainId": int(event_id),
                **({"ticketMainId": int(ticket_main_id)} if ticket_main_id else {}),
            },
        )
        data = self._decode_json(response, purpose="ticket")
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            data = data["result"]
        if not isinstance(data, dict):
            raise CppProtocolError("无法解析票档数据")
        ticket_main = data.get("ticketMain") if isinstance(data.get("ticketMain"), dict) else {}
        ticket_items = data.get("ticketTypeList") or data.get("tickets") or []
        if not isinstance(ticket_items, list):
            ticket_items = []
        event = EventInfo.from_api(
            {
                "id": ticket_main.get("eventMainId") or event_id,
                "name": ticket_main.get("eventName") or "",
                **(
                    {"enterTime": ticket_main.get("enterTime")}
                    if ticket_main.get("enterTime")
                    else {}
                ),
            }
        )
        tickets = [
            TicketType.from_api(item)
            for item in ticket_items
            if isinstance(item, dict) and item.get("id")
        ]
        tickets.sort(key=lambda item: (item.ticket_main_id, item.square, item.price, item.id))
        return TicketData(
            event=event,
            tickets=tickets,
            ticket_main=dict(ticket_main),
            raw=dict(data),
        )

    def get_ticket_types(self, event_id: int) -> list[TicketType]:
        return self.get_ticket_data(event_id).tickets

    def get_purchasers(self) -> list[Purchaser]:
        response = self._send(
            "GET",
            f"{WEB_BASE}/allcpp/user/purchaser/getList.do",
        )
        data = self._decode_json(response, purpose="purchaser")
        if isinstance(data, dict):
            data = data.get("result") or data.get("data") or []
        if not isinstance(data, list):
            raise CppProtocolError("无法解析购票人列表")
        return [
            Purchaser.from_api(item) for item in data if isinstance(item, dict) and item.get("id")
        ]

    # ------------------------------------------------------------------
    # orders
    # ------------------------------------------------------------------
    def purchase(
        self,
        ticket: TicketType,
        *,
        event_id: int,
        count: int,
        purchaser_ids: list[int] | None = None,
        channel: str = "wechat",
    ) -> OrderReceipt:
        """Submit a ticket order.

        This method sends the same signed request as the browser.  A network
        failure after the request is sent is marked uncertain because the
        server may have created an order even when no response arrives.
        """

        channel = channel if channel in {"wechat", "alipay"} else "wechat"
        signed: SignedTicketRequest = sign_ticket_now(ticket.id)
        ids = [str(int(value)) for value in (purchaser_ids or []) if int(value) > 0]
        params: dict[str, Any] = {
            "ticketTypeId": ticket.id,
            "count": int(count),
            "nonce": signed.nonce,
            "timeStamp": signed.timestamp,
            "sign": signed.signature,
        }
        if channel == "wechat":
            # The current web SPA uses the H5 WeChat channel (payType=1).
            # payType=0 belonged to the legacy PC route and can be rejected as
            # "当前渠道暂不支持下单".
            params["payType"] = 1
            endpoint = "/allcpp/ticket/buyTicketWeixin.do"
        else:
            # Current web SPA uses the WAP Alipay endpoint; result.body is a
            # payment URL rather than the legacy PC HTML form.
            endpoint = "/allcpp/ticket/buyTicketAliWapPay.do"
        if ids:
            params["purchaserIds"] = ",".join(ids)

        response = self._send(
            "POST",
            f"{WEB_BASE}{endpoint}",
            params=params,
            data={},
            uncertain_on_error=True,
        )
        # A 5xx response after a purchase attempt might hide an order that the
        # backend already created.  Stop rather than resubmitting.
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
        data = self._decode_json(response, purpose="order", uncertain=True)
        if not isinstance(data, dict):
            raise CppProtocolError("无法解析下单响应", uncertain=True)
        failure = self._failure_flag(data)
        message, code = self._error_message(data)
        if failure is False or response.status_code >= 400:
            if message:
                self._raise_for_message(message, code)
            raise CppApiError("下单失败", code=code)
        result = data.get("result")
        if not isinstance(result, dict):
            if message:
                self._raise_for_message(message, code)
            raise CppProtocolError("下单响应缺少 result", uncertain=True)
        # Explicit purchase errors may arrive inside result.message.
        inner_message = str(result.get("message") or result.get("description") or "")
        if inner_message and not (
            result.get("orderid")
            or result.get("mweburl")
            or result.get("body")
            or result.get("code")
        ):
            self._raise_for_message(inner_message, code)
        order_id = int(result.get("orderid") or result.get("orderId") or 0)
        code_payload = str(result.get("code") or "")
        mweburl = str(result.get("mweburl") or result.get("payUrl") or "")
        body_payload = str(result.get("body") or "")
        pay_url = ""
        pay_html = ""
        if channel == "wechat":
            if mweburl:
                pay_url = mweburl
                if order_id:
                    redirect = TICKET_ORDER_URL.format(order_id=order_id)
                    separator = "&" if "?" in pay_url else "?"
                    pay_url = f"{pay_url}{separator}redirect_url={quote(redirect, safe='')}"
            elif body_payload.startswith(("http://", "https://")):
                pay_url = body_payload
            elif body_payload:
                pay_html = body_payload
        else:
            if body_payload.startswith(("http://", "https://")):
                pay_url = body_payload
            elif body_payload:
                pay_html = body_payload
            if not pay_url and mweburl:
                pay_url = mweburl
        if not (order_id or code_payload or pay_url or pay_html):
            if message:
                self._raise_for_message(message, code)
            raise CppProtocolError("下单响应不完整", uncertain=True)
        return OrderReceipt(
            channel=channel,
            order_id=order_id,
            order_code=code_payload,
            pay_url=pay_url,
            pay_html=pay_html,
            message=message or str(result.get("msg") or ""),
            raw=dict(result),
        )

    def pay_again(
        self,
        order_id: int,
        *,
        event_id: int,
        count: int,
        ticket_price: int,
        channel: str = "wechat",
    ) -> OrderReceipt:
        """Ask AllCPP for a new payment session for an existing unpaid order.

        This never creates a new order.  It is a best-effort fallback used when
        the original purchase response did not include a payment URL.
        """

        channel = channel if channel in {"wechat", "alipay"} else "wechat"
        paytype = 1 if channel == "wechat" else 2
        ticket_info = f"{int(event_id)},{int(count)},{int(ticket_price) * int(count)}"
        response = self._send(
            "POST",
            f"{WEB_BASE}/allcpp/ticket/buyTicketForOrder.do",
            params={
                "orderid": int(order_id),
                "ticketInfo": ticket_info,
                "paytype": paytype,
            },
            data={},
            uncertain_on_error=False,
        )
        if response.status_code >= 500:
            raise CppNetworkError(
                f"查询已有订单支付页失败（HTTP {response.status_code}）",
                uncertain=False,
            )
        data = self._decode_json(response, purpose="order", uncertain=False)
        if not isinstance(data, dict):
            raise CppProtocolError("无法解析已有订单支付响应")
        failure = self._failure_flag(data)
        message, code = self._error_message(data)
        if failure is False:
            if message:
                self._raise_for_message(message, code)
            raise CppApiError("获取已有订单支付页失败", code=code)
        result = data.get("result")
        if not isinstance(result, dict):
            if message:
                self._raise_for_message(message, code)
            raise CppProtocolError("已有订单支付响应缺少 result")
        mweburl = str(result.get("mweburl") or "")
        body_payload = str(result.get("body") or "")
        pay_url = ""
        pay_html = ""
        if mweburl:
            pay_url = mweburl
        elif body_payload.startswith(("http://", "https://")):
            pay_url = body_payload
        elif body_payload:
            pay_html = body_payload
        return OrderReceipt(
            channel=channel,
            order_id=int(order_id),
            order_code=str(result.get("code") or ""),
            pay_url=pay_url,
            pay_html=pay_html,
            message=message or str(result.get("msg") or ""),
            raw=dict(result),
        )

    def get_unpaid_orders(self, *, size: int = 30) -> list[dict[str, Any]]:
        response = self._send(
            "GET",
            f"{WEB_BASE}/api/tk/getList.do",
            params={
                "type": UNPAID_ORDER_TYPE,
                "sort": 0,
                "index": 1,
                "size": max(1, min(100, int(size))),
            },
        )
        data = self._decode_json(response, purpose="order")
        if isinstance(data, dict):
            result = data.get("result")
            if isinstance(result, dict):
                data = result.get("data") or result.get("list") or []
            else:
                data = []
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict)]

    def sync_order_presence(self, order_id: int) -> dict[str, Any] | None:
        for item in self.get_unpaid_orders(size=50):
            if str(item.get("id")) == str(order_id):
                return item
        return None

    def judge_wechat_pay(self, order_id: int) -> dict[str, Any]:
        response = self._send(
            "GET",
            f"{WEB_BASE}/allcpp/ticket/judgeWXPay.do",
            params={"orderId": int(order_id)},
        )
        data = self._decode_json(response, purpose="order")
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            return data["result"]
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------
    # links
    # ------------------------------------------------------------------
    @staticmethod
    def ticket_detail_url(event_id: int) -> str:
        return TICKET_DETAIL_URL.format(event_id=event_id)

    @staticmethod
    def order_url(order_id: int, *, unpaid: bool = True) -> str:
        return (TICKET_ORDER_UNPAID_URL if unpaid else TICKET_ORDER_URL).format(order_id=order_id)

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()[:12]

    def close(self) -> None:
        try:
            self.session.close()
        except Exception:
            pass

    # Avoid accidental logging of cookies / tokens in debug representations.
    def __repr__(self) -> str:
        return f"CppClient(user_id={self.credentials.user_id!r}, logged_in={self.credentials.is_logged_in})"


__all__ = ["CppClient"]
