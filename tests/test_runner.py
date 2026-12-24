from __future__ import annotations

import json
import stat
import threading
import time

from cpp_ticket.exceptions import (
    CppApiError,
    CppChallengeError,
    CppNetworkError,
    CppSoldOutError,
)
from cpp_ticket.models import (
    Credentials,
    EventInfo,
    OrderReceipt,
    RunConfig,
    TicketData,
    TicketType,
)
from cpp_ticket.runner import RunManager, TicketRunner, parse_start_time
from cpp_ticket.store import CredentialStore


def make_ticket(**overrides) -> TicketType:
    payload = {
        "id": 6525,
        "ticketName": "DAY1 普通票",
        "ticketPrice": 10800,
        "remainderNum": 4,
        "purchaseNum": 4,
        "lockNum": 0,
        "realnameAuth": False,
        "sellStartTime": None,
        "square": "DAY1",
    }
    payload.update(overrides)
    return TicketType.from_api(payload)


class FakeClient:
    def __init__(
        self,
        tickets: list[TicketType] | None = None,
        *,
        ticket_responses: list[list[TicketType]] | None = None,
        purchase_side_effects: list[object] | None = None,
        receipt: OrderReceipt | None = None,
    ) -> None:
        self.credentials = Credentials(
            token="tok",
            cookies={"token": "tok", "JSESSIONID": "sid"},
            user_id=42,
            account_status=1,
            verified=True,
        )
        self.tickets = tickets or [make_ticket()]
        self.ticket_responses = list(ticket_responses or [])
        self.purchase_side_effects = list(purchase_side_effects or [])
        self.receipt = receipt or OrderReceipt(
            channel="wechat", order_id=1001, order_code="weixin://pay/test"
        )
        self.attempts = 0
        self.protocol = "web"
        self.presence_calls = 0

    def sync_user(self):
        return self.credentials

    def now(self) -> float:
        return time.time()

    def get_ticket_data(self, event_id: int) -> TicketData:
        if self.ticket_responses:
            tickets = self.ticket_responses.pop(0)
        else:
            tickets = self.tickets
        return TicketData(
            event=EventInfo(id=event_id, name="COMICUP 33"),
            tickets=tickets,
            ticket_main={"eventName": "COMICUP 33"},
        )

    def purchase(self, ticket, **kwargs):
        self.attempts += 1
        if self.purchase_side_effects:
            effect = self.purchase_side_effects.pop(0)
            if isinstance(effect, BaseException):
                raise effect
            return effect
        return self.receipt

    def sync_order_presence(self, order_id: int):
        self.presence_calls += 1
        return {"id": order_id}


def run_config(**overrides) -> RunConfig:
    payload = {
        "event_id": 7454,
        "ticket_type_id": 6525,
        "count": 1,
        "purchaser_ids": [],
        "interval_ms": 250,
        "duration_minutes": 1,
        "payment_channel": "wechat",
        "submit_at_start": True,
    }
    payload.update(overrides)
    return RunConfig(**payload)


def run_ticket(client: FakeClient, config: RunConfig, tmp_path, logs=None):
    logs = logs if logs is not None else []
    runner = TicketRunner(
        config,
        client,
        CredentialStore(tmp_path),
        log=logs.append,
        stop_event=threading.Event(),
    )
    return runner.run(), logs


def test_immediate_success_generates_qr(tmp_path):
    client = FakeClient()
    result, logs = run_ticket(client, run_config(), tmp_path)
    assert result.success is True
    assert result.state == "success"
    assert result.attempts == 1
    assert client.attempts == 1
    assert result.order_id == 1001
    assert result.qr_path
    assert (tmp_path / "pay").is_dir()
    assert any("下单成功" in line for line in logs)


def test_alipay_success_writes_html(tmp_path):
    receipt = OrderReceipt(
        channel="alipay",
        order_id=1002,
        pay_html="<form action='https://alipay.example/pay'></form>",
    )
    client = FakeClient(receipt=receipt)
    result, _ = run_ticket(client, run_config(payment_channel="alipay"), tmp_path)
    assert result.success is True
    assert result.pay_html_path
    assert "<form" in (tmp_path / "pay" / "alipay_1002.html").read_text(encoding="utf-8")


def test_native_app_success_saves_private_payment_handoff_without_logging_payload(tmp_path):
    secret = "alipay_sdk=PRIVATE_PAYMENT_MATERIAL&sign=secret"
    receipt = OrderReceipt(
        channel="alipay",
        order_id=4321,
        pay_payload=secret,
        raw={"orderInfo": secret, "orderId": "4321"},
    )
    client = FakeClient(receipt=receipt)
    client.protocol = "app"
    result, logs = run_ticket(client, run_config(payment_channel="alipay"), tmp_path)

    assert result.success is True
    assert result.state == "success"
    assert result.order_id == 4321
    assert result.payment_file
    payment_file = tmp_path / "pay" / "app_order_4321.json"
    assert result.payment_file == str(payment_file)
    assert stat.S_IMODE(payment_file.stat().st_mode) == 0o600
    saved = json.loads(payment_file.read_text(encoding="utf-8"))
    assert saved["protocol"] == "app-ios"
    assert saved["order_info"] == secret
    assert saved["raw"]["orderInfo"] == secret
    assert saved["order_id"] == 4321
    joined_logs = "\n".join(logs)
    assert "原生 App 下单成功" in joined_logs
    assert "官方 CPP App" in joined_logs
    assert "待付款" in joined_logs
    assert secret not in joined_logs
    assert "PRIVATE_PAYMENT_MATERIAL" not in repr(result)
    assert client.presence_calls == 0


def test_sold_out_then_success_retries(tmp_path):
    client = FakeClient(
        purchase_side_effects=[
            CppSoldOutError("库存不足"),
            OrderReceipt(channel="wechat", order_id=1003, order_code="weixin://pay"),
        ]
    )
    result, _ = run_ticket(client, run_config(), tmp_path)
    assert result.success is True
    assert result.attempts == 2
    assert client.attempts == 2


def test_generic_api_error_retries(tmp_path):
    client = FakeClient(
        purchase_side_effects=[
            CppApiError("系统繁忙，请稍后再试"),
            OrderReceipt(channel="wechat", order_id=1004, order_code="weixin://pay"),
        ]
    )
    result, _ = run_ticket(client, run_config(), tmp_path)
    assert result.success is True
    assert result.attempts == 2


def test_channel_not_supported_at_open_is_retried(tmp_path):
    client = FakeClient(
        purchase_side_effects=[
            CppApiError("当前渠道暂不支持下单"),
            OrderReceipt(channel="wechat", order_id=1006, order_code="weixin://pay"),
        ]
    )
    result, _ = run_ticket(client, run_config(), tmp_path)
    assert result.success is True
    assert result.attempts == 2
    assert client.attempts == 2


def test_challenge_stops(tmp_path):
    client = FakeClient(purchase_side_effects=[CppChallengeError("请完成人机校验")])
    result, _ = run_ticket(client, run_config(), tmp_path)
    assert result.success is False
    assert result.state == "blocked"
    assert result.attempts == 1
    assert client.attempts == 1
    assert "不会绕过" in result.message


def test_account_that_needs_quiz_stops(tmp_path):
    client = FakeClient()
    client.credentials.account_status = 2
    result, _ = run_ticket(client, run_config(), tmp_path)
    assert result.success is False
    assert result.state == "blocked"
    assert result.attempts == 0
    assert "答题" in result.message


def test_uncertain_network_error_stops_without_retry(tmp_path):
    client = FakeClient(purchase_side_effects=[CppNetworkError("读取超时", uncertain=True)])
    result, _ = run_ticket(client, run_config(), tmp_path)
    assert result.success is False
    assert result.state == "uncertain"
    assert result.uncertain is True
    assert result.attempts == 1
    assert client.attempts == 1
    assert "待付款" in result.message


def test_uncertain_protocol_error_stops_without_retry(tmp_path):
    from cpp_ticket.exceptions import CppProtocolError

    client = FakeClient(purchase_side_effects=[CppProtocolError("下单响应不明确", uncertain=True)])
    result, _ = run_ticket(client, run_config(payment_channel="alipay"), tmp_path)
    assert result.success is False
    assert result.state == "uncertain"
    assert result.uncertain is True
    assert result.attempts == 1
    assert client.attempts == 1
    assert "待付款" in result.message


def test_connect_timeout_is_retried(tmp_path):
    client = FakeClient(
        purchase_side_effects=[
            CppNetworkError("连接超时（请求未发出）", uncertain=False),
            OrderReceipt(channel="wechat", order_id=1005, order_code="weixin://pay"),
        ]
    )
    result, _ = run_ticket(client, run_config(), tmp_path)
    assert result.success is True
    assert result.attempts == 2


def test_realname_ticket_requires_matching_purchasers(tmp_path):
    client = FakeClient(tickets=[make_ticket(realnameAuth=True)])
    result, _ = run_ticket(client, run_config(), tmp_path)
    assert result.success is False
    assert result.state == "failed"
    assert result.attempts == 0
    assert "购票人" in result.message


def test_rate_limit_backoff_is_exponential_and_capped(tmp_path):
    class RecordingStop:
        def __init__(self):
            self.waits = []

        def is_set(self):
            return False

        def wait(self, seconds):
            self.waits.append(seconds)
            return False

    stop = RecordingStop()
    runner = TicketRunner(
        run_config(),
        FakeClient(),
        CredentialStore(tmp_path),
        log=lambda _line: None,
        stop_event=stop,
    )
    for _ in range(6):
        runner._backoff()
    assert stop.waits == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    runner._reset_backoff()
    runner._backoff()
    assert stop.waits[-1] == 2.0


def test_restock_mode_polls_until_ticket_available(tmp_path):
    client = FakeClient(
        ticket_responses=[
            [make_ticket(remainderNum=0)],
            [make_ticket(remainderNum=1)],
        ]
    )
    result, _ = run_ticket(
        client,
        run_config(submit_at_start=False),
        tmp_path,
    )
    assert result.success is True
    assert result.attempts == 1
    assert client.attempts == 1


def test_parse_start_time_rejects_bad_format():
    assert parse_start_time("2026-12-23 18:00:00") == 1798020000000
    try:
        parse_start_time("tomorrow")
    except ValueError as exc:
        assert "开售时间" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValueError")


def test_run_manager_reports_success(tmp_path):
    manager = RunManager(CredentialStore(tmp_path))
    manager.start(run_config(), FakeClient())
    deadline = time.monotonic() + 3
    while manager.is_running and time.monotonic() < deadline:
        time.sleep(0.02)
    snapshot = manager.snapshot()
    assert snapshot.state == "success"
    assert snapshot.result is not None and snapshot.result.success is True
    assert "流程结束" in snapshot.logs
