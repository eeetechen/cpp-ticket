"""HTTP client for the Xiaomang H5 ticket API.

The client intentionally keeps the protocol close to the web front-end:

* every request carries the same device/common parameters and ``xm_dig_v1``;
* authenticated requests carry ``uuid`` and ``ticket``;
* JSON POST bodies contain the common parameters and are signed as a sorted
  JSON body;
* form POST bodies are signed by the query string only, matching the H5
  interceptor's ``URLSearchParams`` behavior.
"""

from __future__ import annotations

import random
import time
import uuid
from collections.abc import Mapping
from typing import Any
from urllib.parse import urljoin

import requests
from requests import RequestException

from . import crypto
from .constants import (
    ACCOUNT_BASE,
    API_BASE,
    APP_KEY,
    H5_PAY_CODE_NUMS,
    HEADER_ORIGIN,
    HEADER_REFERER,
    INVOKER,
    MOBILE_USER_AGENT,
    QUEUE_BASE,
    SEARCH_BASE,
)
from .exceptions import (
    XiaomangAuthError,
    XiaomangChallengeError,
    XiaomangError,
    XiaomangNetworkError,
    XiaomangProtocolError,
    XiaomangRateLimitError,
)
from .models import (
    Credentials,
    OrderDetails,
    PaymentChannel,
    TicketProduct,
    parse_order_details,
)

_CHALLENGE_CODES = {2199, 2299}
_AUTH_CODES = {2002, 6424}
_RATE_LIMIT_CODES = {3001}
_SAFE_COOKIE_NAMES = {"SESSIONID_KEY", "SESSIONID_PATH"}


class XiaomangClient:
    """A synchronous client bound to one login/device state."""

    def __init__(
        self,
        credentials: Credentials | None = None,
        *,
        timeout: float = 12.0,
        user_agent: str = MOBILE_USER_AGENT,
        proxies: dict[str, str] | None = None,
    ) -> None:
        self.credentials = credentials or Credentials()
        self.timeout = timeout
        self.user_agent = user_agent
        self.session = requests.Session()
        if proxies:
            self.session.proxies.update(proxies)
        self.session.headers.update(
            {
                "User-Agent": user_agent,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Origin": HEADER_ORIGIN,
                "Referer": HEADER_REFERER,
            }
        )
        self._time_offset_ms = 0.0
        if (
            not self.credentials.session_id
            and self.credentials.cookies.get("SESSIONID_KEY")
        ):
            self.credentials.session_id = self.credentials.cookies["SESSIONID_KEY"]
        if not self.credentials.session_id:
            self.credentials.session_id = uuid.uuid4().hex
        self._apply_cookies()

    # ------------------------------------------------------------------
    # identity / cookies
    # ------------------------------------------------------------------
    def _apply_cookies(self) -> None:
        device_id = self.credentials.device_id
        if not self.credentials.session_id:
            self.credentials.session_id = uuid.uuid4().hex
        if device_id:
            self._set_cookie("uuid4", device_id)
        for name, value in (self.credentials.cookies or {}).items():
            if value:
                self._set_cookie(name, value)
        if self.credentials.is_logged_in:
            now = int(time.time() * 1000)
            self._set_cookie("uuid", self.credentials.uuid)
            # The H5 client stores HDCN as ticket-timestamp.
            self._set_cookie("HDCN", f"{self.credentials.ticket}-{now}")
        # The H5 analytics SDK creates a 32-hex SESSIONID_KEY client-side. It
        # is also sent as the order confirmation payload's ``sessionid``.
        if self.credentials.session_id:
            self._set_cookie("SESSIONID_KEY", self.credentials.session_id)

    def _set_cookie(self, name: str, value: str) -> None:
        if not name or value is None:
            return
        try:
            self.session.cookies.set(name, value, domain=".mgtv.com", path="/")
        except (ValueError, TypeError):
            # Keep the API state usable even if a pasted cookie contains
            # characters that Requests refuses to serialize.
            pass

    def export_cookies(self) -> dict[str, str]:
        return {cookie.name: cookie.value for cookie in self.session.cookies}

    def capture_session(self) -> Credentials:
        """Copy response cookies / verifier values back into the credentials."""

        self.credentials.cookies = self.export_cookies()
        session_id = self.session.cookies.get("SESSIONID_KEY")
        if session_id:
            self.credentials.session_id = str(session_id)
        return self.credentials

    def _clear_auth_session(self) -> None:
        self._set_cookie("uuid", "")
        self._set_cookie("HDCN", "")
        for name in ("uuid", "HDCN"):
            for cookie in list(self.session.cookies):
                if cookie.name == name and cookie.value == "":
                    try:
                        self.session.cookies.clear(
                            cookie.domain, cookie.path, cookie.name
                        )
                    except KeyError:
                        pass

    def _require_login(self) -> None:
        if not self.credentials.is_logged_in:
            raise XiaomangAuthError("请先登录小芒账号")

    # ------------------------------------------------------------------
    # common parameters / signing
    # ------------------------------------------------------------------
    def _common_params(self) -> dict[str, str]:
        device = self.credentials.device_id or ""
        ua = self.user_agent
        params: dict[str, str] = {
            "device": device,
            "deviceid": device,
            "osVersion": "",
            "did": device,
            "mod": "",
            "mf": "",
            "net": "",
            "callback": "",
            "_support": "10100001",
            "osType": "h5",
            "h5osSys": "ios",
            "src": "",
            "origin": "mweb",
            "rch": "",
            "source_channel": "",
            "uastr": ua,
            "smVersion": "1.0.0",
        }
        if self.credentials.is_logged_in:
            params["uuid"] = self.credentials.uuid
            params["ticket"] = self.credentials.ticket
        if self.credentials.xmtail:
            params["xmtail"] = self.credentials.xmtail
        return params

    def _signing_params(self) -> tuple[dict[str, str], str]:
        return self._common_params(), self.credentials.version

    def server_now_ms(self) -> float:
        return time.time() * 1000.0 - self._time_offset_ms

    def sync_time(self) -> int:
        """Calibrate the local clock using Xiaomang's own server endpoint."""

        started = time.time() * 1000.0
        payload = self._request_json(
            "GET",
            API_BASE,
            "/server/time",
            include_common=True,
        )
        finished = time.time() * 1000.0
        data = self._data(payload)
        server_ms = data.get("server_time_int")
        if server_ms is None:
            raise XiaomangProtocolError("服务器时间响应缺少 server_time_int")
        self._time_offset_ms = ((started + finished) / 2.0) - float(server_ms)
        return int(server_ms)

    def _dy_sign(self) -> str:
        self._require_login()
        return crypto.dy_sign(
            self.credentials.uuid,
            self.credentials.version,
            self.server_now_ms(),
        )

    def _ma_sign(self) -> str:
        self._require_login()
        return crypto.ma_sign(
            self.credentials.uuid,
            self.credentials.version,
            self.server_now_ms(),
            big=self.credentials.version_ma_big,
            si=self.credentials.version_ma_si,
        )

    # ------------------------------------------------------------------
    # low-level HTTP
    # ------------------------------------------------------------------
    def _request_json(
        self,
        method: str,
        base_url: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        form_body: Mapping[str, Any] | None = None,
        include_common: bool = True,
        accept_codes: set[int] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Send one signed request and return the parsed JSON payload.

        The request is not raised on business error codes; callers use
        :meth:`_data` or inspect the payload themselves.
        """

        if json_body is not None and form_body is not None:
            raise ValueError("json_body and form_body are mutually exclusive")

        common = self._common_params()
        query: dict[str, Any] = {str(k): v for k, v in (params or {}).items()}
        signed_body: Any = None
        body: Any = None
        form: Any = None

        if method.upper() == "GET":
            if include_common:
                query = {**common, **query}
        elif json_body is not None:
            body = {**common, **json_body} if include_common else dict(json_body)
            signed_body = body
        elif form_body is not None:
            form = (
                {**common, **form_body}
                if include_common
                else dict(form_body)
            )
        else:
            if include_common:
                query = {**common, **query}

        query["app_key"] = APP_KEY
        signature = crypto.xm_dig_v1(query, signed_body)
        query["xm_dig_v1"] = signature

        url = urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))
        try:
            response = self.session.request(
                method.upper(),
                url,
                params={k: self._param_string(v) for k, v in query.items()},
                json=body,
                data=form,
                timeout=timeout or self.timeout,
            )
        except RequestException as exc:
            raise XiaomangNetworkError(
                f"请求小芒接口失败：{method.upper()} {path}"
            ) from exc

        if response.status_code >= 400:
            raise XiaomangError(
                f"小芒接口返回 HTTP {response.status_code}",
                code=response.status_code,
                payload=response.text[:400],
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise XiaomangProtocolError(
                f"小芒接口返回了非 JSON 响应：{method.upper()} {path}",
                payload=response.text[:400],
            ) from exc
        if not isinstance(payload, dict):
            raise XiaomangProtocolError(
                f"小芒接口返回了无法识别的响应：{method.upper()} {path}",
                payload=payload,
            )

        if accept_codes:
            code = self._code_of(payload)
            if code not in accept_codes and code != 200:
                self._raise_business_error(payload)
        return payload

    @staticmethod
    def _param_string(value: Any) -> str:
        if value is True:
            return "true"
        if value is False:
            return "false"
        return str(value)

    @staticmethod
    def _code_of(payload: Mapping[str, Any]) -> int | None:
        value = payload.get("code", payload.get("status"))
        try:
            return int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _msg_of(payload: Mapping[str, Any]) -> str:
        return str(payload.get("msg") or payload.get("message") or "小芒接口返回错误")

    def _raise_business_error(self, payload: Mapping[str, Any]) -> None:
        code = self._code_of(payload)
        msg = self._msg_of(payload)
        data = payload.get("data")
        if code in _AUTH_CODES:
            raise XiaomangAuthError(msg, code=code, data=data, payload=payload)
        if code in _CHALLENGE_CODES:
            raise XiaomangChallengeError(
                f"{msg}，需要在小芒页面完成滑块/安全验证",
                code=code,
                data=data,
                payload=payload,
            )
        if code in _RATE_LIMIT_CODES:
            raise XiaomangRateLimitError(msg, code=code, data=data, payload=payload)
        raise XiaomangError(msg, code=code, data=data, payload=payload)

    def _data(
        self,
        payload: Mapping[str, Any],
        *,
        context: str = "小芒接口",
        accepted_codes: tuple[int, ...] = (200,),
    ) -> Any:
        code = self._code_of(payload)
        if code in accepted_codes:
            return payload.get("data")
        self._raise_business_error(payload)
        # _raise_business_error always raises; this keeps type checkers happy.
        raise XiaomangError(f"{context}请求失败", code=code, payload=payload)

    def unwrap(self, payload: Mapping[str, Any], *, context: str = "小芒接口") -> Any:
        """Public wrapper used when the caller has a raw business payload."""

        return self._data(payload, context=context)

    # ------------------------------------------------------------------
    # account
    # ------------------------------------------------------------------
    def send_sms_code(self, phone: str, area_code: str = "86") -> dict[str, Any]:
        phone = (phone or "").strip()
        area_code = (area_code or "86").strip().lstrip("+")
        if not phone:
            raise XiaomangError("请输入手机号")
        if area_code == "86" and not (
            len(phone) == 11 and phone.isdigit() and phone.startswith("1")
        ):
            raise XiaomangError("中国大陆手机号格式不正确")
        if not phone.isdigit():
            raise XiaomangError("手机号格式不正确")

        params = {
            "invoker": INVOKER,
            "mobile": crypto.aes_ecb_encrypt_base64(phone),
            "smscode": area_code,
            "xmencrypt": "1",
            "sign": crypto.sms_sign(phone),
            "operation": "mobilecodelogin",
        }
        payload = self._request_json(
            "GET",
            ACCOUNT_BASE,
            "/v3/GetMobileCode",
            params=params,
            accept_codes={200, 106},
        )
        code = self._code_of(payload)
        if code not in (200, 106):
            self._raise_business_error(payload)
        data = payload.get("data")
        return data if isinstance(data, dict) else {"raw": data}

    def login_with_code(
        self,
        phone: str,
        sms_code: str,
        area_code: str = "86",
    ) -> Credentials:
        phone = (phone or "").strip()
        sms_code = (sms_code or "").strip()
        area_code = (area_code or "86").strip().lstrip("+")
        if not phone or not sms_code:
            raise XiaomangError("请输入手机号和短信验证码")

        params = {
            "invoker": INVOKER,
            "mobile": crypto.aes_ecb_encrypt_base64(phone),
            "smscode": area_code,
            "mobilecode": crypto.aes_ecb_encrypt_base64(sms_code),
            "xmencrypt": "1",
        }
        payload = self._request_json(
            "POST",
            ACCOUNT_BASE,
            "/MobileCodeLogin",
            params=params,
            accept_codes={200},
        )
        data = self._data(payload, context="短信登录")
        if not isinstance(data, dict):
            raise XiaomangProtocolError("登录响应缺少用户信息")

        ticket = str(data.get("ticket") or "")
        user_uuid = str(data.get("uuid") or "")
        if not ticket or not user_uuid:
            raise XiaomangAuthError("登录响应缺少 ticket/uuid")
        if data.get("relate_mobile") is False:
            raise XiaomangError("该账号尚未绑定手机号，请先在小芒 App 中完成绑定")

        self.credentials = Credentials(
            device_id=self.credentials.device_id,
            ticket=ticket,
            uuid=user_uuid,
            phone=phone,
            area_code=area_code,
            nickname=str(data.get("nickname") or ""),
            version=self.credentials.version,
            version_ma_big=self.credentials.version_ma_big,
            version_ma_si=self.credentials.version_ma_si,
            xmtail=str(data.get("xmtail") or ""),
        )
        # Refresh cookies after replacing the auth state.
        self.session.cookies.clear()
        self._apply_cookies()

        # The home-info endpoint supplies the version used by dy/masign.
        try:
            self.refresh_user_config()
        except XiaomangError:
            # A newly logged-in account can still be used without the optional
            # version field; do not fail login just because this call failed.
            pass
        try:
            self.fetch_user_info(update_credentials=True)
        except XiaomangError:
            pass
        self.capture_session()
        self.credentials.updated_at = time.time()
        return self.credentials

    def import_login_state(
        self,
        ticket: str,
        user_uuid: str,
        *,
        phone: str = "",
        area_code: str = "86",
        extra_cookies: Mapping[str, str] | None = None,
    ) -> Credentials:
        ticket = (ticket or "").strip()
        user_uuid = (user_uuid or "").strip()
        if not ticket or not user_uuid:
            raise XiaomangError("导入登录态需要 ticket 和 uuid")

        self.credentials = Credentials(
            ticket=ticket,
            uuid=user_uuid,
            phone=phone or self.credentials.phone,
            area_code=area_code or self.credentials.area_code or "86",
            device_id=self.credentials.device_id,
            version=self.credentials.version,
            version_ma_big=self.credentials.version_ma_big,
            version_ma_si=self.credentials.version_ma_si,
            xmtail=self.credentials.xmtail,
            cookies=dict(extra_cookies or {}),
            session_id=str(
                (extra_cookies or {}).get("SESSIONID_KEY")
                or self.credentials.session_id
                or uuid.uuid4().hex
            ),
        )
        self.session.cookies.clear()
        self._apply_cookies()
        self.fetch_user_info(update_credentials=True)
        try:
            self.refresh_user_config()
        except XiaomangError:
            pass
        self.capture_session()
        self.credentials.updated_at = time.time()
        return self.credentials

    def fetch_user_info(self, *, update_credentials: bool = False) -> dict[str, Any]:
        if not self.credentials.ticket:
            raise XiaomangAuthError("当前没有 ticket")
        payload = self._request_json(
            "GET",
            ACCOUNT_BASE,
            "/GetUserInfo",
            params={
                "ticket": self.credentials.ticket,
                "invoker": INVOKER,
                "t": f"{random.random() * 1000:.3f}",
            },
        )
        data = self._data(payload, context="获取用户信息")
        if isinstance(data, dict) and update_credentials:
            self.credentials.nickname = str(
                data.get("nickname") or data.get("nick_name") or self.credentials.nickname
            )
            self.credentials.phone = str(
                data.get("mobile") or data.get("phone") or self.credentials.phone
            )
            self.credentials.uuid = str(data.get("uuid") or self.credentials.uuid)
        return data if isinstance(data, dict) else {}

    def refresh_user_config(self) -> dict[str, Any]:
        payload = self._request_json(
            "GET",
            API_BASE,
            "/user/home/info",
        )
        data = self._data(payload, context="获取用户配置")
        if isinstance(data, dict):
            # The H5 code passes data.version to the dy/masign key derivation.
            if "version" in data:
                self.credentials.version = str(data.get("version") or "")
            if data.get("version_ma_big"):
                self.credentials.version_ma_big = str(data["version_ma_big"])
            if data.get("version_ma_si"):
                self.credentials.version_ma_si = str(data["version_ma_si"])
            if data.get("unixtime"):
                try:
                    server_ms = float(data["unixtime"]) * 1000.0
                    self._time_offset_ms = time.time() * 1000.0 - server_ms
                except (TypeError, ValueError):
                    pass
        self.capture_session()
        return data if isinstance(data, dict) else {}

    def logout(self, *, clear_credentials: bool = True) -> None:
        """Try to log out server-side, then forget the session locally."""

        try:
            if self.credentials.is_logged_in:
                self._request_json(
                    "POST",
                    ACCOUNT_BASE,
                    "/Logout",
                    form_body={"invoker": INVOKER},
                )
        except XiaomangError:
            pass
        if clear_credentials:
            device_id = self.credentials.device_id
            self.credentials = Credentials(device_id=device_id)
            self.session.cookies.clear()
            self._apply_cookies()

    # ------------------------------------------------------------------
    # catalogue / ticket metadata
    # ------------------------------------------------------------------
    def get_product(self, goods_id: int | str) -> TicketProduct:
        goods_id = self._normalize_goods_id(goods_id)
        payload = self._request_json(
            "GET",
            API_BASE,
            "/goods/info/dynamic",
            params={
                "goods_id": str(goods_id),
                "jd_province": "",
                "jd_city": "",
                "area_switch": "0",
            },
        )
        data = self._data(payload, context="获取商品信息")
        if not isinstance(data, dict):
            raise XiaomangProtocolError("商品信息响应格式异常")
        return TicketProduct.from_api(data)

    def search_goods(
        self,
        keyword: str,
        *,
        page_num: int = 1,
        page_size: int = 20,
    ) -> list[dict[str, Any]]:
        keyword = (keyword or "").strip()
        if not keyword:
            return []
        payload = self._request_json(
            "POST",
            SEARCH_BASE,
            "/search/commodity",
            json_body={
                "keyword": keyword,
                "sugg": 0,
                "pageNum": page_num,
                "pageSize": page_size,
                "orderBy": "0",
                "order": "",
                "forbidCorrection": 0,
                "filter": [],
                "qsrc": "",
                "origin_filter": "",
            },
        )
        data = self._data(payload, context="搜索演出")
        if isinstance(data, dict):
            items = data.get("items")
            return [item for item in items or [] if isinstance(item, dict)]
        return []

    @staticmethod
    def _normalize_goods_id(goods_id: int | str) -> int:
        text = str(goods_id or "").strip()
        if not text.isdigit():
            raise XiaomangError("商品 ID 必须是数字")
        return int(text)

    def get_ticket_setting(self, goods_id: int | str) -> dict[str, Any]:
        self._require_login()
        payload = self._request_json(
            "GET",
            API_BASE,
            "/ticket/setting",
            params={"goods_id": self._normalize_goods_id(goods_id)},
        )
        data = self._data(payload, context="获取票务设置")
        return data if isinstance(data, dict) else {}

    def list_viewers(self, act_id: int | str, ticket_sku_id: str) -> list[dict[str, Any]]:
        self._require_login()
        payload = self._request_json(
            "GET",
            API_BASE,
            "/idcard/list",
            params={
                "act_id": act_id,
                "ticket_sku_id": ticket_sku_id,
            },
        )
        data = self._data(payload, context="获取观演人")
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict)]

    # ------------------------------------------------------------------
    # ordering
    # ------------------------------------------------------------------
    def check_order(
        self,
        goods_id: int | str,
        sku_id: int | str,
        goods_num: int = 1,
        *,
        extra_params: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._require_login()
        dysign = self._dy_sign()
        params: dict[str, Any] = {
            "goods_id": self._normalize_goods_id(goods_id),
            "sku_id": int(str(sku_id)),
            "goods_num": int(goods_num),
            "coupon_code_id": "0",
            "dysign": dysign,
        }
        if extra_params:
            params.update(extra_params)
        payload = self._request_json(
            "GET",
            API_BASE,
            "/order/goods/check",
            params=params,
        )
        data = self._data(payload, context="订单预检")
        if not isinstance(data, dict):
            raise XiaomangProtocolError("订单预检响应格式异常")
        return data

    def create_queue_order(
        self,
        payload: Mapping[str, Any],
        client_order_type: int | str = 0,
    ) -> dict[str, Any]:
        self._require_login()
        raw = self._request_json(
            "POST",
            QUEUE_BASE,
            "/order/create",
            params={"client_order_type": str(client_order_type)},
            json_body=payload,
        )
        data = self._data(raw, context="创建订单")
        return data if isinstance(data, dict) else {"data": data}

    def query_order_task(self, task_id: int | str) -> dict[str, Any]:
        payload = self._request_json(
            "GET",
            QUEUE_BASE,
            "/order/query",
            params={"task_id": task_id},
        )
        data = self._data(payload, context="查询订单队列")
        return data if isinstance(data, dict) else {"data": data}

    def cancel_order_task(self, task_id: int | str) -> dict[str, Any]:
        payload = self._request_json(
            "POST",
            QUEUE_BASE,
            "/order/cancel",
            json_body={"cancel_task_id": task_id},
        )
        data = self._data(payload, context="取消订单队列")
        return data if isinstance(data, dict) else {"data": data}

    def create_direct_order(
        self,
        payload: Mapping[str, Any],
        client_order_type: int | str = 0,
    ) -> dict[str, Any]:
        self._require_login()
        params = {
            "client_order_type": str(client_order_type),
            "dysign": self._dy_sign(),
            "masign": self._ma_sign(),
        }
        raw = self._request_json(
            "POST",
            API_BASE,
            "/order/goods/order",
            params=params,
            json_body=payload,
        )
        data = self._data(raw, context="提交订单")
        return data if isinstance(data, dict) else {"data": data}

    def parse_order(self, data: Any) -> OrderDetails:
        return parse_order_details(data)

    # ------------------------------------------------------------------
    # payment
    # ------------------------------------------------------------------
    def payment_channels(self, forder_id: str) -> list[PaymentChannel]:
        self._require_login()
        payload = self._request_json(
            "GET",
            API_BASE,
            "/payment/list",
            params={
                "forder_id": forder_id,
                "browser_type": "1",
            },
        )
        data = self._data(payload, context="获取支付方式")
        if not isinstance(data, dict):
            return []
        items = data.get("pay_list") or data.get("payList") or []
        channels: list[PaymentChannel] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            code = str(
                item.get("payCode")
                or item.get("pay_code")
                or item.get("pay_code_num")
                or ""
            )
            if not code:
                continue
            channels.append(
                PaymentChannel(
                    pay_code=code,
                    pay_name=str(
                        item.get("payName")
                        or item.get("pay_name")
                        or item.get("name")
                        or code
                    ),
                    raw=dict(item),
                )
            )
        return channels

    def payment_code(
        self,
        *,
        forder_id: str,
        order_id: str,
        pay_code: str,
        return_url: str,
        extra_fields: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._require_login()
        form: dict[str, Any] = {
            "order_id": forder_id,
            "pay_code": pay_code,
            "return_url": return_url,
            "browser_type": "1",
            "wechat_pay_type": "0",
        }
        pay_code_num = H5_PAY_CODE_NUMS.get(pay_code)
        if pay_code_num:
            form["pay_code_num"] = pay_code_num
        if extra_fields:
            form.update(extra_fields)
        payload = self._request_json(
            "POST",
            API_BASE,
            "/payment/get_code",
            params={"dysign": self._dy_sign()},
            form_body=form,
        )
        data = self._data(payload, context="获取支付码")
        return data if isinstance(data, dict) else {"data": data}

    def payment_status(self, forder_id: str) -> dict[str, Any]:
        self._require_login()
        payload = self._request_json(
            "GET",
            API_BASE,
            "/order/pay/status",
            params={"forder_id": forder_id, "stage_order_id": ""},
        )
        data = self._data(payload, context="查询支付状态")
        return data if isinstance(data, dict) else {}


__all__ = ["XiaomangClient"]
