from __future__ import annotations

import json

import pytest

from cpp_ticket.portable import (
    SCHEMA,
    build_config,
    dump_config,
    load_config,
    validate_config,
)


def sample_config() -> dict:
    return build_config(
        event={
            "id": 7454,
            "name": "COMICUP 33",
            "date": "2026-12-26 ~ 2026-12-27",
            "place": "上海 · 青浦 · 国家会展中心",
        },
        ticket={
            "id": 6525,
            "name": "DAY1 普通票",
            "square": "DAY1",
            "price": 10800,
            "realname_auth": True,
        },
        quantity=2,
        purchaser_ids=["11", 12, 11, 0, "bad"],
        run={
            "start_time": "2026-12-23 18:00:00",
            "interval_ms": 800,
            "duration_minutes": 20,
            "payment_channel": "wechat",
            "submit_at_start": True,
        },
    )


def test_build_config_contains_selection_and_run_settings():
    payload = sample_config()
    assert payload["schema"] == SCHEMA
    assert payload["event"]["id"] == 7454
    assert payload["event"]["url"].endswith("event=7454")
    assert payload["selection"]["ticket_type_id"] == 6525
    assert payload["selection"]["quantity"] == 2
    assert payload["selection"]["purchaser_ids"] == [11, 12]
    assert payload["run"]["start_time"] == "2026-12-23 18:00:00"
    assert payload["run"]["interval_ms"] == 800
    assert payload["run"]["payment_channel"] == "wechat"
    assert "Cookie" in payload["notice"]
    assert payload["run"]["fast_phase_minutes"] == 3.0
    assert payload["run"]["camping_interval_ms"] == 1000
    assert payload["run"]["auto_switch_to_camping"] is True
    assert payload["run"]["max_tickets"] == 0
    assert payload["selection"]["square"] == "DAY1"


def test_build_config_requires_event_and_ticket():
    with pytest.raises(ValueError, match="活动"):
        build_config(event={}, ticket={"id": 1}, quantity=1, purchaser_ids=[])
    with pytest.raises(ValueError, match="票档"):
        build_config(event={"id": 1}, ticket={}, quantity=1, purchaser_ids=[])


def test_build_config_clamps_run_settings():
    payload = build_config(
        event={"id": 1},
        ticket={"id": 2},
        quantity=0,
        purchaser_ids=None,
        run={
            "interval_ms": 1,
            "duration_minutes": 999,
            "payment_channel": "unknown",
            "submit_at_start": 0,
        },
    )
    assert payload["selection"]["quantity"] == 1
    assert payload["selection"]["purchaser_ids"] == []
    assert payload["run"]["interval_ms"] == 250
    assert payload["run"]["duration_minutes"] == 120
    assert payload["run"]["payment_channel"] == "wechat"
    assert payload["run"]["submit_at_start"] is False


def test_dump_and_load_config_roundtrip(tmp_path):
    payload = sample_config()
    path = dump_config(tmp_path / "exports" / "config.json", payload)
    assert path.is_file()
    assert path.stat().st_mode & 0o777 == 0o600
    loaded = load_config(path)
    assert loaded["event"]["id"] == 7454
    assert loaded["selection"]["ticket_type_id"] == 6525
    assert json.loads(path.read_text(encoding="utf-8"))["schema"] == SCHEMA


def test_validate_config_rejects_wrong_schema():
    with pytest.raises(ValueError, match="schema"):
        validate_config({"schema": "other"})
    with pytest.raises(ValueError, match="活动"):
        validate_config({"schema": SCHEMA, "event": {}, "selection": {"ticket_type_id": 1}})
    with pytest.raises(ValueError, match="票档"):
        validate_config({"schema": SCHEMA, "event": {"id": 1}, "selection": {}})


def test_build_config_preserves_zero_fast_phase():
    payload = build_config(
        event={"id": 1},
        ticket={"id": 2},
        quantity=1,
        purchaser_ids=[],
        run={"fast_phase_minutes": 0},
    )
    assert payload["run"]["fast_phase_minutes"] == 0.0
