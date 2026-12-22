from __future__ import annotations

from urllib.parse import urlparse

from xiaomang import crypto
from xiaomang.client import XiaomangClient
from xiaomang.models import Credentials


class DummyResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.text = str(payload)

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.handlers = {}

    def request(self, method, url, **kwargs):
        path = urlparse(url).path
        self.calls.append({"method": method, "path": path, **kwargs})
        handler = self.handlers.get(path)
        if callable(handler):
            return handler(method, url, kwargs)
        if isinstance(handler, dict):
            return DummyResponse(handler)
        return DummyResponse({"code": 200, "msg": "操作成功", "data": {}})


def _loaded_client() -> tuple[XiaomangClient, FakeSession]:
    client = XiaomangClient(
        Credentials(
            device_id="device-id",
            ticket="ticket-value",
            uuid="user-uuid",
            version="",
        )
    )
    fake = FakeSession()
    client.session.request = fake.request  # type: ignore[method-assign]
    return client, fake


def test_login_flow_and_signed_request():
    client = XiaomangClient(Credentials(device_id="device-id"))
    fake = FakeSession()
    client.session.request = fake.request  # type: ignore[method-assign]
    fake.handlers.update(
        {
            "/MobileCodeLogin": {
                "code": 200,
                "msg": "操作成功",
                "data": {
                    "ticket": "new-ticket",
                    "uuid": "new-uuid",
                    "relate_mobile": True,
                },
            },
            "/GetUserInfo": {
                "code": 200,
                "msg": "操作成功",
                "data": {"nickname": "测试用户", "uuid": "new-uuid"},
            },
            "/user/home/info": {
                "code": 200,
                "msg": "操作成功",
                "data": {
                    "unixtime": 1797924800,
                    "version": "",
                    "version_ma_big": "2xiaomang",
                    "version_ma_si": "xm",
                },
            },
        }
    )

    credentials = client.login_with_code("13800138000", "123456", "86")
    assert credentials.is_logged_in
    assert credentials.ticket == "new-ticket"
    assert credentials.uuid == "new-uuid"
    assert credentials.nickname == "测试用户"
    assert credentials.phone == "13800138000"

    login_call = next(c for c in fake.calls if c["path"] == "/MobileCodeLogin")
    assert login_call["method"] == "POST"
    assert login_call["json"] is None
    assert login_call["data"] is None
    params = login_call["params"]
    assert params["mobile"] == crypto.aes_ecb_encrypt_base64("13800138000")
    assert params["mobilecode"] == crypto.aes_ecb_encrypt_base64("123456")
    assert params["smscode"] == "86"
    assert params["invoker"] == "mecom"
    assert params["app_key"] == "xmweb"
    # The signature is computed over all parameters except itself.
    signed = {k: v for k, v in params.items() if k != "xm_dig_v1"}
    assert params["xm_dig_v1"] == crypto.xm_dig_v1(signed)


def test_sms_code_request():
    client = XiaomangClient(Credentials(device_id="device-id"))
    fake = FakeSession()
    client.session.request = fake.request  # type: ignore[method-assign]
    fake.handlers["/v3/GetMobileCode"] = {"code": 200, "data": {}}
    client.send_sms_code("13800138000", "86")
    call = fake.calls[0]
    assert call["method"] == "GET"
    assert call["path"] == "/v3/GetMobileCode"
    params = call["params"]
    assert params["invoker"] == "mecom"
    assert params["mobile"] == crypto.aes_ecb_encrypt_base64("13800138000")
    assert params["operation"] == "mobilecodelogin"
    assert params["smscode"] == "86"
    assert params["sign"] == crypto.sms_sign("13800138000")
    assert params["xmencrypt"] == "1"


def test_queue_order_is_sent_once_with_signed_json_body():
    client, fake = _loaded_client()
    fake.handlers["/order/create"] = {
        "code": 200,
        "msg": "操作成功",
        "data": {"order_status": 0, "order_result": {"code": 200, "data": {}}},
    }
    payload = {
        "goods_id": 279306,
        "sku_id": 1782927,
        "goods_num": 1,
        "contact_no": "13800138000",
    }
    result = client.create_queue_order(payload, "0")
    assert result["order_status"] == 0
    calls = [c for c in fake.calls if c["path"] == "/order/create"]
    assert len(calls) == 1
    call = calls[0]
    assert call["method"] == "POST"
    assert call["params"]["client_order_type"] == "0"
    assert call["params"]["app_key"] == "xmweb"
    assert call["json"]["goods_id"] == 279306
    # The H5 client spreads its common/device params into the JSON body.
    assert call["json"]["uuid"] == "user-uuid"
    assert call["json"]["ticket"] == "ticket-value"
    assert call["json"]["device"] == "device-id"
    assert "xm_dig_v1" in call["params"]
    signed_query = {k: v for k, v in call["params"].items() if k != "xm_dig_v1"}
    assert call["params"]["xm_dig_v1"] == crypto.xm_dig_v1(
        signed_query, call["json"]
    )


def test_direct_order_includes_dysign_and_masign():
    client, fake = _loaded_client()
    fake.handlers["/order/goods/order"] = {
        "code": 200,
        "msg": "操作成功",
        "data": {
            "order_list": [{"order_id_str": "O-1"}],
            "forder_id_str": "F-1",
            "pay_price": 48000,
        },
    }
    data = client.create_direct_order({"goods_id": 279306}, "0")
    assert data["order_list"][0]["order_id_str"] == "O-1"
    call = fake.calls[-1]
    assert call["path"] == "/order/goods/order"
    assert call["params"]["dysign"]
    assert call["params"]["masign"]
    assert call["params"]["client_order_type"] == "0"
    query = {k: v for k, v in call["params"].items() if k != "xm_dig_v1"}
    assert call["params"]["xm_dig_v1"] == crypto.xm_dig_v1(query, call["json"])


def test_import_login_state_verifies_with_get_user_info():
    client = XiaomangClient(Credentials(device_id="device-id"))
    fake = FakeSession()
    client.session.request = fake.request  # type: ignore[method-assign]
    fake.handlers["/GetUserInfo"] = {
        "code": 200,
        "msg": "操作成功",
        "data": {"nickname": "导入用户", "uuid": "imported-uuid"},
    }
    credentials = client.import_login_state(
        "imported-ticket",
        "imported-uuid",
        area_code="86",
        extra_cookies={"SESSIONID_KEY": "sid"},
    )
    assert credentials.nickname == "导入用户"
    call = next(c for c in fake.calls if c["path"] == "/GetUserInfo")
    assert call["params"]["ticket"] == "imported-ticket"
    assert call["params"]["uuid"] == "imported-uuid"


def test_server_time_calibration_does_not_require_login():
    client = XiaomangClient(Credentials(device_id="device-id"))
    fake = FakeSession()
    client.session.request = fake.request  # type: ignore[method-assign]
    fake.handlers["/server/time"] = {
        "code": 200,
        "data": {"server_time_int": 1797924800123},
    }
    server_ms = client.sync_time()
    assert server_ms == 1797924800123
    assert abs(client.server_now_ms() - 1797924800123) < 5000
