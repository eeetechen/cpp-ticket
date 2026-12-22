from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from xiaomang.exceptions import XiaomangError, XiaomangNetworkError
from xiaomang.models import Credentials, TicketProduct, parse_order_details
from xiaomang.runner import (
    CN_TZ,
    RunConfig,
    TicketRunner,
    parse_start_time,
)
from xiaomang.store import CredentialStore

FIXTURES = Path(__file__).parent / "fixtures"


def _product() -> TicketProduct:
    data = json.loads((FIXTURES / "product_onsale.json").read_text(encoding="utf-8"))
    return TicketProduct.from_api(data)


class FakeClient:
    def __init__(self, product: TicketProduct) -> None:
        self.credentials = Credentials(
            ticket="ticket",
            uuid="user-uuid",
            device_id="device-id",
            phone="13800138000",
            session_id="sid",
        )
        self.product = product
        self.queue_result = {
            "order_status": 0,
            "order_result": {
                "code": 200,
                "data": {
                    "order_list": [{"order_id_str": "order-1"}],
                    "forder_id_str": "forder-1",
                    "pay_price": 48000,
                },
            },
        }
        self.direct_result = {
            "order_list": [{"order_id_str": "order-direct"}],
            "forder_id_str": "forder-direct",
            "pay_price": 48000,
        }
        self.queue_errors: list[Exception] = []
        self.direct_calls = 0
        self.queue_calls = 0
        self.check_calls = 0
        self.payment_channels_result: list = []
        self.queue_queries: list[dict] = []

    def sync_time(self) -> int:
        return 1797924800000

    def server_now_ms(self) -> float:
        return 1797924800000.0

    def refresh_user_config(self) -> dict:
        return {}

    def get_product(self, goods_id) -> TicketProduct:
        return self.product

    def check_order(self, goods_id, sku_id, goods_num=1, **kwargs) -> dict:
        self.check_calls += 1
        return {}

    def create_queue_order(self, payload, client_order_type=0) -> dict:
        self.queue_calls += 1
        if self.queue_errors:
            raise self.queue_errors.pop(0)
        return dict(self.queue_result)

    def create_direct_order(self, payload, client_order_type=0) -> dict:
        self.direct_calls += 1
        return dict(self.direct_result)

    def query_order_task(self, task_id) -> dict:
        self.queue_queries.append({"task_id": task_id})
        return dict(self.queue_result)

    def parse_order(self, data):
        return parse_order_details(data)

    def unwrap(self, payload, *, context=""):
        if payload.get("code") != 200:
            raise XiaomangError(
                str(payload.get("msg") or "接口失败"), code=payload.get("code")
            )
        return payload.get("data")

    def payment_channels(self, forder_id):
        return list(self.payment_channels_result)

    def capture_session(self) -> Credentials:
        return self.credentials


def _config(**overrides) -> RunConfig:
    values = dict(
        goods_id=279306,
        sku_id=1782927,
        goods_num=1,
        viewer_ids=["viewer-1"],
        start_time="",
        interval_ms=100,
        duration_minutes=1,
        order_mode="auto",
        submit_at_start=True,
        auto_payment=False,
        contact_phone="13800138000",
    )
    values.update(overrides)
    return RunConfig(**values)


def _run(client: FakeClient, tmp_path, **overrides):
    store = CredentialStore(tmp_path)
    store.save(client.credentials)
    runner = TicketRunner(
        _config(**overrides),
        client,
        store,
        log=lambda message: None,
        stop_event=__import__("threading").Event(),
    )
    return runner.run()


def test_runner_success_via_queue(tmp_path):
    client = FakeClient(_product())
    result = _run(client, tmp_path)
    assert result.success
    assert result.state == "success"
    assert result.order is not None
    assert result.order.order_id == "order-1"
    assert result.order.forder_id == "forder-1"
    assert client.queue_calls == 1
    assert client.direct_calls == 0
    assert client.check_calls == 1


def test_runner_falls_back_to_direct_on_queue_10000(tmp_path):
    client = FakeClient(_product())
    client.queue_result = {"order_status": 10000}
    result = _run(client, tmp_path)
    assert result.success
    assert result.order is not None
    assert result.order.order_id == "order-direct"
    assert client.queue_calls == 1
    assert client.direct_calls == 1


def test_runner_does_not_retry_an_ambiguous_network_failure(tmp_path):
    client = FakeClient(_product())
    client.queue_errors = [XiaomangNetworkError("网络中断")]
    with pytest.raises(XiaomangNetworkError):
        _run(client, tmp_path)
    assert client.queue_calls == 1
    assert client.direct_calls == 0


def test_runner_requires_viewers(tmp_path):
    client = FakeClient(_product())
    with pytest.raises(XiaomangError):
        _run(client, tmp_path, viewer_ids=[])


def test_parse_start_time_uses_beijing_time():
    parsed = parse_start_time("2026-12-31 20:00:00")
    assert parsed == datetime(2026, 12, 31, 12, 0, tzinfo=UTC).timestamp() * 1000
    informed = datetime.fromtimestamp(parsed / 1000, CN_TZ)
    assert informed.hour == 20
    assert parse_start_time("") is None
    with pytest.raises(ValueError):
        parse_start_time("not-a-time")


def test_queue_poll_completion(tmp_path, monkeypatch):
    client = FakeClient(_product())
    client.queue_result = {
        "order_status": 2,
        "task_id": "task-1",
        "poll_interval": 100,
    }
    # Replace the poll result sequence: first response is still queued, second
    # returns the final order.
    calls = {"count": 0}
    final = {
        "order_status": 0,
        "order_result": {
            "code": 200,
            "data": {
                "order_list": [{"order_id_str": "order-polled"}],
                "forder_id_str": "forder-polled",
                "pay_price": 48000,
            },
        },
    }

    def query(task_id):
        calls["count"] += 1
        if calls["count"] == 1:
            return {"order_status": 2, "task_id": task_id, "poll_interval": 100}
        return final

    client.query_order_task = query  # type: ignore[method-assign]
    import xiaomang.runner as runner_module

    monkeypatch.setattr(runner_module.time, "sleep", lambda _seconds: None)
    result = _run(client, tmp_path)
    assert result.success
    assert result.order is not None
    assert result.order.order_id == "order-polled"
    assert calls["count"] == 2
