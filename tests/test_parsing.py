from __future__ import annotations

import pytest

from cpp_ticket.parsing import parse_event_id


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("7454", 7454),
        ("https://cp.allcpp.cn/#/ticket/detail?event=7454", 7454),
        ("https://cp.allcpp.cn/#/ticket/detail?event=7454&t=2033", 7454),
        ("https://www.allcpp.cn/allcpp/event/eventMain.do?eventMainId=7454", 7454),
        ("https://www.allcpp.cn/m/event/eventMain.do?eventMainId=7166", 7166),
        ("https://www.allcpp.cn/allcpp/event/eventMain.do?id=5000", 5000),
        ("https://www.allcpp.cn/allcpp/event/eventMain.do?event_id=5000", 5000),
    ],
)
def test_parse_event_id(value: str, expected: int):
    assert parse_event_id(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "not-a-url",
        "https://cp.allcpp.cn/#/ticket/detail",
        "https://example.com/something",
        "0",
    ],
)
def test_parse_event_id_rejects_invalid(value: str):
    with pytest.raises(ValueError):
        parse_event_id(value)
