from __future__ import annotations

import re
from typing import Any

import pytest
import requests

from cpp_ticket.app_client import AppCppClient
from cpp_ticket.app_protocol import AppDeviceProfile
from cpp_ticket.app_signing import SignedAppRequest, sign_app_ticket
from cpp_ticket.constants import APP_ORDER_PATH
from cpp_ticket.exceptions import (
    CppApiError,
    CppChallengeError,
    CppLimitError,
    CppNetworkError,
    CppNotStartedError,
    CppProtocolError,
    CppRateLimitError,
    CppSoldOutError,
)
from cpp_ticket.models import Credentials, TicketType

from .conftest import FakeSession, make_response, ticket_payload


def app_credentials() -> Credentials:
    quoted_token = '"tok+with/slash=and quotes"'
    return Credentials(
        token=quoted_token,
        cookies={
            "token": quoted_token,
            "JSESSIONID": "sid-32",
            "JALKSJFJASKDFJKALSJDFLJSF": "device-cookie",
            "acw_tc": "gateway-cookie",
        },
        user_id=42,
        account_status=1,
        verified=True,
    )


def app_ticket() -> TicketType:
    return TicketType.from_api(ticket_payload()["ticketTypeList"][0])


def test_native_app_get_event_uses_captured_headers_and_route():
    payload = {
        "isSuccess": True,
        "result": {
            "eventMainId": 7454,
            "eventName": "COMICUP 33",
            "enterAddress": "国家会展中心（上海）",
            "enterTime": 1798214400000,
            "picUrl": "https://imagecdn3.allcpp.cn/upload/demo.jpg",
        },
    }
    fake = FakeSession([make_response(payload)])
    client = AppCppClient(app_credentials(), session=fake)

    event = client.get_event(7454)

    assert event.id == 7454
    assert event.name == "COMICUP 33"
    call = fake.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "https://www.allcpp.cn/api/event/getEventMainDetail.do"
    assert call["params"] == {"eventmainid": 7454}
    headers = call["headers"]
    assert headers["appHeader"] == "mobile"
    assert headers["appVersion"] == "3.27.8"
    assert headers["equipmentType"] == "0"
    assert headers["deviceSpec"] == "iOS"
    assert headers["mobileSource"] == "iOS"
    assert "CPP/3.27.8" in headers["User-Agent"]
    assert "Origin" not in headers
    assert "Referer" not in headers
    assert "ErrorWrap" not in headers
    assert "Content-Type" not in headers
    assert call["cookies"]["token"] == app_credentials().token
    assert call["cookies"]["JALKSJFJASKDFJKALSJDFLJSF"] == "device-cookie"


def test_native_app_profile_from_har_mapping_overrides_defaults():
    profile = AppDeviceProfile.from_mapping(
        {
            "appVersion": "3.99.1",
            "deviceVersion": "29.1",
            "deviceSpec": "iPhone",
            "mobileSource": "iOS",
            "equipmentType": "1",
            "appHeader": "mobile-ios",
            "userAgent": "CPP/3.99.1 (iPhone; iOS 29.1; Scale/3.00)",
        }
    )
    assert profile.app_version == "3.99.1"
    assert profile.headers()["appVersion"] == "3.99.1"
    assert profile.headers()["User-Agent"].startswith("CPP/3.99.1")


def test_native_app_ticket_list_reuses_app_headers():
    fake = FakeSession([make_response(ticket_payload())])
    client = AppCppClient(app_credentials(), session=fake)
    data = client.get_ticket_data(7454)

    assert data.find(6525) is not None
    call = fake.calls[0]
    assert call["url"].endswith("/allcpp/ticket/getTicketTypeList.do")
    assert call["params"] == {"eventMainId": 7454}
    assert call["headers"]["appHeader"] == "mobile"
    assert "ErrorWrap" not in call["headers"]
    assert call["cookies"]["token"] == app_credentials().token


def test_native_app_purchase_posts_signed_json_to_ali_endpoint(monkeypatch):
    signed = SignedAppRequest(
        nonce="WXYZ2",
        timestamp=1798113600123,
        signature=sign_app_ticket(6525, 1798113600123, "WXYZ2"),
    )
    monkeypatch.setattr(
        "cpp_ticket.app_client.sign_app_ticket_now",
        lambda _ticket, timestamp_ms=None: signed,
    )
    fake = FakeSession(
        [
            make_response(
                {
                    "isSuccess": True,
                    "message": "success",
                    "result": {
                        "orderInfo": "alipay_sdk=PRIVATE_PAYMENT_PAYLOAD&sign=secret",
                        "orderId": "987654321",
                    },
                }
            )
        ]
    )
    client = AppCppClient(app_credentials(), session=fake)

    receipt = client.purchase(
        app_ticket(),
        event_id=7454,
        count=1,
        purchaser_ids=[100011],
        channel="alipay",
    )

    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "https://www.allcpp.cn" + APP_ORDER_PATH
    assert call["params"] is None
    assert call["headers"]["Content-Type"] == "application/json"
    assert call["headers"]["appHeader"] == "mobile"
    assert "Origin" not in call["headers"]
    assert "ErrorWrap" not in call["headers"]
    assert call["cookies"]["JSESSIONID"] == "sid-32"
    payload = call["json"]
    assert set(payload) == {
        "timeStamp",
        "nonce",
        "sign",
        "ticketTypeId",
        "count",
        "purchaserIds",
    }
    assert payload == {
        "timeStamp": "1798113600123",
        "nonce": "WXYZ2",
        "sign": signed.signature,
        "ticketTypeId": "6525",
        "count": 1,
        "purchaserIds": "100011",
    }
    assert isinstance(payload["timeStamp"], str)
    assert isinstance(payload["count"], int)
    assert receipt.channel == "alipay"
    assert receipt.order_id == 987654321
    assert receipt.pay_payload.startswith("alipay_sdk=")
    assert receipt.pay_url == ""
    assert receipt.pay_html == ""
    assert "PRIVATE_PAYMENT_PAYLOAD" not in repr(receipt)


def test_native_app_purchase_generates_fresh_ms_timestamp_and_short_nonce():
    fake = FakeSession([make_response({"isSuccess": True, "result": {"orderInfo": "order-info"}})])
    client = AppCppClient(app_credentials(), session=fake)
    client.purchase(app_ticket(), event_id=7454, count=1, purchaser_ids=[])
    payload = fake.calls[0]["json"]
    before = int(payload["timeStamp"])
    assert before > 1_700_000_000_000
    assert re.fullmatch(r"[ABCDEFGHJKMNPQRSTWXYZ]{5}", payload["nonce"])
    assert payload["purchaserIds"] == ""
    assert payload["sign"] == sign_app_ticket(6525, before, payload["nonce"])


def test_native_app_purchase_accepts_success_without_order_info_as_non_retryable():
    fake = FakeSession([make_response({"isSuccess": True, "result": {}})])
    client = AppCppClient(app_credentials(), session=fake)
    receipt = client.purchase(app_ticket(), event_id=7454, count=1)
    assert receipt.channel == "alipay"
    assert receipt.pay_payload == ""
    assert receipt.order_id == 0


def test_native_app_purchase_signs_with_calibrated_client_clock():
    fake = FakeSession([make_response({"isSuccess": True, "result": {"orderInfo": "ok"}})])
    client = AppCppClient(app_credentials(), session=fake)
    client.now = lambda: 1798113600.1239  # type: ignore[method-assign]
    client.purchase(app_ticket(), event_id=7454, count=1)
    payload = fake.calls[0]["json"]
    assert payload["timeStamp"] == "1798113600123"
    assert payload["sign"] == sign_app_ticket(6525, 1798113600123, payload["nonce"])


@pytest.mark.parametrize(
    ("message", "exception"),
    [
        ("库存不足，请选择其他票档", CppSoldOutError),
        ("开票时间未到", CppNotStartedError),
        ("请求过于频繁", CppRateLimitError),
        ("通道拥挤，请稍后再试", CppRateLimitError),
        ("该账号已购买，达到限购上限", CppLimitError),
        ("请勿重复提交", CppLimitError),
        ("请完成人机校验", CppChallengeError),
        ("当前渠道暂不支持下单", CppApiError),
    ],
)
def test_native_app_purchase_classifies_explicit_server_rejections(message, exception):
    fake = FakeSession([make_response({"isSuccess": False, "message": message})])
    client = AppCppClient(app_credentials(), session=fake)
    with pytest.raises(exception, match=re.escape(message)):
        client.purchase(app_ticket(), event_id=7454, count=1)
    assert len(fake.calls) == 1


def test_native_app_http_403_crowded_backs_off_instead_of_auth_stop():
    fake = FakeSession([make_response({"isSuccess": False, "message": "通道拥挤"}, status=403)])
    client = AppCppClient(app_credentials(), session=fake)
    with pytest.raises(CppRateLimitError, match="通道拥挤"):
        client.purchase(app_ticket(), event_id=7454, count=1)


def test_native_app_http_500_is_uncertain_and_not_retried():
    fake = FakeSession([make_response({"isSuccess": False, "message": "系统繁忙"}, status=500)])
    client = AppCppClient(app_credentials(), session=fake)
    with pytest.raises(CppNetworkError) as exc_info:
        client.purchase(app_ticket(), event_id=7454, count=1)
    assert exc_info.value.uncertain is True
    assert len(fake.calls) == 1


def test_native_app_read_timeout_is_uncertain():
    class TimeoutSession:
        def request(self, *_args: Any, **_kwargs: Any):
            raise requests.exceptions.ReadTimeout("timed out")

        def close(self):
            return None

    client = AppCppClient(app_credentials(), session=TimeoutSession())
    with pytest.raises(CppNetworkError) as exc_info:
        client.purchase(app_ticket(), event_id=7454, count=1)
    assert exc_info.value.uncertain is True


def test_native_app_success_flag_without_result_still_stops_as_success():
    fake = FakeSession([make_response({"isSuccess": True, "result": None})])
    client = AppCppClient(app_credentials(), session=fake)
    receipt = client.purchase(app_ticket(), event_id=7454, count=1)
    assert receipt.channel == "alipay"
    assert len(fake.calls) == 1


def test_native_app_ambiguous_payload_is_uncertain_not_retried():
    fake = FakeSession([make_response({"message": "success"})])
    client = AppCppClient(app_credentials(), session=fake)
    with pytest.raises(CppProtocolError) as exc_info:
        client.purchase(app_ticket(), event_id=7454, count=1)
    assert exc_info.value.uncertain is True
    assert len(fake.calls) == 1


def test_native_app_rejects_wechat_before_any_network_call():
    fake = FakeSession([])
    client = AppCppClient(app_credentials(), session=fake)
    with pytest.raises(CppApiError, match="仅支持支付宝"):
        client.purchase(app_ticket(), event_id=7454, count=1, channel="wechat")
    assert fake.calls == []


def test_native_app_status_uses_native_headers_and_quoted_cookie():
    fake = FakeSession([make_response({"id": 42, "nickname": "测试用户", "accountStatus": 1})])
    client = AppCppClient(app_credentials(), session=fake)
    credentials = client.sync_user()
    assert credentials.user_id == 42
    assert credentials.account_status == 1
    call = fake.calls[0]
    assert call["url"] == "https://user.allcpp.cn/rest/my"
    assert call["headers"]["appVersion"] == "3.27.8"
    assert call["cookies"]["token"] == app_credentials().token
