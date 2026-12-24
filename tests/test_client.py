from __future__ import annotations

import struct

import pytest

import cpp_ticket.client as client_module
from cpp_ticket.client import CppClient
from cpp_ticket.exceptions import (
    CppApiError,
    CppAuthError,
    CppChallengeError,
    CppNetworkError,
    CppSoldOutError,
)
from cpp_ticket.models import Credentials, TicketType
from cpp_ticket.signing import sign_ticket, sms_sign

from .conftest import FakeSession, make_response, ticket_payload

EVENT_PAYLOAD = {
    "id": 7454,
    "name": "COMICUP 33",
    "typeName": "综合同人展",
    "cityName": "上海",
    "areaName": "青浦",
    "enterAddress": "国家会展中心（上海）",
    "enterTime": 1798214400000,
    "endTime": 1798300800000,
    "description": "<p>展会的正常介绍内容，不是错误。</p>",
    "logoPic": {"picUrl": "/2026/12/test.jpg"},
}

PURCHASE_OK = {
    "isSuccess": True,
    "result": {"orderid": 123456, "code": "weixin://wxpay/bizpayurl?pr=test"},
}

USER_PAYLOAD = {
    "id": 42,
    "nickname": "测试用户",
    "account": "13800000000",
    "accountStatus": 1,
}


def logged_in_credentials() -> Credentials:
    return Credentials(
        token="tok",
        account="13800000000",
        cookies={"token": "tok", "JSESSIONID": "sid"},
        user_id=42,
        account_status=1,
        verified=True,
    )


def test_password_login_captures_cookies_and_user(monkeypatch):
    login = make_response(
        {"token": "tok", "account": "13800000000", "nickname": "测试用户"},
        cookies={"token": "tok", "JSESSIONID": "sid"},
    )
    me = make_response(USER_PAYLOAD)
    fake = FakeSession([login, me])
    monkeypatch.setattr(client_module, "Session", lambda *_args, **_kwargs: fake)

    client = CppClient()
    credentials = client.login("13800000000", "secret")

    assert credentials.token == "tok"
    assert credentials.cookies["JSESSIONID"] == "sid"
    assert credentials.cookies["token"] == "tok"
    assert credentials.user_id == 42
    assert credentials.account_status == 1
    assert credentials.verified is True
    call = fake.calls[0]
    assert call["url"].endswith("/api/login/normal")
    assert call["data"]["account"] == "13800000000"
    assert call["data"]["phoneAccountBindToken"] == ""
    assert fake.calls[1]["url"].endswith("/rest/my")


def test_password_login_error(monkeypatch):
    failure = make_response(
        {
            "code": -998,
            "description": "账号不存在,或者密码错误",
            "message": "账号不存在,或者密码错误",
            "success": False,
        },
        status=500,
    )
    fake = FakeSession([failure])
    monkeypatch.setattr(client_module, "Session", lambda *_args, **_kwargs: fake)
    client = CppClient()
    with pytest.raises(CppApiError, match="账号不存在"):
        client.login("bad", "bad")


def test_send_sms_uses_signed_web_endpoint():
    fake = FakeSession(
        [make_response(text="SUCCESS:提交成功！", content_type="text/plain;charset=UTF-8")]
    )
    client = CppClient(session=fake)
    message = client.send_sms_code("13800000000")
    assert "SUCCESS" in message
    call = fake.calls[0]
    assert call["url"].endswith("/api/code/phone/web")
    assert call["params"]["phone"] == "13800000000"
    assert call["params"]["sign"] == sms_sign("13800000000")


def test_send_sms_rejects_obviously_invalid_mainland_phone():
    fake = FakeSession([])
    client = CppClient(session=fake)
    with pytest.raises(CppAuthError, match="11 位"):
        client.send_sms_code("1")
    assert fake.calls == []


def test_get_event_does_not_treat_description_as_error():
    fake = FakeSession([make_response(EVENT_PAYLOAD)])
    client = CppClient(session=fake)
    event = client.get_event(7454)
    assert event.id == 7454
    assert event.name == "COMICUP 33"
    assert event.place == "上海 · 青浦 · 国家会展中心（上海）"


def test_get_ticket_data_parses_ticket_types():
    fake = FakeSession([make_response(ticket_payload())])
    client = CppClient(logged_in_credentials(), session=fake)
    data = client.get_ticket_data(7454)
    assert data.event.id == 7454
    assert len(data.tickets) == 2
    first = data.find(6525)
    assert first is not None
    assert first.name == "DAY1 普通票"
    assert first.sale_start_text == "2026-12-23 18:00:00"
    assert first.realname_auth is True


def test_get_purchasers_returns_masked_models():
    payload = [
        {"id": 1, "realname": "张三", "idcard": "310101199001011234", "mobile": "13800000000"},
        {"id": 2, "realname": "李四", "idcard": "310101199202021234", "mobile": "13900000000"},
    ]
    fake = FakeSession([make_response(payload)])
    client = CppClient(logged_in_credentials(), session=fake)
    purchasers = client.get_purchasers()
    assert [item.id for item in purchasers] == [1, 2]
    assert "138****0000" in purchasers[0].label


def test_wechat_purchase_signs_request():
    fake = FakeSession([make_response(PURCHASE_OK)])
    client = CppClient(logged_in_credentials(), session=fake)
    ticket = TicketType.from_api(ticket_payload()["ticketTypeList"][0])
    receipt = client.purchase(
        ticket,
        event_id=7454,
        count=2,
        purchaser_ids=[11, 12],
        channel="wechat",
    )
    assert receipt.order_id == 123456
    assert receipt.order_code.startswith("weixin://")
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/allcpp/ticket/buyTicketWeixin.do")
    params = call["params"]
    assert params["ticketTypeId"] == 6525
    assert params["count"] == 2
    assert params["payType"] == 1
    assert params["purchaserIds"] == "11,12"
    assert "ticketInfo" not in params
    assert params["sign"] == sign_ticket(6525, params["timeStamp"], params["nonce"])
    assert call["cookies"]["JSESSIONID"] == "sid"
    assert call["cookies"]["token"] == "tok"


def test_wechat_purchase_parses_h5_payment_url():
    fake = FakeSession(
        [
            make_response(
                {
                    "isSuccess": True,
                    "result": {
                        "orderid": 321,
                        "mweburl": "https://pay.example/wechat?token=abc",
                    },
                }
            )
        ]
    )
    client = CppClient(logged_in_credentials(), session=fake)
    ticket = TicketType.from_api(ticket_payload()["ticketTypeList"][0])
    receipt = client.purchase(
        ticket,
        event_id=7454,
        count=1,
        purchaser_ids=[11],
        channel="wechat",
    )
    assert receipt.order_id == 321
    assert receipt.pay_url.startswith("https://pay.example/wechat?token=abc")
    assert "redirect_url=" in receipt.pay_url


def test_alipay_purchase_uses_wap_endpoint_and_url():
    fake = FakeSession(
        [
            make_response(
                {
                    "isSuccess": True,
                    "result": {
                        "orderid": 99,
                        "body": "https://alipay.example/wap/pay?order=99",
                    },
                }
            )
        ]
    )
    client = CppClient(logged_in_credentials(), session=fake)
    ticket = TicketType.from_api(ticket_payload()["ticketTypeList"][0])
    receipt = client.purchase(
        ticket,
        event_id=7454,
        count=2,
        purchaser_ids=[],
        channel="alipay",
    )
    assert receipt.order_id == 99
    assert receipt.pay_url == "https://alipay.example/wap/pay?order=99"
    call = fake.calls[0]
    assert call["url"].endswith("/allcpp/ticket/buyTicketAliWapPay.do")
    assert "ticketInfo" not in call["params"]
    assert "payType" not in call["params"]


def test_purchase_sold_out_is_explicit_and_safe():
    fake = FakeSession([make_response({"isSuccess": False, "message": "库存不足，请选择其他票档"})])
    client = CppClient(logged_in_credentials(), session=fake)
    ticket = TicketType.from_api(ticket_payload()["ticketTypeList"][0])
    with pytest.raises(CppSoldOutError):
        client.purchase(ticket, event_id=7454, count=1, channel="wechat")


def test_purchase_challenge_is_not_retried_by_client():
    fake = FakeSession([make_response({"isSuccess": False, "message": "请完成人机校验"})])
    client = CppClient(logged_in_credentials(), session=fake)
    ticket = TicketType.from_api(ticket_payload()["ticketTypeList"][0])
    with pytest.raises(CppChallengeError):
        client.purchase(ticket, event_id=7454, count=1, channel="wechat")


def test_purchase_redirect_to_login_raises_auth_error():
    html = "<!DOCTYPE html><html><title>无差别同人站</title></html>"
    response = make_response(
        text=html,
        content_type="text/html;charset=utf-8",
        url="https://cp.allcpp.cn/#/login/main?return_url=abc",
    )
    fake = FakeSession([response])
    client = CppClient(logged_in_credentials(), session=fake)
    ticket = TicketType.from_api(ticket_payload()["ticketTypeList"][0])
    with pytest.raises(CppAuthError):
        client.purchase(ticket, event_id=7454, count=1, channel="wechat")


def test_purchase_http_500_is_uncertain():
    response = make_response(
        {"isSuccess": False, "message": "系统繁忙"},
        status=500,
    )
    fake = FakeSession([response])
    client = CppClient(logged_in_credentials(), session=fake)
    ticket = TicketType.from_api(ticket_payload()["ticketTypeList"][0])
    with pytest.raises(CppNetworkError) as exc_info:
        client.purchase(ticket, event_id=7454, count=1, channel="wechat")
    assert exc_info.value.uncertain is True


def test_verify_cookies_checks_rest_my():
    me = make_response(USER_PAYLOAD)
    fake = FakeSession([me])
    client = CppClient(session=fake)
    credentials = client.verify_cookies({"token": "tok", "JSESSIONID": "sid"})
    assert credentials.user_id == 42
    assert credentials.token == "tok"

    call = fake.calls[0]
    assert call["url"].endswith("/rest/my")
    assert call["cookies"]["token"] == "tok"


def test_get_event_bad_payload_raises():
    fake = FakeSession([make_response({})])
    client = CppClient(session=fake)
    with pytest.raises(CppApiError, match="未找到"):
        client.get_event(1)


def test_ntp_offset_parses_transmit_timestamp():
    seconds = 1700000000
    fraction = int(0.5 * 2**32)
    packet = struct.pack(
        "!12I",
        (4 << 24) | (1 << 16),
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        seconds + 2208988800,
        fraction,
    )
    offset = CppClient._ntp_offset(packet, 1700000000.0, 1700000001.0)
    assert offset == pytest.approx(0.0, abs=1e-6)


def test_ntp_offset_rejects_invalid_server_response():
    packet = struct.pack("!12I", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    with pytest.raises(client_module.CppProtocolError):
        CppClient._ntp_offset(packet, 0.0, 1.0)


def test_sync_time_falls_back_when_ntp_unavailable(monkeypatch):
    class BrokenSocket:
        def settimeout(self, _timeout):
            return None

        def sendto(self, _data, _address):
            raise OSError("udp blocked")

        def close(self):
            return None

    monkeypatch.setattr(client_module.socket, "socket", lambda *_args, **_kwargs: BrokenSocket())
    client = CppClient()
    assert client.sync_time(timeout=0.01) in {"local", "http"}


def test_pay_again_uses_existing_order_endpoint():
    fake = FakeSession(
        [
            make_response(
                {
                    "isSuccess": True,
                    "result": {"code": "weixin://wxpay/bizpayurl?pr=again"},
                }
            )
        ]
    )
    client = CppClient(logged_in_credentials(), session=fake)
    receipt = client.pay_again(
        88,
        event_id=7454,
        count=1,
        ticket_price=10800,
        channel="wechat",
    )
    assert receipt.order_id == 88
    assert receipt.order_code.startswith("weixin://")
    call = fake.calls[0]
    assert call["url"].endswith("/allcpp/ticket/buyTicketForOrder.do")
    assert call["params"]["orderid"] == 88
    assert call["params"]["ticketInfo"] == "7454,1,10800"
    assert call["params"]["paytype"] == 1
