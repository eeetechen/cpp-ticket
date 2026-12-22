from __future__ import annotations

import json
from pathlib import Path

import pytest

from xiaomang.models import Credentials, TicketProduct, TicketSku
from xiaomang.orders import OrderContext, build_order_payload, extract_order_context

FIXTURES = Path(__file__).parent / "fixtures"


def _product() -> TicketProduct:
    data = json.loads((FIXTURES / "product_onsale.json").read_text(encoding="utf-8"))
    return TicketProduct.from_api(data)


def _sku(product: TicketProduct) -> TicketSku:
    sku = product.find_sku(1782927)
    assert sku is not None
    return sku


def test_extract_context_falls_back_to_product_ticket_info():
    product = _product()
    sku = _sku(product)
    context = extract_order_context(None, product, sku)
    assert context.need_idcard is True
    assert context.idcard_requires >= 1
    assert context.required_viewers(1) >= 1
    assert context.order_type == "0"


def test_extract_context_reads_precheck_fields():
    product = _product()
    sku = _sku(product)
    precheck = {
        "need_idcard": 1,
        "idcard_requires": 1,
        "real_idcard_requires": 2,
        "ticket_info": {
            "id_card_list": [
                {"id": "v1", "true_name": "张三", "card_name": "身份证", "idcard": "4201**********1234"}
            ],
            "user_notes": [{"id": 7, "note": "已选备注"}],
        },
        "order_store_list": [
            {
                "store_id": 7261,
                "store_coupon_info": {"coupon_code_id_str": "-1"},
                "sub_order_list": [
                    {
                        "order_type": 1,
                        "note": "给观众的留言",
                        "custom_note": [{"id": 7}, {"id": 8}],
                    }
                ],
            }
        ],
        "coupon_code_id_str": "-1",
        "packet_code_id": "-1",
        "contact_no": "13800138000",
        "contact_iso_code": "CN",
        "address": {"address_id": 99},
        "id_card": {"id": "id-1", "name": "张三", "status": 0},
    }
    context = extract_order_context(precheck, product, sku)
    assert context.order_type == "1"
    assert context.idcard_requires == 1
    assert context.real_idcard_requires == 2
    assert context.required_viewers(2) == 2
    assert context.id_card_list[0]["true_name"] == "张三"
    assert context.store_coupon[0]["store_id"] == 7261
    assert context.store_coupon[0]["coupon_code_id_str"] == "-1"
    assert context.coupon_code_id_str == "-1"
    assert context.packet_code_id == "-1"
    assert context.contact_no == "13800138000"
    assert context.address_id == 99
    assert context.idcard == "id-1"
    assert context.idname == "张三"
    assert context.user_note_list == ["给观众的留言"]
    assert context.custom_note == [[{"id": 7, "note": "已选备注"}, {"id": 8, "note": ""}]]


def test_build_order_payload_for_realname_ticket():
    product = _product()
    sku = _sku(product)
    credentials = Credentials(
        ticket="t",
        uuid="u",
        device_id="d",
        phone="13800138000",
        session_id="sid",
    )
    context = OrderContext(need_idcard=True, idcard_requires=1)
    payload = build_order_payload(
        product,
        sku,
        goods_num=1,
        viewer_ids=["v1", "v2"],
        credentials=credentials,
        context=context,
        contact_phone="13800138000",
    )
    assert payload["goods_id"] == 279306
    assert payload["sku_id"] == 1782927
    assert payload["goods_num"] == 1
    assert payload["idcard_ids"] == "v1"
    assert payload["contact_no"] == "13800138000"
    assert payload["contact_iso_code"] == "CN"
    assert payload["sessionid"] == "sid"
    assert payload["order_source"] == 8
    assert payload["take_group"] is False
    # H5 sends user_note_list and custom_note (not custom_note_list).
    assert payload["user_note_list"] == [""]
    assert payload["custom_note"] == [[]]
    assert "custom_note_list" not in payload


def test_build_order_payload_requires_enough_viewers():
    product = _product()
    sku = _sku(product)
    credentials = Credentials(ticket="t", uuid="u", device_id="d")
    with pytest.raises(ValueError):
        build_order_payload(
            product,
            sku,
            goods_num=2,
            viewer_ids=["v1"],
            credentials=credentials,
            context=OrderContext(need_idcard=True, idcard_requires=1),
        )


def test_build_order_payload_without_realname_uses_empty_ids():
    product = _product()
    sku = _sku(product)
    credentials = Credentials(ticket="t", uuid="u", device_id="d")
    payload = build_order_payload(
        product,
        sku,
        goods_num=1,
        viewer_ids=["v1"],
        credentials=credentials,
        context=OrderContext(need_idcard=False),
    )
    assert payload["idcard_ids"] == ""
