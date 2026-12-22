from __future__ import annotations

import pytest

from xiaomang.parsing import parse_event_link


@pytest.mark.parametrize(
    "value, expected",
    [
        ("279306", (279306, None)),
        (" 279306 ", (279306, None)),
        ("https://xm.mgtv.com/shop/detail/279306.html?isHideNavBar=1", (279306, None)),
        ("https://m.ecom.mgtv.com/good-detail/279306?show_sku_id=1782927", (279306, 1782927)),
        ("https://m.ecom.mgtv.com/good-detail/279306?goodsId=279306&sku_id=1782927", (279306, 1782927)),
        ("https://example.com/x?goodsId=279306&skuId=1782926", (279306, 1782926)),
    ],
)
def test_parse_event_link(value, expected):
    assert parse_event_link(value) == expected


@pytest.mark.parametrize("value", ["", "hello", "https://example.com/no-id"])
def test_parse_event_link_rejects_invalid(value):
    with pytest.raises(ValueError):
        parse_event_link(value)
