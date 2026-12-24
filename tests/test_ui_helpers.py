from __future__ import annotations

import json

from cpp_ticket.app_protocol import AppDeviceProfile
from cpp_ticket.models import Credentials, OrderReceipt, RunResult, TicketType
from cpp_ticket.notify import NotificationResult
from cpp_ticket.runner import RunManager
from cpp_ticket.store import CredentialStore


def test_ui_module_imports_and_renders_status_and_header(tmp_path, monkeypatch):
    from app_cmd import ticker

    store = CredentialStore(tmp_path)
    monkeypatch.setattr(ticker, "STORE", store)

    assert "未登录" in ticker._header_html()
    assert "尚未开始" in ticker._status_html("idle", None)
    assert "下单成功" in ticker._status_html(
        "success", RunResult(success=True, state="success", message="ok")
    )
    assert "不会自动破解" in ticker._result_html(
        RunResult(success=False, state="blocked", message="请完成人机校验")
    )
    assert "结果不确定" in ticker._result_html(
        RunResult(success=False, state="uncertain", message="读取超时", uncertain=True)
    )


def test_ui_header_reflects_logged_in_and_quiz_status(tmp_path, monkeypatch):
    from app_cmd import ticker

    store = CredentialStore(tmp_path)
    monkeypatch.setattr(ticker, "STORE", store)

    normal = Credentials(
        token='"tok"',
        cookies={"token": '"tok"'},
        nickname="小助手",
        account_status=1,
        verified=True,
    )
    assert "已登录 · 小助手" in ticker._header_html(normal)

    needs_quiz = Credentials(
        token='"tok"',
        cookies={"token": '"tok"'},
        nickname="小助手",
        account_status=2,
        verified=True,
    )
    assert "尚未完成答题" in ticker._header_html(needs_quiz)


def test_ui_result_contains_order_and_native_app_handoff():
    from app_cmd import ticker

    result = RunResult(
        success=True,
        state="success",
        message="下单成功",
        order=OrderReceipt(channel="alipay", order_id=123, pay_payload="orderInfo"),
    )
    rendered = ticker._result_html(result)
    assert "123" in rendered
    assert "官方 CPP App" in rendered
    assert "我的票单" in rendered


def test_ticket_note_and_order_summary():
    from app_cmd import ticker

    ticket = TicketType.from_api(
        {
            "id": 6525,
            "ticketName": "DAY1 普通票",
            "ticketPrice": 10800,
            "remainderNum": 4,
            "purchaseNum": 4,
            "lockNum": 1,
            "realnameAuth": True,
        }
    )
    ticket_dict = ticker._ticket_state(ticket)
    note = ticker._ticket_note(ticket_dict)
    assert "DAY1 普通票" in note
    assert "需要实名" in note
    assert "108.00" in note
    assert "已锁 1" in note

    state = {
        "6525": ticket_dict,
        "__event__": {"id": 7454, "name": "COMICUP 33"},
    }
    board_warn = json.dumps({"assignments": {"6525": {"quantity": 2, "purchaser_ids": ["11"]}}})
    warn_summary = ticker._order_summary_html(state, "6525", board_warn)
    assert "¥216.00" in warn_summary
    assert "需 2 位（已拖入 1 位）" in warn_summary

    board_ok = json.dumps({"assignments": {"6525": {"quantity": 2, "purchaser_ids": ["11", "12"]}}})
    ok_summary = ticker._order_summary_html(state, "6525", board_ok)
    assert "实名购票人已就绪" in ok_summary

    board_quota = json.dumps(
        {"assignments": {"6525": {"quantity": 4, "purchaser_ids": ["11", "12", "13", "14"]}}}
    )
    quota_warn = ticker._order_summary_html(state, "6525", board_quota)
    assert "限购额度不足" in quota_warn
    assert "剩余额度 3 张" in quota_warn


def test_on_start_validates_event_mismatch_quantity_and_preserves_ui(tmp_path, monkeypatch):
    from app_cmd import ticker

    store = CredentialStore(tmp_path)
    store.save(
        Credentials(
            token='"tok"',
            cookies={"token": '"tok"', "JSESSIONID": "sid"},
            user_id=42,
            account_status=1,
            verified=True,
        )
    )
    monkeypatch.setattr(ticker, "STORE", store)
    monkeypatch.setattr(ticker, "RUNNER", RunManager(store))

    state = {
        "6525": {
            "id": 6525,
            "name": "DAY1 普通票",
            "price": 10800,
            "remainder": 4,
            "purchase_num": 2,
            "lock_num": 1,
            "realname_auth": True,
        },
        "__event__": {"id": 7454, "name": "COMICUP 33"},
    }

    board_one = json.dumps({"assignments": {"6525": {"quantity": 1, "purchaser_ids": ["11"]}}})

    # Event input edited without reloading
    fb, status, result, logs, sig = ticker._on_start(
        "9999", "6525", board_one, "", 800, 20, 10, True, state
    )
    assert "活动输入框已修改" in fb
    unchanged = {"__type__": "update"}
    assert status == unchanged and result == unchanged and logs == unchanged and sig == unchanged

    # Non-positive quantity rejected cleanly
    board_bad_qty = json.dumps({"assignments": {"6525": {"quantity": -1, "purchaser_ids": []}}})
    fb, *_ = ticker._on_start("7454", "6525", board_bad_qty, "", 800, 20, 10, True, state)
    assert "1–2 张之间" in fb

    # Exceeds remaining quota (purchase_num 2 - lock_num 1 = 1)
    board_quota = json.dumps(
        {"assignments": {"6525": {"quantity": 2, "purchaser_ids": ["11", "12"]}}}
    )
    fb, *_ = ticker._on_start("7454", "6525", board_quota, "", 800, 20, 10, True, state)
    assert "最多还可购 1 张" in fb

    # Realname ticket missing dragged purchaser
    board_empty = json.dumps({"assignments": {"6525": {"quantity": 1, "purchaser_ids": []}}})
    fb, *_ = ticker._on_start("7454", "6525", board_empty, "", 800, 20, 10, True, state)
    assert "拖入恰好 1 位购票人" in fb


def test_on_stop_when_idle_does_not_pollute_logs(tmp_path, monkeypatch):
    from app_cmd import ticker

    manager = RunManager(CredentialStore(tmp_path))
    monkeypatch.setattr(ticker, "RUNNER", manager)
    msg = ticker._on_stop()
    assert "没有正在运行" in msg
    assert manager.snapshot().logs == ""


def test_poll_run_skips_redundant_updates_when_unchanged(tmp_path, monkeypatch):
    from app_cmd import ticker

    manager = RunManager(CredentialStore(tmp_path))
    monkeypatch.setattr(ticker, "RUNNER", manager)

    status1, result1, logs1, sig1 = ticker._poll_run(None)
    assert "尚未开始" in status1
    assert result1 == ""
    assert logs1 == ""

    status2, result2, logs2, sig2 = ticker._poll_run(sig1)
    unchanged = {"__type__": "update"}
    assert status2 == unchanged
    assert result2 == unchanged
    assert logs2 == unchanged
    assert sig2 == sig1


def test_ui_native_sms_login_reuses_session_and_saves_verified_credentials(tmp_path, monkeypatch):
    from app_cmd import ticker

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
    header, _html, feedback, _update = ticker._login_sms("13800000000", "123456")
    assert "已登录 · 测试用户" in header
    assert "原生 App 短信登录成功" in feedback
    assert len(created) == 1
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


def test_ui_import_har_verifies_and_saves_profile(tmp_path, monkeypatch):
    from app_cmd import ticker

    har_path = tmp_path / "sample.har"
    har_payload = {
        "log": {
            "entries": [
                {
                    "startedDateTime": "2026-12-24T09:50:00.000+08:00",
                    "request": {
                        "url": "https://www.allcpp.cn/allcpp/ticket/getTicketTypeList.do",
                        "headers": [
                            {
                                "name": "Cookie",
                                "value": 'token="har+tok=="; JSESSIONID=sid-1',
                            },
                            {"name": "appVersion", "value": "3.27.8"},
                            {"name": "deviceVersion", "value": "27.0.1"},
                        ],
                    },
                }
            ]
        }
    }
    har_path.write_text(json.dumps(har_payload), encoding="utf-8")

    class FakeVerifier:
        def __init__(self, credentials, profile=None):
            self.credentials = credentials
            self.profile = profile
            self.closed = False

        def sync_user(self):
            self.credentials.user_id = 99
            self.credentials.nickname = "HAR用户"
            self.credentials.account_status = 1
            self.credentials.verified = True
            return self.credentials

        def close(self):
            self.closed = True

    monkeypatch.setattr(ticker, "STORE", CredentialStore(tmp_path))
    monkeypatch.setattr(ticker, "AppCppClient", FakeVerifier)

    header, account, feedback = ticker._import_har_file(str(har_path))
    assert "HAR用户" in header
    assert "HAR用户" in account
    assert "HAR 抓包导入成功" in feedback
    assert ticker.STORE.load().user_id == 99


def test_ui_send_sms_rejects_empty_or_unregistered_before_sms(tmp_path, monkeypatch):
    from app_cmd import ticker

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

    class Pending:
        closed = False

        def close(self):
            self.closed = True

    pending = Pending()
    monkeypatch.setattr(ticker, "STORE", CredentialStore(tmp_path))
    ticker._PENDING_APP_LOGIN = pending
    ticker._PENDING_APP_PHONE = "13800000000"
    existing_board = json.dumps(
        {
            "logged_in": True,
            "purchasers": [{"id": "11", "label": "张三"}],
            "tickets": [],
            "assignments": {"6525": {"quantity": 1, "purchaser_ids": ["11"]}},
        }
    )
    header, _html, _feedback, board_out, _info, _summary = ticker._logout(existing_board)
    assert "未登录" in header
    assert pending.closed is True
    assert ticker._PENDING_APP_LOGIN is None
    assert ticker._PENDING_APP_PHONE == ""
    parsed_board = json.loads(board_out)
    assert parsed_board["logged_in"] is False
    assert parsed_board["purchasers"] == []
    assert parsed_board["assignments"]["6525"]["purchaser_ids"] == []


def test_ui_notification_save_and_test(tmp_path, monkeypatch):
    from app_cmd import ticker

    monkeypatch.setattr(ticker, "STORE", CredentialStore(tmp_path))
    summary, fb = ticker._save_notification_settings(True, False, ["success", "uncertain"])
    assert "静音" in summary
    assert "已保存" in fb
    loaded = ticker.STORE.load_notification_config()
    assert loaded.local_enabled is True
    assert loaded.sound is False
    assert loaded.events == ("success", "uncertain")

    class FakeNotifier:
        channel_ids = ["local"]

        def __init__(self, _config):
            pass

        def send(self, _title, _body):
            return [NotificationResult(channel="local", ok=True, attempts=1)]

    monkeypatch.setattr(ticker, "TicketNotifier", FakeNotifier)
    _summary, test_fb = ticker._test_notification(True, False, ["success"])
    assert "已送达" in test_fb


def test_ui_notification_ntfy_save_validation_and_reload(tmp_path, monkeypatch):
    from app_cmd import ticker

    monkeypatch.setattr(ticker, "STORE", CredentialStore(tmp_path))

    # Rejects malformed ntfy URL without overwriting saved config
    _summary, err = ticker._save_notification_settings(
        True,
        True,
        ["success"],
        ntfy_url="not-a-url",
    )
    assert "配置校验失败" in err
    assert ticker.STORE.load_notification_config().ntfy_url == ""

    # Accepts valid ntfy URL + optional basic auth and persists privately
    summary, ok = ticker._save_notification_settings(
        False,
        True,
        ["success", "uncertain"],
        ntfy_url="https://ntfy.sh/my-private-topic",
        ntfy_username="alice",
        ntfy_password="secret-password",
    )
    assert "已保存" in ok
    assert "ntfy" in summary
    assert "secret-password" not in summary
    assert "my-private-topic" not in summary
    saved = ticker.STORE.load_notification_config()
    assert saved.local_enabled is False
    assert saved.ntfy_url == "https://ntfy.sh/my-private-topic"
    assert saved.ntfy_username == "alice"
    assert saved.ntfy_password == "secret-password"

    loaded = ticker._on_page_load()
    assert loaded[10] == "https://ntfy.sh/my-private-topic"
    assert loaded[11] == "alice"
    assert loaded[12] == "secret-password"


def test_ui_multi_day_summary_start_and_results(tmp_path, monkeypatch):
    from app_cmd import ticker
    from cpp_ticket.runner import TaskStatus

    store = CredentialStore(tmp_path)
    store.save(
        Credentials(
            token='"tok"',
            cookies={"token": '"tok"', "JSESSIONID": "sid"},
            user_id=42,
            account_status=1,
            verified=True,
        )
    )
    monkeypatch.setattr(ticker, "STORE", store)

    day1 = {
        "id": 6525,
        "name": "DAY1 普通票",
        "price": 10800,
        "remainder": 4,
        "purchase_num": 4,
        "lock_num": 0,
        "sell_start_ms": 1798113600000,
        "realname_auth": True,
        "square": "DAY1",
    }
    day2 = {
        "id": 6526,
        "name": "DAY2 普通票",
        "price": 10800,
        "remainder": 4,
        "purchase_num": 4,
        "lock_num": 0,
        "sell_start_ms": 1798113600000,
        "realname_auth": True,
        "square": "DAY2",
    }
    state = {"6525": day1, "6526": day2, "__event__": {"id": 7454, "name": "COMICUP 33"}}

    note = ticker._ticket_note([day1, day2])
    assert "DAY1 普通票" in note and "DAY2 普通票" in note
    assert "2026-12-24 20:00:00.000" in note

    # Selecting 2 tickets creates 2 ticket boxes and preserves per-ticket assignments
    initial_board = json.dumps(
        {
            "logged_in": True,
            "purchasers": [{"id": "11", "label": "张三"}, {"id": "12", "label": "李四"}],
            "tickets": [],
            "assignments": {
                "6525": {"quantity": 2, "purchaser_ids": ["11", "12"]},
                "6526": {"quantity": 1, "purchaser_ids": ["11"]},
            },
        }
    )
    board_json, start_update, summary = ticker._on_ticket_change(
        ["6525", "6526"], initial_board, "2026-12-24 19:59:59.850", state
    )
    assert start_update == {"__type__": "update"}
    parsed_board = json.loads(board_json)
    assert [t["id"] for t in parsed_board["tickets"]] == ["6525", "6526"]
    assert parsed_board["assignments"]["6525"]["purchaser_ids"] == ["11", "12"]
    assert parsed_board["assignments"]["6526"]["purchaser_ids"] == ["11"]
    assert "同时抢 2 个票档（共 3 张）" in summary
    assert "合计 ¥324.00" in summary
    assert "实名购票人已就绪" in summary

    # Auto-fills millisecond start time when empty
    _board2, filled_start, _summary2 = ticker._on_ticket_change(
        ["6525", "6526"], board_json, "", state
    )
    assert filled_start == "2026-12-24 20:00:00.000"

    launched: list = []

    class FakeManager:
        is_running = False

        def start_many(self, configs, _factory):
            launched.extend(configs)

    monkeypatch.setattr(ticker, "RUNNER", FakeManager())
    fb, status_html, _res, _logs, _sig = ticker._on_start(
        "7454",
        ["6525", "6526"],
        board_json,
        "2026-12-24 19:59:59.850",
        500,
        20,
        10,
        True,
        state,
    )
    assert "并发 2 个票档" in fb
    assert "19:59:59.850" in fb
    assert len(launched) == 2
    assert [c.ticket_type_id for c in launched] == [6525, 6526]
    assert [c.count for c in launched] == [2, 1]
    assert [c.purchaser_ids for c in launched] == [[11, 12], [11]]
    assert all(c.start_time == "2026-12-24 19:59:59.850" for c in launched)
    assert "DAY1 普通票" in status_html and "DAY2 普通票" in status_html

    # Multi-ticket result cards render both success and uncertain cards
    tasks = (
        TaskStatus(6525, "DAY1 普通票", "success"),
        TaskStatus(6526, "DAY2 普通票", "uncertain"),
    )
    multi_status = ticker._status_html("success", None, tasks)
    assert "DAY1 普通票 · 下单成功" in multi_status
    assert "DAY2 普通票 · 结果不确定" in multi_status

    multi_results = (
        RunResult(
            success=True,
            state="success",
            ticket_type_id=6525,
            ticket_name="DAY1 普通票",
            order=OrderReceipt(channel="alipay", order_id=9001, pay_payload="p1"),
        ),
        RunResult(
            success=False,
            state="uncertain",
            ticket_type_id=6526,
            ticket_name="DAY2 普通票",
            uncertain=True,
        ),
    )
    rendered = ticker._result_html(None, multi_results)
    assert "【DAY1 普通票】" in rendered and "9001" in rendered
    assert "【DAY2 普通票】" in rendered and "结果不确定" in rendered


def test_ui_tab_order_and_board_component(tmp_path, monkeypatch):
    from app_cmd import ticker

    monkeypatch.setattr(ticker, "STORE", CredentialStore(tmp_path))
    demo = ticker.build_ui()
    config = demo.get_config_file()
    components = config.get("components", [])
    tabs = [c["props"]["label"] for c in components if c.get("type") == "tabitem"]
    assert tabs == ["账号与通知", "抢票工作台", "使用说明"]

    tabs_container = next(c for c in components if c.get("type") == "tabs")
    assert tabs_container["props"].get("selected") == "account"

    board = next(c for c in components if c.get("props", {}).get("elem_id") == "cpp-ticket-board")
    assert "cpp-drop-zone" in board["props"].get("js_on_load", "")
    assert "draggable" in board["props"].get("js_on_load", "")
