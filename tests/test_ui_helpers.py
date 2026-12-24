from __future__ import annotations

from cpp_ticket.models import OrderReceipt, RunResult, TicketType


def test_ui_module_imports_and_renders_idle_status():
    from app_cmd import ticker

    assert "尚未开始" in ticker._status_html("idle", None)
    assert "下单成功" in ticker._status_html(
        "success", RunResult(success=True, state="success", message="ok")
    )
    assert "不会自动破解" in ticker._result_html(
        RunResult(success=False, state="blocked", message="请完成人机校验")
    )


def test_ui_result_contains_order_and_qr_hint():
    from app_cmd import ticker

    result = RunResult(
        success=True,
        state="success",
        message="下单成功",
        order=OrderReceipt(channel="wechat", order_id=123, order_code="weixin://x"),
    )
    html = ticker._result_html(result)
    assert "123" in html
    assert "微信" in html
    assert "我的票单" in html


def test_ticket_note_contains_realname_hint():
    from app_cmd import ticker

    ticket = TicketType.from_api(
        {
            "id": 1,
            "ticketName": "DAY1 普通票",
            "ticketPrice": 10800,
            "remainderNum": 4,
            "purchaseNum": 4,
            "realnameAuth": True,
        }
    )
    note = ticker._ticket_note(ticker._ticket_state(ticket))
    assert "DAY1 普通票" in note
    assert "需要实名购票人" in note
    assert "18.00" in note or "108.00" in note


def test_export_config_callback_writes_json(tmp_path, monkeypatch):
    from app_cmd import ticker
    from cpp_ticket.store import CredentialStore

    monkeypatch.setattr(ticker, "STORE", CredentialStore(tmp_path))
    state = {
        "6525": {
            "id": 6525,
            "name": "DAY1 普通票",
            "square": "DAY1",
            "price": 10800,
            "realname_auth": True,
        },
        "__event__": {
            "id": 7454,
            "name": "COMICUP 33",
            "date": "2026-12-26 ~ 2026-12-27",
            "place": "上海 · 青浦 · 国家会展中心",
        },
    }
    update, feedback = ticker._export_config(
        "7454",
        "6525",
        1,
        ["11"],
        "2026-12-23 18:00:00",
        800,
        20,
        "wechat",
        True,
        state,
    )
    assert "已导出" in feedback
    assert "不包含 Cookie/token" in feedback
    files = list((tmp_path / "exports").glob("cpp-config-7454-6525-*.json"))
    assert len(files) == 1
    assert update["value"] == str(files[0])


def _fake_loaded_event(ticket_value="6525", quantity=1, purchasers=None):
    import gradio as gr

    return (
        gr.update(value="<div>event</div>"),
        gr.update(choices=[("DAY1 普通票", "6525")], value=ticket_value),
        gr.update(value=quantity, maximum=4),
        "2026-12-23 18:00:00",
        gr.update(choices=[("张三", "11")], value=purchasers or []),
        gr.update(value="<div>ticket note</div>"),
        gr.update(value={"6525": {"id": 6525}}),
        "已读取 1 位购票人",
        "✅ 已加载",
    )


def test_import_config_fills_all_fields(tmp_path, monkeypatch):
    from app_cmd import ticker
    from cpp_ticket.portable import build_config, dump_config

    payload = build_config(
        event={"id": 7454, "name": "COMICUP 33"},
        ticket={"id": 6525, "name": "DAY1 普通票", "price": 10800, "realname_auth": True},
        quantity=1,
        purchaser_ids=[11],
        run={
            "start_time": "2026-12-23 18:00:00",
            "interval_ms": 900,
            "duration_minutes": 30,
            "payment_channel": "alipay",
            "submit_at_start": False,
        },
    )
    path = dump_config(tmp_path / "config.json", payload)
    monkeypatch.setattr(ticker, "_load_event", lambda *args: _fake_loaded_event(purchasers=["11"]))
    result = ticker._import_config(str(path))
    assert len(result) == 16
    assert result[0].endswith("event=7454")
    assert result[4] == "2026-12-23 18:00:00"
    assert result[10]["value"] == 900
    assert result[11]["value"] == 30
    assert result[12]["value"] == "alipay"
    assert result[13]["value"] is False
    assert "已导入" in result[14]
    assert "导入不会自动开始" in result[15]


def test_import_config_reports_missing_ticket_and_purchaser(tmp_path, monkeypatch):
    from app_cmd import ticker
    from cpp_ticket.portable import build_config, dump_config

    payload = build_config(
        event={"id": 7454, "name": "COMICUP 33"},
        ticket={"id": 9999, "name": "不存在的票档", "price": 10800, "realname_auth": True},
        quantity=4,
        purchaser_ids=[11],
        run={},
    )
    path = dump_config(tmp_path / "config.json", payload)
    monkeypatch.setattr(
        ticker,
        "_load_event",
        lambda *args: _fake_loaded_event(ticket_value="6525", quantity=2, purchasers=[]),
    )
    result = ticker._import_config(str(path))
    assert "票档" in result[14]
    assert "购票人" in result[14]
    assert "数量" in result[14]


def test_import_config_rejects_bad_json(tmp_path):
    from app_cmd import ticker

    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    result = ticker._import_config(str(path))
    assert len(result) == 16
    assert result[14].startswith("❌ 导入失败")


def test_open_pay_page_without_any_result_returns_inline_hint(monkeypatch):
    from app_cmd import ticker
    from cpp_ticket.runner import RunManager
    from cpp_ticket.store import CredentialStore

    monkeypatch.setattr(ticker, "RUNNER", RunManager(CredentialStore()))
    message = ticker._open_pay_page()
    assert "当前没有可打开的支付页面" in message
    assert "本轮成功下单后" in message


def test_clear_payment_ui_hides_previous_payment_artifacts():
    from app_cmd import ticker

    qr, pay, order, result, feedback = ticker._clear_payment_ui()
    assert qr["visible"] is False
    assert pay["visible"] is False
    assert order["visible"] is False
    assert result == ""
    assert feedback == ""


def test_ui_native_sms_login_reuses_session_and_saves_verified_credentials(tmp_path, monkeypatch):
    from app_cmd import ticker
    from cpp_ticket.app_protocol import AppDeviceProfile
    from cpp_ticket.models import Credentials
    from cpp_ticket.store import CredentialStore

    created = []

    class FakeAuth:
        def __init__(self, profile=None):
            created.append(self)
            self.profile = AppDeviceProfile()
            self.calls = []
            self.closed = False

        def bootstrap(self):
            self.calls.append("bootstrap")

        def check_phone(self, phone):
            self.calls.append(("check_phone", phone))
            return True

        def send_sms_code(self, phone):
            self.calls.append(("send_sms_code", phone))
            return "SUCCESS:提交成功！"

        def login_with_code(self, phone, code):
            self.calls.append(("login_with_code", phone, code))
            return Credentials(
                token='"native+tok/=="',
                cookies={"token": '"native+tok/=="', "JSESSIONID": "sid", "JALKS": "dev"},
                verified=False,
            )

        def close(self):
            self.closed = True

    class FakeVerifier:
        def __init__(self, credentials, profile=None):
            self.credentials = credentials

        def sync_user(self):
            self.credentials.user_id = 42
            self.credentials.nickname = "测试用户"
            self.credentials.account_status = 1
            self.credentials.verified = True
            return self.credentials

        def close(self):
            return None

    monkeypatch.setattr(ticker, "STORE", CredentialStore(tmp_path))
    monkeypatch.setattr(ticker, "AppAuthClient", FakeAuth)
    monkeypatch.setattr(ticker, "AppCppClient", FakeVerifier)
    ticker._PENDING_APP_LOGIN = None
    ticker._PENDING_APP_PHONE = ""

    message = ticker._send_sms("13800000000")
    assert "原生 App" in message and "13800000000" not in message
    assert len(created) == 1
    assert ticker._PENDING_APP_LOGIN is created[0]
    _html, feedback, _update = ticker._login_sms("13800000000", "123456")
    assert "原生 App 短信登录成功" in feedback
    assert len(created) == 1  # send and login must reuse the exact same session
    assert created[0].calls == [
        "bootstrap",
        ("check_phone", "13800000000"),
        ("send_sms_code", "13800000000"),
        ("login_with_code", "13800000000", "123456"),
    ]
    assert created[0].closed is True
    assert ticker._PENDING_APP_LOGIN is None
    stored = ticker.STORE.load()
    assert stored.user_id == 42
    assert stored.verified is True
    assert stored.token == '"native+tok/=="'
    assert stored.cookies["token"] == '"native+tok/=="'


def test_ui_send_sms_rejects_empty_or_unregistered_before_sms(tmp_path, monkeypatch):
    from app_cmd import ticker
    from cpp_ticket.app_protocol import AppDeviceProfile
    from cpp_ticket.store import CredentialStore

    class UnregisteredAuth:
        profile = AppDeviceProfile()

        def __init__(self, profile=None):
            self.closed = False
            self.sent = False

        def bootstrap(self):
            return None

        def check_phone(self, _phone):
            return False

        def send_sms_code(self, _phone):
            self.sent = True

        def close(self):
            self.closed = True

    monkeypatch.setattr(ticker, "STORE", CredentialStore(tmp_path))
    monkeypatch.setattr(ticker, "AppAuthClient", UnregisteredAuth)
    ticker._PENDING_APP_LOGIN = None
    ticker._PENDING_APP_PHONE = ""
    assert "请输入手机号" in ticker._send_sms("")
    message = ticker._send_sms("13800000000")
    assert "没有查到" in message
    assert ticker._PENDING_APP_LOGIN is None


def test_ui_logout_closes_pending_native_login_session(tmp_path, monkeypatch):
    from app_cmd import ticker
    from cpp_ticket.store import CredentialStore

    class Pending:
        closed = False

        def close(self):
            self.closed = True

    pending = Pending()
    monkeypatch.setattr(ticker, "STORE", CredentialStore(tmp_path))
    ticker._PENDING_APP_LOGIN = pending
    ticker._PENDING_APP_PHONE = "13800000000"
    _html, _feedback, _choices, _info = ticker._logout()
    assert pending.closed is True
    assert ticker._PENDING_APP_LOGIN is None
    assert ticker._PENDING_APP_PHONE == ""
