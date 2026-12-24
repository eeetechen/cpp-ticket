from __future__ import annotations

from cpp_ticket.models import (
    Credentials,
    EventInfo,
    Purchaser,
    RunConfig,
    TicketData,
    TicketType,
    mask_idcard,
    mask_phone,
    parse_time_ms,
)


def test_parse_time_ms_supports_milliseconds_and_beijing_strings():
    assert parse_time_ms(1798020000000) == 1798020000000
    assert parse_time_ms("1798020000") == 1798020000000
    assert parse_time_ms("2026-12-23 18:00:00") == 1798020000000
    assert parse_time_ms("2026-12-23T10:00:00Z") == 1798020000000
    assert parse_time_ms("") is None
    assert parse_time_ms("not-a-time") is None


def test_event_info_from_api():
    event = EventInfo.from_api(
        {
            "id": 7454,
            "name": "COMICUP 33",
            "typeName": "综合同人展",
            "cityName": "上海",
            "areaName": "青浦",
            "enterAddress": "国家会展中心（上海）",
            "enterTime": 1798214400000,
            "endTime": 1798300800000,
            "logoPic": {"picUrl": "/2026/12/test.jpg"},
            "description": "<p>介绍</p>",
        }
    )
    assert event.id == 7454
    assert event.name == "COMICUP 33"
    assert event.place == "上海 · 青浦 · 国家会展中心（上海）"
    assert event.date_range.startswith("2026-12-26 00:00:00")
    assert event.logo_url == "https://imagecdn3.allcpp.cn/upload/2026/12/test.jpg"


def test_ticket_type_label_and_availability():
    ticket = TicketType.from_api(
        {
            "id": 6525,
            "ticketName": "DAY1 普通票",
            "ticketPrice": 10800,
            "remainderNum": 4,
            "purchaseNum": 4,
            "lockNum": 1,
            "sellStartTime": 1798020000000,
            "realnameAuth": True,
            "square": "DAY1",
        }
    )
    assert ticket.price_yuan == "108"
    assert ticket.label == "DAY1 普通票｜¥108｜余票 4｜DAY1｜需实名"
    assert ticket.realname_auth is True
    assert ticket.sale_start_text == "2026-12-23 18:00:00"
    assert ticket.available_for(1, now_ms=1798020000001) is True
    assert ticket.available_for(4, now_ms=1798020000001) is False
    assert ticket.available_for(1, now_ms=1798019999999) is True
    assert ticket.available_for(0, now_ms=1798020000001) is False


def test_ticket_data_find_and_earliest_sale():
    first = TicketType.from_api({"id": 1, "ticketName": "A", "sellStartTime": 2000000000000})
    second = TicketType.from_api({"id": 2, "ticketName": "B", "sellStartTime": 1000000000000})
    data = TicketData(
        event=EventInfo(id=1, name="Event"),
        tickets=[first, second],
        ticket_main={"eventName": "Event"},
    )
    assert data.find(2) is second
    assert data.find(999) is None
    assert data.earliest_start_ms == 1000000000000


def test_purchaser_masks_sensitive_fields():
    purchaser = Purchaser.from_api(
        {
            "id": 7,
            "realname": "张三",
            "idcard": "310101199001011234",
            "mobile": "13800000000",
            "validType": 0,
        }
    )
    assert "张三" in purchaser.label
    assert "310" in purchaser.label
    assert "1234" in purchaser.label
    assert "19900101" not in purchaser.label
    assert "138****0000" in purchaser.label


def test_mask_helpers():
    assert mask_phone("13800000000") == "138****0000"
    assert mask_idcard("310101199001011234").startswith("310")
    assert mask_idcard("") == "未提供证件号"


def test_credentials_roundtrip_and_token_cookie():
    credentials = Credentials(
        token="tok",
        account="13800000000",
        cookies={"JSESSIONID": "sid"},
        user_id=42,
        nickname="N",
        account_status=1,
    )
    restored = Credentials.from_dict(credentials.to_dict())
    assert restored.token == "tok"
    assert restored.cookies["token"] == "tok"
    assert restored.cookies["JSESSIONID"] == "sid"
    assert restored.jsessionid == "sid"
    assert restored.is_logged_in is True
    assert "已登录" in restored.safe_summary()


def test_run_config_normalization():
    config = RunConfig(
        event_id="7454",
        ticket_type_id="6525",
        count=99,
        purchaser_ids=["3", 3, 4, 0],
        interval_ms=10,
        duration_minutes=999,
        payment_channel="unknown",
        submit_at_start=0,
        square=" DAY1 ",
        fast_phase_minutes=999,
        camping_interval_ms=10,
        auto_switch_to_camping=False,
        jitter_ratio=2,
        max_tickets=999,
        auto_open_payment=True,
    ).normalized()
    assert config.event_id == 7454
    assert config.ticket_type_id == 6525
    assert config.count == 4
    assert config.purchaser_ids == [3, 4]
    assert config.interval_ms == 250
    assert config.duration_minutes == 120
    assert config.payment_channel == "wechat"
    assert config.submit_at_start is False
    assert config.square == "DAY1"
    assert config.fast_phase_minutes == 60
    assert config.camping_interval_ms == 500
    assert config.auto_switch_to_camping is False
    assert config.skip_fast_phase is True
    assert config.jitter_ratio == 1
    assert config.max_tickets == 100
    assert config.auto_open_payment is True
    restored = RunConfig.from_dict(config.to_dict()).normalized()
    assert restored.group_key == "7454:DAY1"
    assert restored.skip_fast_phase is True


def test_run_config_preserves_zero_fast_phase():
    config = RunConfig(event_id=7454, ticket_type_id=6525, fast_phase_minutes=0).normalized()
    restored = RunConfig.from_dict(config.to_dict()).normalized()
    assert config.fast_phase_minutes == 0
    assert restored.fast_phase_minutes == 0
