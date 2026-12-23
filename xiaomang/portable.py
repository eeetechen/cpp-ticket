"""Export/import of event, ticket-tier and run configuration (JSON).

The exported file embeds the full product API payload (``event.raw``) plus the
selected ticket tier, viewer ids and run settings, so a configuration can be
restored later or moved to another machine even when the network or the
original sale page is unavailable.  Import prefers a live re-fetch of the
product and falls back to the embedded snapshot.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import TicketProduct

SCHEMA = "xiaomang-ticket/config"
VERSION = 1
CN_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


def build_config(
    product: TicketProduct,
    *,
    sku_id: int | str,
    goods_num: int,
    viewer_ids: list[str] | None,
    run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an exportable configuration payload for *product*."""

    if not product.goods_id:
        raise ValueError("商品信息不完整，无法导出")
    try:
        sku = int(str(sku_id).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("请先选择票档再导出") from exc
    if sku <= 0:
        raise ValueError("请先选择票档再导出")
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "exported_at": datetime.now(CN_TZ).isoformat(timespec="seconds"),
        "event": {
            "goods_id": product.goods_id,
            "goods_name": product.goods_name,
            "sale_start_ms": product.sale_start_ms(),
            "raw": product.raw,
        },
        "selection": {
            "sku_id": sku,
            "goods_num": max(1, int(goods_num or 1)),
            "viewer_ids": [str(value) for value in (viewer_ids or [])],
        },
        "run": dict(run or {}),
    }


def validate_config(data: Any) -> dict[str, Any]:
    """Validate and normalize an imported payload; raises ``ValueError``."""

    if not isinstance(data, dict):
        raise ValueError("配置文件不是 JSON 对象")
    if data.get("schema") != SCHEMA:
        raise ValueError("不是小芒抢票助手的配置文件（schema 不匹配）")

    event = data.get("event")
    if not isinstance(event, dict) or not isinstance(event.get("raw"), dict):
        raise ValueError("配置缺少演出信息（event.raw）")
    if not event.get("goods_id"):
        raise ValueError("配置缺少商品 ID")

    selection = data.get("selection")
    if not isinstance(selection, dict):
        raise ValueError("配置缺少票档选择（selection）")
    try:
        selection["sku_id"] = int(selection.get("sku_id"))
    except (TypeError, ValueError) as exc:
        raise ValueError("配置中的票档 sku_id 无效") from exc
    if selection["sku_id"] <= 0:
        raise ValueError("配置中的票档 sku_id 无效")
    try:
        selection["goods_num"] = max(1, int(selection.get("goods_num") or 1))
    except (TypeError, ValueError) as exc:
        raise ValueError("配置中的购票数量无效") from exc
    viewer_ids = selection.get("viewer_ids")
    selection["viewer_ids"] = (
        [str(value) for value in viewer_ids] if isinstance(viewer_ids, list) else []
    )

    run = data.get("run")
    data["run"] = dict(run) if isinstance(run, dict) else {}
    return data


def product_from_config(data: dict[str, Any]) -> TicketProduct:
    """Rebuild the ticket product from the embedded snapshot."""

    return TicketProduct.from_api(data["event"]["raw"])


def dump_config(path: str | Path, payload: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def load_config(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"无法读取配置文件：{exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ValueError("配置文件不是合法的 JSON") from exc
    return validate_config(data)


@dataclass(slots=True)
class ImportedConfig:
    """Convenience view over a validated configuration payload."""

    data: dict[str, Any]

    @property
    def goods_id(self) -> int:
        return int(self.data["event"]["goods_id"])

    @property
    def sku_id(self) -> int:
        return int(self.data["selection"]["sku_id"])

    @property
    def goods_num(self) -> int:
        return int(self.data["selection"]["goods_num"])

    @property
    def viewer_ids(self) -> list[str]:
        return list(self.data["selection"]["viewer_ids"])

    @property
    def run(self) -> dict[str, Any]:
        return dict(self.data.get("run") or {})

    @property
    def product(self) -> TicketProduct:
        return product_from_config(self.data)


def import_config(path: str | Path) -> ImportedConfig:
    return ImportedConfig(load_config(path))


__all__ = [
    "CN_TZ",
    "SCHEMA",
    "VERSION",
    "ImportedConfig",
    "build_config",
    "dump_config",
    "import_config",
    "load_config",
    "product_from_config",
    "validate_config",
]
