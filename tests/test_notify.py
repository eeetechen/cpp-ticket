from __future__ import annotations

from cpp_ticket.notify import NotifierConfig


class FakeResponse:
    def raise_for_status(self):
        return None


def test_disabled_notifier_returns_empty():
    assert NotifierConfig().notify("title", "body") == []


def test_serverchan_and_webhook_payloads(monkeypatch):
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setattr("cpp_ticket.notify.requests.post", fake_post)
    config = NotifierConfig(
        serverchan_key="SCT123",
        webhook_url="https://example.com/hook",
        backoff_seconds=0,
    )
    results = config.notify("CPP抢票成功", "订单 123", url="https://example.com/order")
    assert [r.channel for r in results] == ["serverchan", "webhook"]
    assert all(r.ok for r in results)
    assert calls[0][0] == "https://sctapi.ftqq.com/SCT123.send"
    assert calls[0][1]["json"]["title"] == "CPP抢票成功"
    assert calls[1][0] == "https://example.com/hook"
    assert calls[1][1]["json"]["event"] == "cpp_ticket_success"


def test_notifier_retries_and_contains_failures(monkeypatch):
    attempts = {"n": 0}

    def fake_post(url, **kwargs):
        attempts["n"] += 1
        if attempts["n"] < 2:
            raise RuntimeError("temporary failure")
        return FakeResponse()

    monkeypatch.setattr("cpp_ticket.notify.requests.post", fake_post)
    config = NotifierConfig(
        pushplus_token="token",
        retries=2,
        backoff_seconds=0,
    )
    results = config.notify("title", "body")
    assert attempts["n"] == 2
    assert results[0].channel == "pushplus"
    assert results[0].ok is True


def test_telegram_payload_escapes_html(monkeypatch):
    payload = {}

    def fake_post(url, **kwargs):
        payload["url"] = url
        payload.update(kwargs["json"])
        return FakeResponse()

    monkeypatch.setattr("cpp_ticket.notify.requests.post", fake_post)
    config = NotifierConfig(
        telegram_bot_token="bot-token",
        telegram_chat_id="42",
        backoff_seconds=0,
    )
    results = config.notify("A & B", "<x>", url="https://example.com/?a=1&b=2")
    assert results[0].ok is True
    assert "A &amp; B" in payload["text"]
    assert "&lt;x&gt;" in payload["text"]
    assert "https://api.telegram.org/botbot-token/sendMessage" in payload["url"]
    assert payload["chat_id"] == "42"
