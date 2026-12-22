"""Small parsers for user supplied links and ids."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse


def parse_event_link(value: str) -> tuple[int, int | None]:
    """Return ``(goods_id, sku_id)`` from a number or Xiaomang URL.

    A bare number is accepted as a goods id.  It does not return a sku id.
    """

    text = (value or "").strip()
    if not text:
        raise ValueError("请填写小芒商品 ID 或链接")
    if text.isdigit():
        return int(text), None

    parsed = urlparse(text)
    query = parse_qs(parsed.query)

    def first_query(*keys: str) -> str:
        for key in keys:
            values = query.get(key)
            if values and values[0].strip().isdigit():
                return values[0].strip()
        return ""

    goods_text = first_query("goodsId", "goods_id", "id")
    sku_text = first_query("show_sku_id", "sku_id", "skuId")

    if not goods_text:
        match = re.search(r"/(?:good|shop)-?detail/(?:(\d+))", text)
        if not match:
            match = re.search(r"/shop/detail/(\d+)(?:\.html)?", text)
        if not match:
            match = re.search(r"/good-detail/(\d+)", text)
        if match:
            goods_text = match.group(1)
    if not goods_text:
        match = re.search(r"(?:goodsId|goods_id)[=:](\d+)", text)
        if match:
            goods_text = match.group(1)
    if not goods_text:
        raise ValueError("无法从输入中识别商品 ID")
    return int(goods_text), int(sku_text) if sku_text else None


__all__ = ["parse_event_link"]
