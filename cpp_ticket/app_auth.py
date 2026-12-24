"""Native AllCPP App phone/SMS authentication observed in the Stream capture.

Captured flow:

1. Public recommendation API initialises the anonymous App cookies (including
   the long-lived device cookie).
2. `GET https://user.allcpp.cn/api/code/phone?country=86&phone=...` sends SMS.
3. `POST https://user.allcpp.cn/api/login/phone/code` with form fields
   `country`, `phone`, `phoneCode` returns `token` and sets session cookies.

No CAPTCHA or human verification is bypassed.  Errors never echo the phone
number, SMS code, token or URL query.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import requests
from requests import Response, Session

from .app_protocol import DEFAULT_APP_DEVICE, AppDeviceProfile
from .client import _message_from_text, _parse_json_response
from .constants import APP_JSON_CONTENT_TYPE, DEFAULT_HTTP_TIMEOUT, USER_BASE, WEB_BASE
from .exceptions import (
    CppApiError,
    CppAuthError,
    CppNetworkError,
    CppProtocolError,
    CppRateLimitError,
)
from .models import Credentials

_BOOTSTRAP_PATH = "/api/event/getRecommendEventMain.do"
_DEVICE_COOKIE = "JALKSJFJASKDFJKALSJDFLJSF"


class AppAuthClient:
    """Stateful native App login session; reuse it between send-code and login."""

    def __init__(
        self,
        profile: AppDeviceProfile | None = None,
        *,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
        session: Session | None = None,
    ) -> None:
        self.profile = profile or DEFAULT_APP_DEVICE
        self.timeout = timeout
        self.session = session or requests.Session()
        self._bootstrapped = False

    def _headers(self, content_type: str | None = None) -> dict[str, str]:
        headers = self.profile.headers()
        if content_type:
            headers["Content-Type"] = (
                APP_JSON_CONTENT_TYPE
                if content_type.lower().startswith("application/json")
                else content_type
            )
        return headers

    def _request(self, method: str, url: str, **kwargs: Any) -> Response:
        try:
            return self.session.request(
                method,
                url,
                headers=self._headers(kwargs.pop("content_type", None)),
                timeout=self.timeout,
                **kwargs,
            )
        except requests.exceptions.ConnectTimeout as exc:
            raise CppNetworkError("连接 AllCPP 登录服务超时，请检查网络") from exc
        except requests.exceptions.ReadTimeout as exc:
            raise CppNetworkError("AllCPP 登录服务响应超时，请稍后重试") from exc
        except requests.exceptions.RequestException as exc:
            raise CppNetworkError("连接 AllCPP 登录服务失败，请检查网络") from exc

    def bootstrap(self) -> None:
        """Obtain the anonymous native device/session cookies."""

        response = self._request(
            "GET",
            f"{WEB_BASE}{_BOOTSTRAP_PATH}",
            params={"type": 0},
        )
        if response.status_code >= 400:
            raise CppNetworkError(f"初始化原生 App 匿名会话失败（HTTP {response.status_code}）")
        names = {cookie.name for cookie in self.session.cookies}
        if _DEVICE_COOKIE not in names:
            # Some gateways might already have a device cookie without this
            # exact name; login can still work, but record the degraded state.
            self._bootstrapped = True
            return
        self._bootstrapped = True

    def _ensure_bootstrap(self) -> None:
        if not self._bootstrapped:
            self.bootstrap()

    @staticmethod
    def _normalise_phone(phone: str, country: str = "86") -> tuple[str, str]:
        phone = str(phone or "").strip()
        country = str(country or "86").strip().lstrip("+") or "86"
        if not phone:
            raise CppAuthError("请输入手机号")
        if country == "86" and not re.fullmatch(r"1\d{10}", phone):
            raise CppAuthError("请输入正确的 11 位中国大陆手机号")
        if country != "86" and not re.fullmatch(r"\d{5,15}", phone):
            raise CppAuthError("手机号格式不正确")
        return country, phone

    def check_phone(self, phone: str, country: str = "86") -> bool:
        """Return whether the phone number belongs to an existing account."""

        self._ensure_bootstrap()
        country, phone = self._normalise_phone(phone, country)
        response = self._request(
            "GET",
            f"{USER_BASE}/api/checkAccount/phone",
            params={"country": country, "phone": phone},
        )
        if response.status_code >= 400:
            raise CppApiError(_friendly_auth_error(response, "检查手机号失败，请稍后重试"))
        payload = _parse_json_response(response)
        if isinstance(payload, bool):
            return payload
        if isinstance(payload, dict):
            for key in ("result", "data", "exists"):
                if isinstance(payload.get(key), bool):
                    return bool(payload[key])
            message, _ = _auth_error_message(payload)
            if message and any(word in message for word in ("不存在", "未注册")):
                return False
        text = response.text.strip().lower()
        if text == "true":
            return True
        if text == "false":
            return False
        raise CppProtocolError("无法解析手机号检查结果")

    def send_sms_code(self, phone: str, country: str = "86") -> str:
        """Request a native App SMS code using the captured GET endpoint."""

        self._ensure_bootstrap()
        country, phone = self._normalise_phone(phone, country)
        response = self._request(
            "GET",
            f"{USER_BASE}/api/code/phone",
            params={"country": country, "phone": phone},
        )
        payload = _parse_json_response(response)
        message = ""
        if isinstance(payload, dict):
            message, _ = _auth_error_message(payload)
            failure = payload.get("success") is False or payload.get("isSuccess") is False
        else:
            failure = False
            message = _message_from_text(response.text)
        text = response.text.strip()
        if (
            response.status_code < 400
            and not failure
            and (
                "SUCCESS" in text.upper()
                or "成功" in text
                or (message and ("成功" in message or "success" in message.lower()))
            )
        ):
            return message or "验证码已发送"
        if response.status_code == 429 or any(
            word in (message or text) for word in ("频繁", "稍后再试", "请求过多")
        ):
            raise CppRateLimitError(message or "验证码发送过于频繁，请稍后再试")
        raise CppApiError(message or _friendly_auth_error(response, "验证码发送失败"))

    def login_with_code(self, phone: str, code: str, country: str = "86") -> Credentials:
        """Exchange the SMS code for native App credentials.

        Call :meth:`bootstrap` or :meth:`send_sms_code` on the same instance
        first so the session cookies from the send-code response are retained.
        """

        self._ensure_bootstrap()
        country, phone = self._normalise_phone(phone, country)
        code = str(code or "").strip()
        if not code:
            raise CppAuthError("请输入短信验证码")
        response = self._request(
            "POST",
            f"{USER_BASE}/api/login/phone/code",
            data={"country": country, "phone": phone, "phoneCode": code},
            content_type="application/x-www-form-urlencoded",
        )
        payload = _parse_json_response(response)
        if not isinstance(payload, dict):
            raise CppAuthError(_friendly_auth_error(response, "短信登录失败，请检查验证码"))
        failure = payload.get("success") is False or payload.get("isSuccess") is False
        message, code_value = _auth_error_message(payload)
        if response.status_code >= 400 or failure:
            raise CppAuthError(message or "短信验证码错误或已过期，请重新获取")
        token = str(payload.get("token") or "")
        if not token:
            raise CppAuthError(message or "登录接口没有返回 token，请稍后重试")
        if len(token) >= 2 and token.startswith('"') and token.endswith('"'):
            cookie_token = token
        else:
            cookie_token = json.dumps(token, ensure_ascii=False)
        cookies = self._session_cookies()
        cookies["token"] = cookie_token
        return Credentials(
            token=cookie_token,
            cookies=cookies,
            updated_at=time.time(),
            verified=False,
        )

    def _session_cookies(self) -> dict[str, str]:
        """Flatten session cookies, preferring shared/www values the App uses."""

        def priority(cookie: requests.cookies.Cookie) -> tuple[int, int]:
            domain = str(cookie.domain or "")
            if domain == ".allcpp.cn":
                return (0, 0)
            if domain == "www.allcpp.cn":
                return (1, 0)
            if domain == "user.allcpp.cn":
                return (2, 0)
            return (3, 0)

        cookies: dict[str, str] = {}
        jar = list(self.session.cookies)
        for _index, cookie in sorted(enumerate(jar), key=lambda pair: (priority(pair[1]), pair[0])):
            name = str(cookie.name or "")
            value = cookie.value
            if not name or value is None or name in cookies:
                continue
            cookies[name] = str(value)
        return cookies

    def close(self) -> None:
        try:
            self.session.close()
        except Exception:
            pass

    def __enter__(self) -> AppAuthClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"AppAuthClient(app_version={self.profile.app_version!r}, bootstrapped={self._bootstrapped!r})"


def _auth_error_message(payload: Any) -> tuple[str, Any]:
    if not isinstance(payload, dict):
        return "", None
    code = payload.get("code", payload.get("errorCode"))
    message = payload.get("message") or payload.get("msg") or ""
    failure = payload.get("success") is False or payload.get("isSuccess") is False
    has_code = code not in (None, 0, "0", 200, "200")
    if not message and (failure or has_code):
        message = payload.get("description") or ""
    return str(message or ""), code


def _friendly_auth_error(response: Response, fallback: str) -> str:
    payload = _parse_json_response(response)
    if isinstance(payload, dict):
        message, _ = _auth_error_message(payload)
        if message:
            return message
    message = _message_from_text(response.text)
    return message or fallback


__all__ = ["AppAuthClient"]
