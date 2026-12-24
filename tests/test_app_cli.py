from __future__ import annotations

import argparse
import json
import stat
import time

import pytest

from cpp_ticket import app_cli
from cpp_ticket.app_protocol import AppDeviceProfile
from cpp_ticket.models import (
    Credentials,
    EventInfo,
    Purchaser,
    RunConfig,
    TicketData,
    TicketType,
)
from cpp_ticket.notify import NotificationResult
from cpp_ticket.store import CredentialStore


def _ticket(**overrides) -> TicketType:
    payload = {
        "id": 6525,
        "ticketName": "DAY1 普通票",
        "ticketPrice": 10800,
        "remainderNum": 0,
        "purchaseNum": 4,
        "lockNum": 0,
        "sellStartTime": 1798113600000,
        "sellEndTime": 1798128000000,
        "realnameAuth": True,
        "square": "DAY1",
    }
    payload.update(overrides)
    return TicketType.from_api(payload)


class FakeAppClient:
    profile = AppDeviceProfile()

    def __init__(self, tickets: list[TicketType] | None = None) -> None:
        self.tickets = tickets or [_ticket()]
        self.credentials = Credentials(
            token="tok",
            cookies={"token": "tok", "JSESSIONID": "sid"},
            user_id=42,
            account_status=1,
            verified=True,
        )
        self.purchase_calls = 0

    def sync_user(self):
        return self.credentials

    def now(self) -> float:
        return time.time()

    def get_event(self, event_id: int) -> EventInfo:
        return EventInfo(id=event_id, name="COMICUP 33")

    def get_ticket_data(self, event_id: int) -> TicketData:
        return TicketData(
            event=EventInfo(id=event_id, name="COMICUP 33"),
            tickets=self.tickets,
            ticket_main={"eventName": "COMICUP 33"},
        )

    def get_purchasers(self):
        return [
            Purchaser(
                id=11,
                realname="测试甲",
                idcard="310101199001011234",
                mobile="13800000000",
            ),
            Purchaser(
                id=12,
                realname="测试乙",
                idcard="310101199202021234",
                mobile="13900000000",
            ),
        ]

    def purchase(self, *_args, **_kwargs):
        self.purchase_calls += 1
        raise AssertionError("CLI tests must never submit an order")


def _prepare_args(output, **overrides):
    data = {
        "event": 7454,
        "ticket": 6525,
        "count": 1,
        "buyer_id": "11",
        "start": "2026-12-24 20:00:00",
        "mode": "submit",
        "interval_ms": 500,
        "duration_minutes": 10,
        "output": str(output),
    }
    data.update(overrides)
    return argparse.Namespace(**data)


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    store = CredentialStore(tmp_path / "data")
    store.save(
        Credentials(
            token="tok",
            cookies={"token": "tok", "JSESSIONID": "sid"},
            user_id=42,
            account_status=1,
            verified=True,
        )
    )
    fake_client = FakeAppClient()
    monkeypatch.setattr(app_cli, "_store", lambda: store)
    monkeypatch.setattr(app_cli, "_client", lambda _store: fake_client)
    return store, fake_client, tmp_path


def test_prepare_saves_valid_owner_only_config(cli_env, capsys):
    store, fake_client, tmp_path = cli_env
    target = tmp_path / "my-app-config.json"
    assert app_cli.cmd_prepare(_prepare_args(target)) == 0
    raw = json.loads(target.read_text(encoding="utf-8"))
    assert raw["schema"] == "cpp-ticket/app-config"
    assert raw["protocol"] == "app-ios"
    assert raw["config"]["event_id"] == 7454
    assert raw["config"]["ticket_type_id"] == 6525
    assert raw["config"]["purchaser_ids"] == [11]
    assert raw["config"]["payment_channel"] == "alipay"
    assert raw["config"]["submit_at_start"] is True
    assert raw["config"]["warmup_seconds"] == 10
    assert raw["config"]["start_time"] == "2026-12-24 20:00:00"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert "cookies" not in raw["config"]
    assert "token" not in raw["config"]
    assert fake_client.purchase_calls == 0
    assert "已保存 App 原生抢票配置" in capsys.readouterr().out


def test_prepare_rejects_wrong_buyer_count_without_writing(cli_env, capsys):
    _store, fake_client, tmp_path = cli_env
    target = tmp_path / "must-not-exist.json"
    args = _prepare_args(target, count=2, buyer_id="11")
    assert app_cli.cmd_prepare(args) == 1
    assert not target.exists()
    assert fake_client.purchase_calls == 0
    assert "购票人数量必须等于购票数量" in capsys.readouterr().err


def test_prepare_interactive_wizard_defaults(cli_env, monkeypatch):
    _store, fake_client, tmp_path = cli_env
    target = tmp_path / "wizard.json"
    answers = iter(["1", "", "1", "", "", "", ""])
    monkeypatch.setattr(app_cli, "_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    args = argparse.Namespace(
        event=7454,
        ticket=None,
        count=None,
        buyer_id=None,
        start=None,
        mode=None,
        interval_ms=None,
        duration_minutes=None,
        output=str(target),
    )

    assert app_cli.cmd_prepare(args) == 0
    config = app_cli.load_app_config(target)
    assert config.ticket_type_id == 6525
    assert config.count == 1
    assert config.purchaser_ids == [11]
    assert config.start_time == "2026-12-24 20:00:00"
    assert config.submit_at_start is True
    assert config.interval_ms == 500
    assert config.duration_minutes == 20
    assert config.payment_channel == "alipay"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert fake_client.purchase_calls == 0


def test_prepare_rejects_unknown_buyer_and_bad_interval(cli_env):
    _store, fake_client, tmp_path = cli_env
    target = tmp_path / "must-not-exist.json"
    assert app_cli.cmd_prepare(_prepare_args(target, buyer_id="999")) == 1
    assert app_cli.cmd_prepare(_prepare_args(target, interval_ms=249)) == 1
    assert app_cli.cmd_prepare(_prepare_args(target, mode="stock", interval_ms=5000)) == 0
    assert target.exists()
    assert json.loads(target.read_text(encoding="utf-8"))["config"]["submit_at_start"] is False
    assert fake_client.purchase_calls == 0


def test_prepare_sets_custom_warmup_and_rejects_out_of_range(cli_env):
    _store, fake_client, tmp_path = cli_env
    target = tmp_path / "warmup.json"
    assert app_cli.cmd_prepare(_prepare_args(target, warmup_seconds=5)) == 0
    assert json.loads(target.read_text(encoding="utf-8"))["config"]["warmup_seconds"] == 5
    assert app_cli.cmd_prepare(_prepare_args(target, warmup_seconds=-1)) == 1
    assert app_cli.cmd_prepare(_prepare_args(target, warmup_seconds=301)) == 1
    assert json.loads(target.read_text(encoding="utf-8"))["config"]["warmup_seconds"] == 5
    assert fake_client.purchase_calls == 0


def test_preflight_is_read_only_and_validates_buyer(cli_env, capsys):
    _store, fake_client, tmp_path = cli_env
    target = tmp_path / "app.json"
    assert app_cli.cmd_prepare(_prepare_args(target)) == 0
    capsys.readouterr()
    args = argparse.Namespace(config=str(target))
    assert app_cli.cmd_preflight(args) == 0
    out = capsys.readouterr().out
    assert "只读预检" in out
    assert "预检通过" in out
    assert "不会下单" in out
    assert fake_client.purchase_calls == 0


def test_preflight_detects_unknown_selected_buyer(cli_env):
    store, fake_client, tmp_path = cli_env
    config = RunConfig(
        event_id=7454,
        ticket_type_id=6525,
        count=1,
        purchaser_ids=[999],
        payment_channel="alipay",
    )
    path = app_cli.write_private_json(
        tmp_path / "bad-buyer.json", app_cli.build_app_config_payload(config)
    )
    ok, _info, problems = app_cli._preflight(store, app_cli.load_app_config(path))
    assert ok is False
    assert any("999" in problem for problem in problems)
    assert fake_client.purchase_calls == 0


def test_run_without_live_flag_is_dry_run_without_network(cli_env, monkeypatch, capsys):
    _store, fake_client, tmp_path = cli_env
    target = tmp_path / "app.json"
    assert app_cli.cmd_prepare(_prepare_args(target)) == 0
    capsys.readouterr()

    def forbidden_client(_store):
        raise AssertionError("dry-run must not create a client")

    monkeypatch.setattr(app_cli, "_client", forbidden_client)
    assert app_cli.cmd_run(argparse.Namespace(config=str(target), live=False)) == 0
    out = capsys.readouterr().out
    assert "演练模式" in out
    assert "未发送任何下单请求" in out
    assert fake_client.purchase_calls == 0


def test_app_config_roundtrip_and_rejects_wrong_schema(cli_env):
    _store, _fake_client, tmp_path = cli_env
    target = tmp_path / "app.json"
    config = RunConfig(
        event_id=7454,
        ticket_type_id=6526,
        ticket_name="DAY2 普通票",
        count=1,
        purchaser_ids=[12],
        start_time="2026-12-25 20:00:00",
        interval_ms=750,
        duration_minutes=12,
        payment_channel="alipay",
        submit_at_start=False,
    )
    app_cli.write_private_json(target, app_cli.build_app_config_payload(config))
    restored = app_cli.load_app_config(target)
    assert restored == config.normalized()

    other = tmp_path / "web.json"
    raw = json.loads(target.read_text(encoding="utf-8"))
    raw["schema"] = "cpp-ticket/config"
    other.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="schema"):
        app_cli.load_app_config(other)
    raw["schema"] = "cpp-ticket/app-config"
    raw["config"]["payment_channel"] = "wechat"
    other.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="alipay"):
        app_cli.load_app_config(other)


def _notify_set_args(**overrides):
    data = {
        "local": None,
        "sound": None,
        "clear_remote": False,
        "bark_token": None,
        "serverchan_key": None,
        "pushplus_token": None,
        "ntfy_url": None,
        "ntfy_username": None,
        "ntfy_password": None,
        "telegram_bot_token": None,
        "telegram_chat_id": None,
        "telegram_http_proxy": None,
        "events": None,
        "retries": None,
        "backoff_seconds": None,
    }
    data.update(overrides)
    return argparse.Namespace(**data)


def test_notify_set_status_persists_private_config_without_echoing_token(cli_env, capsys):
    store, fake_client, _tmp = cli_env
    args = _notify_set_args(
        bark_token="bark-secret-value",
        local=False,
        events="success,uncertain",
        retries=4,
        backoff_seconds=1.5,
    )
    assert app_cli.cmd_notify_set(args) == 0
    capsys.readouterr()
    saved = store.load_notification_config()
    assert saved.bark_token == "bark-secret-value"
    assert saved.local_enabled is False
    assert saved.events == ("success", "uncertain")
    assert saved.retries == 4
    assert saved.backoff_seconds == 1.5
    assert stat.S_IMODE(store.notification_config_path.stat().st_mode) == 0o600
    assert "bark-secret-value" not in repr(saved)

    assert app_cli.cmd_notify_status(argparse.Namespace()) == 0
    output = capsys.readouterr().out
    assert "Bark" in output
    assert "bark-secret-value" not in output
    assert "success, uncertain" in output
    assert fake_client.purchase_calls == 0


def test_notify_set_validates_partial_telegram_and_can_clear_remote(cli_env, capsys):
    store, _fake_client, _tmp = cli_env
    assert app_cli.cmd_notify_set(_notify_set_args(telegram_bot_token="token-only")) == 1
    assert not store.notification_config_path.exists()
    assert "Telegram" in capsys.readouterr().err

    assert app_cli.cmd_notify_set(_notify_set_args(bark_token="keep-me")) == 0
    assert store.load_notification_config().bark_token == "keep-me"
    assert app_cli.cmd_notify_set(_notify_set_args(clear_remote=True)) == 0
    assert store.load_notification_config().bark_token == ""
    assert store.load_notification_config().local_enabled is True


def test_notify_test_uses_manager_and_reports_delivery(cli_env, monkeypatch, capsys):
    store, _fake_client, _tmp = cli_env
    store.save_notification_config(
        app_cli.NotificationConfig(local_enabled=False, bark_token="token").normalized()
    )
    seen = {}

    class FakeNotifier:
        def __init__(self, config, log=None):
            seen["config"] = config
            seen["log"] = log
            self.channel_ids = ["Bark"]

        def send(self, title, body):
            seen["message"] = (title, body)
            return [NotificationResult(channel="Bark", ok=True, attempts=1)]

    monkeypatch.setattr(app_cli, "TicketNotifier", FakeNotifier)
    assert app_cli.cmd_notify_test(argparse.Namespace()) == 0
    output = capsys.readouterr().out
    assert "1/1" in output
    assert seen["message"][0] == "AllCPP 通知测试"
    assert "不代表抢票结果" in seen["message"][1]
    assert "bark-secret" not in output and "token" not in output


def test_notify_test_without_channels_fails_without_network(cli_env):
    store, _fake_client, _tmp = cli_env
    store.save_notification_config(app_cli.NotificationConfig(local_enabled=False).normalized())
    assert app_cli.cmd_notify_test(argparse.Namespace()) == 1


def test_login_command_uses_native_auth_session_and_never_prints_phone_or_code(
    cli_env, monkeypatch, capsys
):
    store, _fake_client, _tmp = cli_env
    created = {}

    class FakeAuth:
        def __init__(self, profile=None):
            created["auth"] = self
            self.profile = AppDeviceProfile()
            self.calls = []
            self.closed = False

        def bootstrap(self):
            self.calls.append("bootstrap")

        def check_phone(self, phone):
            self.calls.append("check_phone")
            return phone == "13800000000"

        def send_sms_code(self, phone):
            self.calls.append("send_sms_code")
            return "验证码已发送"

        def login_with_code(self, phone, code):
            self.calls.append("login_with_code")
            assert phone == "13800000000" and code == "123456"
            return Credentials(
                token='"tok"',
                cookies={"token": '"tok"', "JSESSIONID": "sid", "JALKS": "device"},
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

    monkeypatch.setattr(app_cli, "AppAuthClient", FakeAuth)
    monkeypatch.setattr(app_cli, "AppCppClient", FakeVerifier)
    monkeypatch.setattr(app_cli, "_interactive", lambda: True)
    iter_answers = iter(["13800000000", "123456"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(iter_answers))

    assert app_cli.cmd_login(argparse.Namespace()) == 0
    output = capsys.readouterr().out
    assert "原生 App 短信登录成功" in output
    assert "13800000000" not in output and "123456" not in output
    auth = created["auth"]
    assert auth.calls == ["bootstrap", "check_phone", "send_sms_code", "login_with_code"]
    assert auth.closed is True
    stored = store.load()
    assert stored.user_id == 42
    assert stored.token == '"tok"'
    assert stored.cookies["JALKS"] == "device"


def test_login_command_requires_interactive_terminal(cli_env, monkeypatch):
    monkeypatch.setattr(app_cli, "_interactive", lambda: False)
    assert app_cli.cmd_login(argparse.Namespace()) == 1
