from __future__ import annotations

import pytest

from cpp_ticket.failure import (
    AUTH,
    CHALLENGE,
    EXISTING_ORDER,
    LIMIT,
    NOT_STARTED,
    RATE_LIMIT,
    RETRY,
    SOLD_OUT,
    TERMINAL,
    classify_message,
)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("当前渠道暂不支持下单", RETRY),
        ("通道拥挤，请稍后再试", RATE_LIMIT),
        ("该票开票时间未到哦！", NOT_STARTED),
        ("请完成人机校验", CHALLENGE),
        ("请先完成答题", CHALLENGE),
        ("请先登录", AUTH),
        ("有尚未完成订单", EXISTING_ORDER),
        ("重复购买", EXISTING_ORDER),
        ("已购买", LIMIT),
        ("库存不足", SOLD_OUT),
        ("不支持购买", TERMINAL),
        ("活动已结束", TERMINAL),
        ("系统繁忙，请稍后再试", RATE_LIMIT),
        ("未知错误", RETRY),
    ],
)
def test_classify_message(message: str, expected: str):
    assert classify_message(message) == expected
