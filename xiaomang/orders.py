"""Helpers that turn order pre-check data into a submission payload."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .models import Credentials, TicketProduct, TicketSku


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _first_int(*values: Any, default: int = 0) -> int:
    for value in values:
        if value in (None, ""):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return default


@dataclass(slots=True)
class OrderContext:
    """Relevant fields from ``/order/goods/check`` and ticket metadata."""

    order_type: str = "0"
    need_idcard: bool = False
    idcard_requires: int = 1
    real_idcard_requires: int | None = None
    id_card_list: list[dict[str, Any]] = field(default_factory=list)
    user_note_list: list[str] = field(default_factory=list)
    custom_note: list[list[dict[str, Any]]] = field(default_factory=list)
    contact_no: str = ""
    contact_iso_code: str = "CN"
    address_type: int = 0
    address_id: int = 0
    idcard: str = ""
    idname: str = ""
    real_name_status: int = 0
    store_coupon: list[Any] = field(default_factory=list)
    coupon_code_id_str: str = ""
    packet_code_id: str = ""
    use_credits: Any = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    def required_viewers(self, goods_num: int) -> int:
        if not self.need_idcard:
            return 0
        per_ticket = max(1, self.idcard_requires)
        required = max(1, goods_num) * per_ticket
        if self.real_idcard_requires and self.real_idcard_requires > required:
            required = self.real_idcard_requires
        return required


def _iter_sub_orders(precheck: dict[str, Any]):
    for store in _as_list(precheck.get("order_store_list")):
        store_data = _as_dict(store)
        for sub_order in _as_list(store_data.get("sub_order_list")):
            yield _as_dict(sub_order)


def extract_order_context(
    precheck: dict[str, Any] | None,
    product: TicketProduct,
    sku: TicketSku,
    credentials: Credentials | None = None,
) -> OrderContext:
    precheck = precheck or {}
    ticket_info = _as_dict(precheck.get("ticket_info"))
    nested_ticket_info = _as_dict(ticket_info.get("ticket_info"))
    # Some responses put the metadata one level deeper.
    if nested_ticket_info:
        ticket_info = nested_ticket_info
    product_ticket_info = product.ticket_info or {}

    order_type = "0"
    for sub_order in _iter_sub_orders(precheck):
        value = sub_order.get("order_type")
        if value not in (None, ""):
            order_type = str(value)
            break

    need_idcard_value = precheck.get("need_idcard")
    if need_idcard_value is None:
        need_idcard_value = ticket_info.get("need_idcard", nested_ticket_info.get("need_idcard"))
    if need_idcard_value is None:
        need_idcard = product.realname_required
    else:
        need_idcard = bool(_first_int(need_idcard_value))

    idcard_requires = _first_int(
        precheck.get("idcard_requires"),
        ticket_info.get("idcard_requires"),
        product_ticket_info.get("idcard_buy_num"),
        sku.idcard_buy_num,
        default=1,
    )
    real_idcard_requires = None
    raw_real_requires = precheck.get("real_idcard_requires", ticket_info.get("real_idcard_requires"))
    if raw_real_requires not in (None, ""):
        try:
            real_idcard_requires = int(raw_real_requires)
        except (TypeError, ValueError):
            real_idcard_requires = None

    id_cards = _as_list(ticket_info.get("id_card_list")) or _as_list(
        precheck.get("id_card_list")
    )

    sub_orders = list(_iter_sub_orders(precheck))
    # The H5 sends one plain order note per sub-order (normally an empty
    # string) and one list of {id, note} custom-note records per sub-order.
    user_notes = [
        str(sub.get("note") or "") for sub in sub_orders
    ] or [""]
    prefill_notes = _as_list(ticket_info.get("user_notes"))
    custom_notes: list[list[dict[str, Any]]] = []
    for sub in sub_orders:
        options = _as_list(sub.get("custom_note"))
        prepared: list[dict[str, Any]] = []
        for option in options:
            option_data = _as_dict(option)
            note_id = option_data.get("id")
            note_text = ""
            for prefilled in prefill_notes:
                prefilled_data = _as_dict(prefilled)
                if prefilled_data.get("id") == note_id:
                    note_text = str(prefilled_data.get("note") or "")
                    break
            prepared.append({"id": note_id, "note": note_text})
        custom_notes.append(prepared)
    if not custom_notes:
        custom_notes = [[]]

    contact_no = str(
        precheck.get("contact_no")
        or ticket_info.get("contact_no")
        or (credentials.phone if credentials else "")
        or ""
    )
    contact_iso_code = str(
        precheck.get("contact_iso_code")
        or ticket_info.get("contact_iso_code")
        or "CN"
    )
    address_type = _first_int(
        precheck.get("address_type"),
        ticket_info.get("address_type"),
        default=0,
    )
    address = _as_dict(precheck.get("address"))
    address_id = _first_int(address.get("address_id"), default=0)
    id_card = _as_dict(precheck.get("id_card"))
    idcard = ""
    idname = ""
    if id_card and _first_int(id_card.get("status"), default=0) != -1:
        idcard = str(id_card.get("id") or "")
        idname = str(id_card.get("name") or id_card.get("true_name") or "")
    real_name_status = _first_int(precheck.get("real_name_status"), default=0)
    store_coupon: list[dict[str, Any]] = []
    for store in _as_list(precheck.get("order_store_list")):
        store_data = _as_dict(store)
        if not store_data:
            continue
        coupon_info = _as_dict(store_data.get("store_coupon_info"))
        store_coupon.append(
            {
                "store_id": store_data.get("store_id"),
                "coupon_code_id_str": str(
                    coupon_info.get("coupon_code_id_str")
                    or store_data.get("coupon_code_id_str")
                    or ""
                ),
            }
        )
    coupon_code_id = precheck.get("coupon_code_id_str")
    if coupon_code_id is None:
        coupon_code_id = ticket_info.get("coupon_code_id_str", "")
    packet_code_id = precheck.get("packet_code_id")
    if packet_code_id is None:
        packet_code_id = ticket_info.get("packet_code_id", "")
    use_credits = precheck.get("use_credits")
    if use_credits is None:
        use_credits = ticket_info.get("use_credits", "")
    return OrderContext(
        order_type=order_type,
        need_idcard=need_idcard,
        idcard_requires=idcard_requires,
        real_idcard_requires=real_idcard_requires,
        id_card_list=[item for item in id_cards if isinstance(item, dict)],
        contact_no=contact_no,
        contact_iso_code=contact_iso_code,
        address_type=address_type,
        address_id=address_id,
        idcard=idcard,
        idname=idname,
        real_name_status=real_name_status,
        store_coupon=store_coupon,
        coupon_code_id_str=str(coupon_code_id or ""),
        packet_code_id=str(packet_code_id or ""),
        use_credits=use_credits if use_credits is not None else "",
        user_note_list=user_notes,
        custom_note=custom_notes,
        raw=precheck,
    )


def _clean_viewer_ids(viewer_ids: list[str] | tuple[str, ...] | None) -> list[str]:
    selected: list[str] = []
    seen: set[str] = set()
    for value in viewer_ids or []:
        text = str(value).strip()
        if text and text not in seen:
            seen.add(text)
            selected.append(text)
    return selected


def build_order_payload(
    product: TicketProduct,
    sku: TicketSku,
    *,
    goods_num: int,
    viewer_ids: list[str] | tuple[str, ...] | None,
    credentials: Credentials,
    context: OrderContext | None = None,
    contact_phone: str | None = None,
    contact_iso_code: str | None = None,
    seat_ids: str = "",
    order_note: str = "",
) -> dict[str, Any]:
    """Create the JSON body for ``/order/create`` or ``/order/goods/order``.

    The field set mirrors the H5 order-confirm page.  The H5 omits undefined
    properties; fields that are known to be empty at first load are sent as
    empty strings / empty arrays.
    """

    if not product.is_ticket:
        raise ValueError("该商品不是演出票务商品")
    if goods_num < 1:
        raise ValueError("购票数量必须大于等于 1")

    context = context or OrderContext()
    selected = _clean_viewer_ids(viewer_ids)
    required = context.required_viewers(goods_num)
    if required and len(selected) < required:
        raise ValueError(f"该订单需要 {required} 位实名观演人，当前只选择了 {len(selected)} 位")
    if required and len(selected) > required:
        selected = selected[:required]
    if not required:
        # Do not send viewers to a ticket SKU that does not ask for them.
        selected = []

    phone = (contact_phone or context.contact_no or credentials.phone or "").strip()
    iso = (contact_iso_code or context.contact_iso_code or "CN").strip() or "CN"
    sid = credentials.session_id or credentials.cookies.get("SESSIONID_KEY", "")
    user_notes = list(context.user_note_list or [""])
    if order_note:
        user_notes = [order_note for _ in user_notes]

    payload: dict[str, Any] = {
        "store_coupon": context.store_coupon,
        "coupon_code_id_str": context.coupon_code_id_str,
        "packet_code_id": context.packet_code_id,
        "use_credits": context.use_credits,
        "address_id": context.address_id or 0,
        "full_cut_gifts": [],
        "user_note_list": user_notes,
        "custom_note": context.custom_note or [[]],
        ("address" if context.address_type in {1, 2} else "charge_account"): "",
        "idcard_ids": ",".join(selected),
        "contact_no": phone,
        "contact_iso_code": iso,
        "rch": "",
        "sessionid": sid,
        "order_source": 8,
        "trans_from": "",
        "trans_from_id": "",
        # Goods branch from the H5 order-confirm implementation.
        "goods_id": product.goods_id,
        "sku_id": sku.sku_id,
        "goods_num": int(goods_num),
        "share_id": None,
        "take_group": False,
        "seat_ids": seat_ids or "",
    }
    if context.idcard:
        payload["idcard"] = context.idcard
    if context.idname:
        payload["idname"] = context.idname
    # H5 sends two optional contact fields only when present.  The ISO field is
    # already sent above; the separate address path is intentionally omitted
    # for plain ticket orders (address_type 0).
    if context.need_idcard:
        payload["idcard_ids"] = ",".join(selected)
    return payload


__all__ = ["OrderContext", "build_order_payload", "extract_order_context"]
