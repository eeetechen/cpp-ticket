from __future__ import annotations

import json
from pathlib import Path

from xiaomang.models import TicketProduct, parse_order_details

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_ticket_product_parsing_and_availability():
    product = TicketProduct.from_api(_load("product_onsale.json"))
    assert product.is_ticket
    assert product.goods_name.startswith("【益阳】")
    assert product.goods_id == 279306
    assert len(product.skus) == 3
    assert product.realname_required
    assert product.available_skus()
    sku = product.find_sku(1782927)
    assert sku is not None
    assert sku.title == "2027.01.17 周末 19:00 / 看台480元"
    assert sku.price_yuan == "480"
    assert sku.is_available(product.status)
    assert "内场780元" in product.describe()


def test_sold_out_ticket_is_not_available():
    product = TicketProduct.from_api(_load("product_soldout.json"))
    assert product.is_ticket
    assert product.status == -2
    assert not product.available_skus()
    assert all(sku.buy_limit_count == 0 for sku in product.skus)
    assert "无货" in product.skus[0].store_count_text


def test_order_response_wrappers():
    direct = {
        "order_list": [{"order_id_str": "O-1"}],
        "forder_id_str": "F-1",
        "pay_price": 48000,
    }
    parsed = parse_order_details(direct)
    assert parsed.order_id == "O-1"
    assert parsed.forder_id == "F-1"
    assert parsed.pay_price == 48000
    assert parsed.order_detail_url.endswith("/order-detail/O-1?forder_id=F-1")

    nested = {"code": 200, "data": direct}
    assert parse_order_details(nested).order_id == "O-1"
    assert parse_order_details(None).order_id == ""


def test_sale_start_from_absolute_online_time_ms():
    data = _load("product_onsale.json")
    data["online_time_ms"] = 1798718400000  # 2026-12-31 20:00:00 +08:00
    product = TicketProduct.from_api(data)
    assert product.sale_start_ms() == 1798718400000
    assert product.format_sale_start(1798718400000) == "2026-12-31 20:00:00"
    assert "2026-12-31 20:00:00" in product.describe()


def test_sale_start_from_seconds_payload_variant():
    data = _load("product_onsale.json")
    data["online_time_ms"] = 1798718400  # seconds instead of ms
    product = TicketProduct.from_api(data)
    assert product.sale_start_ms() == 1798718400000


def test_sale_start_from_status_countdown():
    data = _load("product_onsale.json")
    data["status"] = -4
    data["online_time_sec"] = 300
    data["server_time_int"] = 1798718100000
    data.pop("online_time_ms", None)
    product = TicketProduct.from_api(data)
    assert product.sale_start_ms() == 1798718100000 + 300 * 1000


def test_sale_start_none_when_already_on_sale():
    product = TicketProduct.from_api(_load("product_onsale.json"))
    assert product.sale_start_ms() is None
    assert "开售时间" not in product.describe()
