from __future__ import annotations

import json
from pathlib import Path

import pytest

from xiaomang.portable import (
    SCHEMA,
    build_config,
    dump_config,
    import_config,
    load_config,
    product_from_config,
    validate_config,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _product():
    from xiaomang.models import TicketProduct

    data = json.loads((FIXTURES / "product_onsale.json").read_text(encoding="utf-8"))
    return TicketProduct.from_api(data)


def _run_dict() -> dict:
    return {
        "start_time": "2026-12-31 20:00:00",
        "interval_ms": 800,
        "duration_minutes": 20,
        "order_mode": "auto",
        "submit_at_start": True,
        "auto_payment": True,
        "contact_phone": "13800138000",
        "contact_iso_code": "CN",
        "order_note": "",
    }


def test_build_contains_event_tiers_selection_and_run(tmp_path):
    product = _product()
    payload = build_config(
        product,
        sku_id=1782927,
        goods_num=2,
        viewer_ids=["v1", "v2"],
        run=_run_dict(),
    )
    assert payload["schema"] == SCHEMA
    assert payload["event"]["goods_id"] == 279306
    assert payload["event"]["goods_name"].startswith("【益阳】")
    assert len(payload["event"]["raw"]["sku_list"]) == 3
    assert payload["selection"] == {
        "sku_id": 1782927,
        "goods_num": 2,
        "viewer_ids": ["v1", "v2"],
    }
    assert payload["run"]["start_time"] == "2026-12-31 20:00:00"
    assert payload["run"]["interval_ms"] == 800

    path = dump_config(tmp_path / "cfg.json", payload)
    loaded = load_config(path)
    assert loaded["schema"] == SCHEMA
    # file is human readable UTF-8 JSON
    text = path.read_text(encoding="utf-8")
    assert "逆光声临" in text
    json.loads(text)


def test_roundtrip_rebuilds_product_and_config(tmp_path):
    product = _product()
    payload = build_config(
        product,
        sku_id="1782927",
        goods_num=1,
        viewer_ids=[],
        run=_run_dict(),
    )
    path = dump_config(tmp_path / "cfg.json", payload)
    cfg = import_config(path)

    assert cfg.goods_id == 279306
    assert cfg.sku_id == 1782927
    assert cfg.goods_num == 1
    assert cfg.viewer_ids == []
    assert cfg.run["order_mode"] == "auto"

    rebuilt = cfg.product
    assert rebuilt.is_ticket
    assert rebuilt.goods_name == product.goods_name
    assert len(rebuilt.skus) == len(product.skus)
    assert rebuilt.find_sku(1782927) is not None
    assert product_from_config(payload).goods_id == 279306


def test_import_without_run_section_uses_defaults(tmp_path):
    product = _product()
    payload = build_config(
        product,
        sku_id=1782927,
        goods_num=1,
        viewer_ids=None,
    )
    assert payload["run"] == {}
    path = dump_config(tmp_path / "cfg.json", payload)
    cfg = import_config(path)
    assert cfg.run == {}


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d: d.update(schema="other/config"), "schema"),
        (lambda d: d.pop("event"), "演出信息"),
        (lambda d: d["event"].pop("raw"), "演出信息"),
        (lambda d: d["event"].pop("goods_id"), "商品 ID"),
        (lambda d: d.pop("selection"), "票档选择"),
        (lambda d: d["selection"].update(sku_id="abc"), "sku_id"),
        (lambda d: d["selection"].update(sku_id=0), "sku_id"),
    ],
)
def test_validate_rejects_broken_configs(tmp_path, mutate, message):
    product = _product()
    payload = build_config(
        product, sku_id=1782927, goods_num=1, viewer_ids=None
    )
    mutate(payload)
    with pytest.raises(ValueError, match=message):
        validate_config(payload)


def test_load_rejects_non_json_and_non_object(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON"):
        load_config(bad)

    arr = tmp_path / "arr.json"
    arr.write_text("[1,2,3]", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON 对象"):
        load_config(arr)

    missing = tmp_path / "missing.json"
    with pytest.raises(ValueError, match="无法读取"):
        load_config(missing)


def test_build_requires_sku():
    with pytest.raises(ValueError, match="票档"):
        build_config(_product(), sku_id="", goods_num=1, viewer_ids=None)
