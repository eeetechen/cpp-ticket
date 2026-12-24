from __future__ import annotations

import base64
import json

import pytest
import requests

import cpp_ticket.notify as notify_module
from cpp_ticket.notify import (
    BarkChannel,
    LocalChannel,
    NotificationConfig,
    NotificationError,
    NotificationResult,
    NtfyChannel,
    PushPlusChannel,
    ServerChanTurboChannel,
    TelegramChannel,
    TicketNotifier,
    build_channels,
    notification_message,
)


class FakeResponse:
    def __init__(self, payload=None, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            response = requests.Response()
            response.status_code = self.status_code
            raise requests.exceptions.HTTPError(response=response)

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


def _capture_post(monkeypatch, payload=None, status_code=200):
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse(payload, status_code)

    monkeypatch.setattr(notify_module.requests, "post", fake_post)
    return captured


def test_default_config_has_local_notification_and_no_secrets_in_repr():
    config = NotificationConfig().normalized()
    assert config.local_enabled is True
    assert config.sound is True
    assert config.channel_names == ["local"]
    assert config.events == ("success", "uncertain", "blocked")
    assert config.channel_summary == "本机通知（声音开）"


def test_config_roundtrip_and_sensitive_fields_hidden_from_repr():
    config = NotificationConfig.from_mapping(
        {
            "local_enabled": False,
            "sound": False,
            "events": "success, uncertain,blocked,bogus",
            "bark_token": "bark-secret",
            "serverchan_key": "server-secret",
            "pushplus_token": "push-secret",
            "ntfy_url": "https://ntfy.sh/private-topic",
            "ntfy_username": "user",
            "ntfy_password": "pass-secret",
            "telegram_bot_token": "123:telegram-secret",
            "telegram_chat_id": "456",
            "retries": 100,
            "backoff_seconds": 99,
        }
    )
    assert config.events == ("success", "uncertain", "blocked")
    assert config.retries == 10
    assert config.backoff_seconds == 10.0
    assert config.channel_names == [
        "Bark",
        "ServerChanTurbo",
        "PushPlus",
        "Ntfy",
        "Telegram",
    ]
    dumped = json.dumps(config.to_dict(), ensure_ascii=False)
    assert "bark-secret" in dumped  # private config file must persist the token
    rendered = repr(config)
    for secret in ["bark-secret", "server-secret", "push-secret", "pass-secret", "telegram-secret"]:
        assert secret not in rendered
    restored = NotificationConfig.from_mapping(config.to_dict())
    assert restored == config


def test_config_validation_flags_partial_telegram_and_bad_urls():
    config = NotificationConfig(
        telegram_bot_token="token-only",
        ntfy_url="ftp://bad.example/topic",
        bark_token="bad/key",
    ).normalized()
    issues = config.validation_issues()
    assert any("Telegram" in issue for issue in issues)
    assert any("ntfy" in issue for issue in issues)
    assert any("Bark" in issue for issue in issues)


def test_notification_messages_are_generic_and_never_include_order_details():
    for state in ["success", "uncertain", "blocked", "failed", "stopped"]:
        title, body = notification_message(state)
        combined = title + body
        assert "官方 CPP App" in body
        for forbidden in ["token", "cookie", "身份证", "orderInfo", "支付宝订单号"]:
            assert forbidden.lower() not in combined.lower()
    assert "抢票成功" in notification_message("success")[0]
    assert "不确定" in notification_message("uncertain")[0]


class FlakyChannel:
    channel_id = "flaky"
    display_name = "测试渠道"

    def __init__(self, fail_times=0, always_fail=False, error=None):
        self.calls = 0
        self.fail_times = fail_times
        self.always_fail = always_fail
        self.error = error or requests.exceptions.ReadTimeout("secret-url-token")

    def send(self, title, body):
        self.calls += 1
        if self.always_fail or self.calls <= self.fail_times:
            raise self.error


def test_notifier_retries_with_exponential_backoff_then_succeeds():
    channel = FlakyChannel(fail_times=2)
    logs = []
    waits = []
    config = NotificationConfig(
        local_enabled=False,
        retries=3,
        backoff_seconds=0.5,
        events=("success",),
    )
    notifier = TicketNotifier(config, channels=[channel], log=logs.append, sleep=waits.append)
    results = notifier.notify_state("success")
    assert results == [NotificationResult(channel="flaky", ok=True, attempts=3)]
    assert channel.calls == 3
    assert waits == [0.5, 1.0]
    joined = "\n".join(logs)
    assert "测试渠道" in joined and "发送成功" in joined
    assert "secret-url-token" not in joined


def test_notifier_exhausts_retries_and_reports_safe_error_without_raising():
    error = requests.exceptions.ConnectionError(
        "https://api.day.app/secret-token?phone=13800000000"
    )
    channel = FlakyChannel(always_fail=True, error=error)
    logs = []
    config = NotificationConfig(local_enabled=False, retries=3, backoff_seconds=0)
    notifier = TicketNotifier(config, channels=[channel], log=logs.append)
    results = notifier.send("AllCPP 抢票成功", "通用正文")
    assert results[0].ok is False
    assert results[0].attempts == 3
    assert results[0].error == "Connection error"
    assert channel.calls == 3
    joined = "\n".join(logs)
    assert "不影响下单结果" in joined
    assert "secret-token" not in joined and "13800000000" not in joined


def test_notifier_filters_events_and_handles_no_channels():
    channel = FlakyChannel()
    logs = []
    config = NotificationConfig(local_enabled=False, events=("success",))
    notifier = TicketNotifier(config, channels=[channel], log=logs.append)
    assert notifier.notify_state("blocked") == []
    assert notifier.notify_state("failed") == []
    assert channel.calls == 0
    empty = TicketNotifier(NotificationConfig(local_enabled=False), log=logs.append)
    assert empty.notify_state("success") == []
    assert any("未配置可用通知渠道" in line for line in logs)


def test_notifier_partial_success_keeps_trying_other_channels():
    good = FlakyChannel()
    bad = FlakyChannel(
        always_fail=True,
        error=requests.exceptions.HTTPError(response=FakeResponse(status_code=500)),
    )
    config = NotificationConfig(local_enabled=False, retries=2, backoff_seconds=0)
    notifier = TicketNotifier(config, channels=[bad, good])
    results = notifier.send("标题", "正文")
    assert [(r.channel, r.ok) for r in results] == [("flaky", False), ("flaky", True)]
    assert good.calls == 1


def test_local_channel_uses_osascript_with_escaped_text_and_optional_sound(monkeypatch):
    calls = {}

    def fake_run(args, **kwargs):
        calls["args"] = args
        calls["kwargs"] = kwargs

    monkeypatch.setattr(notify_module.sys, "platform", "darwin")
    monkeypatch.setattr(notify_module.shutil, "which", lambda _name: "/usr/bin/osascript")
    monkeypatch.setattr(notify_module.subprocess, "run", fake_run)
    LocalChannel(sound=True).send('标题"x', "正文\n内容")
    script = calls["args"][2]
    assert calls["kwargs"]["timeout"] == 3.0
    assert 'display notification "正文内容"' in script
    assert 'with title "标题\\"x"' in script
    assert 'sound name "Glass"' in script

    LocalChannel(sound=False).send("标题", "正文")
    assert "sound name" not in calls["args"][2]


def test_local_channel_falls_back_to_terminal_bell(monkeypatch):
    monkeypatch.setattr(notify_module.sys, "platform", "linux")
    bells = []
    monkeypatch.setattr(notify_module, "_terminal_bell", lambda: bells.append(True))
    LocalChannel().send("标题", "正文")
    assert bells == [True]


def test_bark_request_uses_json_metadata_and_timeout(monkeypatch):
    captured = _capture_post(monkeypatch, {"code": 200})
    BarkChannel("bark-token", timeout=(3.0, 5.0)).send("AllCPP 抢票成功", "请付款")
    assert captured["url"].startswith("https://api.day.app/bark-token/")
    assert captured["timeout"] == (3.0, 5.0)
    assert captured["json"]["level"] == "critical"
    assert captured["json"]["volume"] == 10


def test_bark_error_code_and_custom_server(monkeypatch):
    captured = _capture_post(monkeypatch, {"code": 400})
    with pytest.raises(NotificationError, match="400"):
        BarkChannel("https://bark.example", timeout=(3.0, 5.0)).send("标题", "正文")
    assert captured["url"].startswith("https://bark.example/")


def test_serverchan_pushplus_ntfy_telegram_formats(monkeypatch):
    captured = _capture_post(monkeypatch, {"code": 0})
    ServerChanTurboChannel("send-key", timeout=(3.0, 5.0)).send("标题", "正文")
    assert captured["url"] == "https://sctapi.ftqq.com/send-key.send"
    assert captured["json"] == {"title": "标题", "desp": "正文"}

    captured = _capture_post(monkeypatch, {"code": 200})
    PushPlusChannel("push-token", timeout=(3.0, 5.0)).send("标题", "正文")
    assert captured["url"] == "https://www.pushplus.plus/send"
    assert captured["json"]["token"] == "push-token"
    assert captured["json"]["template"] == "txt"

    captured = _capture_post(monkeypatch)
    NtfyChannel(
        "https://ntfy.sh/my-topic", username="alice", password="secret", timeout=(3.0, 5.0)
    ).send("AllCPP 标题", "正文")
    assert captured["url"] == "https://ntfy.sh/my-topic"
    assert captured["data"] == "正文".encode()
    assert "Basic " in captured["headers"]["Authorization"]
    assert base64.b64decode(captured["headers"]["Authorization"].split()[1]) == b"alice:secret"
    assert captured["headers"]["Title"].startswith("=?UTF-8?B?")

    captured = _capture_post(monkeypatch, {"ok": True})
    TelegramChannel(
        "123:token", "456", http_proxy="http://127.0.0.1:8080", timeout=(3.0, 5.0)
    ).send("标题", "正文 <x>")
    assert captured["url"] == "https://api.telegram.org/bot123:token/sendMessage"
    assert captured["json"]["chat_id"] == "456"
    assert "&lt;x&gt;" in captured["json"]["text"]
    assert captured["proxies"] == {
        "http": "http://127.0.0.1:8080",
        "https": "http://127.0.0.1:8080",
    }


def test_telegram_failure_json_raises_safe_error(monkeypatch):
    _capture_post(monkeypatch, {"ok": False, "description": "bad token"})
    with pytest.raises(NotificationError, match="ok=false"):
        TelegramChannel("123:secret", "456", timeout=(3.0, 5.0)).send("标题", "正文")


def test_build_channels_includes_only_configured_providers():
    config = NotificationConfig(
        local_enabled=False,
        bark_token="b",
        serverchan_key="s",
        pushplus_token="p",
        ntfy_url="https://ntfy.sh/topic",
        telegram_bot_token="t",
        telegram_chat_id="c",
    ).normalized()
    channels = build_channels(config)
    assert [channel.channel_id for channel in channels] == [
        "Bark",
        "ServerChanTurbo",
        "PushPlus",
        "Ntfy",
        "Telegram",
    ]
