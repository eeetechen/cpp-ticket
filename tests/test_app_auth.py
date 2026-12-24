from __future__ import annotations

import pytest
import requests

from cpp_ticket.app_auth import AppAuthClient
from cpp_ticket.app_client import AppCppClient
from cpp_ticket.exceptions import (
    CppApiError,
    CppAuthError,
    CppNetworkError,
    CppRateLimitError,
)

from .conftest import FakeSession, make_response


def _session_with_device_cookie(responses):
    session = FakeSession(responses)
    session.cookies.set(
        "JALKSJFJASKDFJKALSJDFLJSF",
        "device-value",
        domain=".allcpp.cn",
        path="/",
    )
    return session


def test_bootstrap_initialises_anonymous_native_session():
    fake = _session_with_device_cookie([make_response({"result": {}})])
    auth = AppAuthClient(session=fake)
    auth.bootstrap()
    call = fake.calls[0]
    assert call["url"] == "https://www.allcpp.cn/api/event/getRecommendEventMain.do"
    assert call["params"] == {"type": 0}
    assert call["headers"]["appHeader"] == "mobile"
    assert call["headers"]["appVersion"] == "3.27.8"
    assert "Origin" not in call["headers"]
    assert auth._session_cookies()["JALKSJFJASKDFJKALSJDFLJSF"] == "device-value"


def test_send_sms_uses_captured_native_get_endpoint_without_web_sms_sign():
    fake = _session_with_device_cookie(
        [
            make_response({"result": {}}),
            make_response(True),
            make_response(text="SUCCESS:提交成功！", content_type="text/plain;charset=UTF-8"),
        ]
    )
    auth = AppAuthClient(session=fake)
    auth.bootstrap()
    assert auth.check_phone("13800000000") is True
    message = auth.send_sms_code("13800000000")
    assert "成功" in message
    sms_call = fake.calls[-1]
    assert sms_call["method"] == "GET"
    assert sms_call["url"] == "https://user.allcpp.cn/api/code/phone"
    assert sms_call["params"] == {"country": "86", "phone": "13800000000"}
    assert "sign" not in sms_call["params"]
    assert sms_call["headers"]["appHeader"] == "mobile"
    assert "ErrorWrap" not in sms_call["headers"]
    check_call = fake.calls[1]
    assert check_call["url"] == "https://user.allcpp.cn/api/checkAccount/phone"
    assert check_call["params"] == {"country": "86", "phone": "13800000000"}


def test_check_phone_reports_unregistered_number_without_sending_sms():
    fake = _session_with_device_cookie([make_response({"result": {}}), make_response(False)])
    auth = AppAuthClient(session=fake)
    auth.bootstrap()
    assert auth.check_phone("13800000000") is False
    assert len(fake.calls) == 2


def test_login_posts_form_fields_and_returns_quoted_app_token_cookie():
    fake = _session_with_device_cookie(
        [
            make_response({"result": {}}),
            make_response({"token": "abc+def/ghi==", "success": True}),
        ]
    )
    fake.cookies.set("JSESSIONID", "www-sid", domain="www.allcpp.cn", path="/")
    fake.cookies.set("JSESSIONID", "user-sid", domain="user.allcpp.cn", path="/")
    fake.cookies.set("acw_tc", "gateway", domain="www.allcpp.cn", path="/")
    auth = AppAuthClient(session=fake)
    auth.bootstrap()
    credentials = auth.login_with_code("13800000000", "123456")
    login_call = fake.calls[-1]
    assert login_call["method"] == "POST"
    assert login_call["url"] == "https://user.allcpp.cn/api/login/phone/code"
    assert login_call.get("params") is None
    assert login_call["data"] == {"country": "86", "phone": "13800000000", "phoneCode": "123456"}
    assert login_call["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
    assert login_call["timeout"] == 12.0
    assert credentials.token == '"abc+def/ghi=="'
    assert credentials.cookies["token"] == '"abc+def/ghi=="'
    assert credentials.cookies["JSESSIONID"] == "www-sid"
    assert credentials.cookies["JALKSJFJASKDFJKALSJDFLJSF"] == "device-value"
    assert "abc+def" not in repr(credentials)


def test_new_credentials_work_with_app_client_sync_user():
    auth_fake = _session_with_device_cookie(
        [
            make_response({"result": {}}),
            make_response({"token": "fresh+token/==", "success": True}),
        ]
    )
    auth_fake.cookies.set("JSESSIONID", "www-sid", domain="www.allcpp.cn", path="/")
    auth = AppAuthClient(session=auth_fake)
    auth.bootstrap()
    credentials = auth.login_with_code("13800000000", "123456")

    app_fake = FakeSession([make_response({"id": 42, "nickname": "测试用户", "accountStatus": 1})])
    client = AppCppClient(credentials, profile=auth.profile, session=app_fake)
    verified = client.sync_user()
    assert verified.user_id == 42
    call = app_fake.calls[0]
    assert call["cookies"]["token"] == credentials.token
    assert call["cookies"]["JALKSJFJASKDFJKALSJDFLJSF"] == "device-value"
    assert call["headers"]["appVersion"] == "3.27.8"


def test_native_auth_rejects_bad_phone_before_network():
    fake = _session_with_device_cookie([make_response({"result": {}})])
    auth = AppAuthClient(session=fake)
    auth.bootstrap()
    with pytest.raises(CppAuthError, match="11 位"):
        auth.send_sms_code("123")
    assert len(fake.calls) == 1


def test_native_auth_wrong_code_raises_without_leaking_phone_or_code():
    fake = _session_with_device_cookie(
        [
            make_response({"result": {}}),
            make_response({"success": False, "message": "验证码不正确", "code": 500}, status=200),
        ]
    )
    auth = AppAuthClient(session=fake)
    auth.bootstrap()
    with pytest.raises(CppAuthError) as exc_info:
        auth.login_with_code("13812345678", "654321")
    text = str(exc_info.value)
    assert "验证码" in text
    assert "13812345678" not in text and "654321" not in text


def test_native_auth_rate_limit_and_network_errors_are_safe(monkeypatch):
    fake = _session_with_device_cookie(
        [
            make_response({"result": {}}),
            make_response({"message": "请求过于频繁，请稍后再试"}, status=429),
        ]
    )
    auth = AppAuthClient(session=fake)
    auth.bootstrap()
    with pytest.raises(CppRateLimitError):
        auth.send_sms_code("13812345678")

    class TimeoutSession:
        cookies = fake.cookies

        def request(self, *_args, **_kwargs):
            raise requests.exceptions.ReadTimeout(
                "https://user.allcpp.cn/api/code/phone?phone=13812345678"
            )

        def close(self):
            return None

    network = AppAuthClient(session=TimeoutSession())
    with pytest.raises(CppNetworkError) as exc_info:
        network.send_sms_code("13812345678")
    assert "13812345678" not in str(exc_info.value)


def test_native_auth_sms_server_failure_does_not_echo_phone():
    fake = _session_with_device_cookie(
        [
            make_response({"result": {}}),
            make_response({"success": False, "message": "系统繁忙"}, status=500),
        ]
    )
    auth = AppAuthClient(session=fake)
    auth.bootstrap()
    with pytest.raises(CppApiError) as exc_info:
        auth.send_sms_code("13812345678")
    assert "13812345678" not in str(exc_info.value)


def test_login_does_not_double_quote_already_quoted_token():
    fake = _session_with_device_cookie(
        [
            make_response({"result": {}}),
            make_response({"token": '"already+quoted=="', "success": True}),
        ]
    )
    auth = AppAuthClient(session=fake)
    auth.bootstrap()
    credentials = auth.login_with_code("13800000000", "123456")
    assert credentials.token == '"already+quoted=="'
    assert credentials.cookies["token"] == '"already+quoted=="'
