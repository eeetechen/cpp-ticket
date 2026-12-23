"""Gradio desktop UI for the Xiaomang ticket helper."""

from __future__ import annotations

import base64
import html
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from util.env_sanitize import sanitize_no_proxy_for_httpx

# Gradio imports httpx.  The sanitizer must run before the first Gradio import
# on macOS terminals that contain IPv6 entries in NO_PROXY.
sanitize_no_proxy_for_httpx()

import gradio as gr
import loguru

from app_version import get_app_version
from util.paths import resource_path
from xiaomang.client import XiaomangClient
from xiaomang.constants import (
    DEFAULT_DURATION_MINUTES,
    DEFAULT_INTERVAL_MS,
    LOGIN_URL,
)
from xiaomang.exceptions import XiaomangChallengeError, XiaomangError
from xiaomang.models import Credentials, TicketProduct, TicketSku
from xiaomang.parsing import parse_event_link
from xiaomang.portable import (
    CN_TZ,
    build_config,
    dump_config,
    import_config,
)
from xiaomang.runner import (
    RunConfig,
    RunManager,
    RunResult,
    parse_start_time,
)
from xiaomang.store import (
    CredentialStore,
    build_login_export,
    dump_login_export,
    extract_login_state,
    load_login_export,
)

STORE = CredentialStore()
RUNNER = RunManager(STORE)

AREA_CHOICES: list[tuple[str, str]] = [
    ("中国大陆 +86", "+86"),
    ("中国香港 +852", "+852"),
    ("中国澳门 +853", "+853"),
    ("中国台湾 +886", "+886"),
    ("美国 / 加拿大 +1", "+1"),
    ("英国 +44", "+44"),
    ("日本 +81", "+81"),
    ("韩国 +82", "+82"),
    ("新加坡 +65", "+65"),
    ("马来西亚 +60", "+60"),
    ("澳大利亚 +61", "+61"),
]
AREA_TO_ISO = {
    "86": "CN",
    "852": "HK",
    "853": "MO",
    "886": "TW",
    "1": "US",
    "44": "GB",
    "81": "JP",
    "82": "KR",
    "65": "SG",
    "60": "MY",
    "61": "AU",
}


def _e(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _area_digits(value: str) -> str:
    return str(value or "+86").strip().split()[0].lstrip("+") or "86"


def _mask_phone(phone: str) -> str:
    text = str(phone or "")
    if len(text) >= 7:
        return text[:3] + "****" + text[-4:]
    if len(text) >= 3:
        return text[:1] + "***" + text[-1:]
    return text or "-"


def _mask_id_card(value: str) -> str:
    text = str(value or "")
    if not text:
        return "证件号未提供"
    if "*" in text:
        return text
    digits = "".join(ch for ch in text if ch.isalnum())
    if len(digits) <= 4:
        return "*" * len(text)
    prefix = digits[:3]
    suffix = digits[-4:]
    return f"{prefix}{'*' * max(4, len(digits) - len(prefix) - len(suffix))}{suffix}"


def _data_uri(path: Path) -> str:
    if not path.is_file():
        return ""
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _hero_html() -> str:
    icon_data = _data_uri(resource_path("assets", "icon.png"))
    version = get_app_version()
    return f"""
    <section class="xm-hero">
      <div>
        <div class="xm-hero__eyebrow">Xiaomang Ticket · v{_e(version)}</div>
        <h1>小芒抢票助手</h1>
        <p class="xm-hero__sub">
          面向小芒演出票务的桌面工具：手机短信/浏览器登录态、演出与票档加载、实名观演人、
          定时抢票、库存/回流监控、自动下单与支付码。账号与配置只保存在本机。
        </p>
        <div class="xm-hero__pills">
          <span class="xm-pill">macOS</span>
          <span class="xm-pill">Windows</span>
          <span class="xm-pill">本地运行</span>
          <span class="xm-pill">非官方工具</span>
        </div>
      </div>
      <div class="xm-hero__logo" aria-label="小芒抢票助手图标">
        {f'<img src="{icon_data}" alt="小芒抢票助手">' if icon_data else ''}
      </div>
    </section>
    """


def _account_html() -> str:
    credentials = STORE.load()
    if not credentials.is_logged_in:
        return (
            '<div class="xm-account-card xm-account-card--empty">'
            "尚未登录。请使用短信验证码登录，或导入浏览器登录态。"
            "</div>"
        )
    nickname = _e(credentials.nickname or "小芒账号")
    phone = _e(_mask_phone(credentials.phone)) if credentials.phone else "未记录手机号"
    uuid_part = _e(credentials.uuid[:6] + "…" if credentials.uuid else "")
    return (
        '<div class="xm-account-card">'
        f"✅ 已登录：<strong>{nickname}</strong> · {phone}"
        f"<span style=\"color:#4b5563\"> · uuid {uuid_part}</span>"
        "</div>"
    )


def _login_message_from_error(exc: Exception) -> str:
    if isinstance(exc, XiaomangChallengeError):
        return (
            f"❌ {exc}。<br>建议在小芒网页登录后，用下方「导入浏览器登录态」；"
            "短信登录接口偶尔会触发滑块验证，当前工具不会自动破解验证码。"
        )
    return f"❌ {exc}"


def _fresh_client_for_login() -> XiaomangClient:
    stored = STORE.load()
    return XiaomangClient(Credentials(device_id=stored.device_id))


def _send_code(phone: str, area_value: str) -> str:
    area = _area_digits(area_value)
    try:
        client = _fresh_client_for_login()
        client.send_sms_code(phone, area)
    except XiaomangError as exc:
        return _login_message_from_error(exc)
    return (
        f"✅ 验证码已发送至 +{_e(area)} {_e(phone)}。"
        "若未收到，请检查手机号/地区或稍后再试。"
    )


def _credentials_for_login(
    phone: str,
    sms_code: str,
    area_value: str,
) -> Credentials:
    area = _area_digits(area_value)
    client = _fresh_client_for_login()
    credentials = client.login_with_code(phone, sms_code, area)
    STORE.save(client.capture_session())
    return credentials


def _extract_ticket_sku_id(product: TicketProduct, sku: TicketSku) -> tuple[Any, str]:
    act_id = sku.ticket_act_id or product.ticket_info.get("act_id")
    ticket_sku = sku.ticket_sku_id or product.ticket_info.get("batch_id") or ""
    return act_id, str(ticket_sku or "")


def _viewer_choices_from_items(items: list[dict[str, Any]]) -> list[tuple[str, str]]:
    choices: list[tuple[str, str]] = []
    for item in items:
        viewer_id = item.get("id")
        if viewer_id in (None, ""):
            continue
        # is_bind viewers are unavailable for this ticket in the H5 UI.  Keep
        # the list usable by excluding them from the selectable options.
        if str(item.get("is_bind") or "0") not in {"0", "", "False", "false", "None"}:
            continue
        name = str(item.get("true_name") or "未命名观演人")
        card_name = str(item.get("card_name") or "证件")
        idcard = _mask_id_card(str(item.get("idcard") or ""))
        choices.append((f"{name} · {card_name} · {idcard}", str(viewer_id)))
    return choices


def _viewer_widgets(
    client: XiaomangClient,
    product: TicketProduct,
    sku: TicketSku,
    quantity: int,
    current_values: list[str] | None = None,
) -> tuple[Any, str]:
    if not client.credentials.is_logged_in:
        return gr.update(choices=[], value=None), "登录后可读取常用观演人。"
    act_id, ticket_sku = _extract_ticket_sku_id(product, sku)
    if not act_id or not ticket_sku:
        return (
            gr.update(choices=[], value=None),
            "该演出没有返回实名观演人参数，可能不需要观演人。",
        )
    try:
        items = client.list_viewers(act_id, ticket_sku)
    except XiaomangError as exc:
        return gr.update(choices=[], value=None), f"读取观演人失败：{_e(exc)}"

    choices = _viewer_choices_from_items(items)
    need = 0
    if product.realname_required:
        per_ticket = int(
            product.ticket_info.get("idcard_buy_num")
            or sku.idcard_buy_num
            or 1
        )
        need = max(1, int(quantity or 1)) * max(1, per_ticket)

    hidden = len(items) - len(choices)
    choice_values = [choice_value for _, choice_value in choices]
    # Preserve an existing selection (e.g. after an import or a manual
    # re-refresh) when those viewers are still available.
    preserved = [
        value
        for value in (current_values or [])
        if value and value in choice_values
    ]
    if preserved:
        value: list[str] | None = preserved
    elif len(choices) == 1 and need <= 1:
        value = [choices[0][1]]
    else:
        value = None
    if not choices:
        message = (
            "没有可用观演人。请先到小芒 App/网页的「常用观演人」中添加实名信息，"
            "再刷新。"
        )
    else:
        message = f"可用观演人 {len(choices)} 位"
        if hidden:
            message += f"（另有 {hidden} 位正在参与其他抢票/已绑定，不可选）"
        if need:
            message += f"；本单预计需要 {need} 位"
        message += "。请按实际需要勾选，多选时按顺序使用。"
    return gr.update(choices=choices, value=value), message


def _load_event_viewers(
    client: XiaomangClient,
    goods_input: str,
    sku_value: str,
    quantity: int,
    current_values: list[str] | None = None,
) -> tuple[Any, str]:
    try:
        goods_id, _ = parse_event_link(goods_input)
    except ValueError:
        return gr.update(choices=[], value=None), "请先加载演出并选择票档。"
    if not sku_value:
        return gr.update(choices=[], value=None), "请先选择票档。"
    try:
        product = client.get_product(goods_id)
    except XiaomangError as exc:
        return gr.update(choices=[], value=None), f"读取演出失败：{_e(exc)}"
    sku = product.find_sku(sku_value)
    if sku is None:
        return gr.update(choices=[], value=None), "所选票档已不在当前商品中，请重新加载演出。"
    return _viewer_widgets(
        client, product, sku, int(quantity or 1), current_values=current_values
    )


def _load_product(
    goods_input: str,
    quantity: int,
) -> tuple[str, Any, Any, str, str]:
    """Load a ticket product and auto-fill the sale-start time when published."""

    def _error(message: str) -> tuple[str, Any, Any, str, str]:
        return (
            message,
            gr.update(choices=[], value=None),
            gr.update(choices=[], value=None),
            "",
            "",
        )

    try:
        goods_id, preferred_sku = parse_event_link(goods_input)
    except ValueError as exc:
        return _error(f"❌ {_e(exc)}")
    credentials = STORE.load()
    client = XiaomangClient(credentials)
    try:
        product = client.get_product(goods_id)
    except XiaomangError as exc:
        return _error(f"❌ 加载演出失败：{_e(exc)}")
    if not product.is_ticket:
        return _error(
            f"❌ 商品 {goods_id} 不是演出票务商品（type={product.goods_type}），"
            "请粘贴小芒演出商品链接或商品 ID。"
        )
    if not product.skus:
        return _error(f"❌ {_e(product.goods_name)} 没有可用票档。")

    choices = [(sku.label, str(sku.sku_id)) for sku in product.skus]
    available = product.available_skus()
    if preferred_sku and product.find_sku(preferred_sku):
        selected = product.find_sku(preferred_sku)
    elif available:
        selected = available[0]
    else:
        selected = product.skus[0]

    # Auto-fill the sale-start time from the product payload.  Priority:
    # 1) absolute ``online_time_ms``; 2) ``status=-4`` countdown
    # (``online_time_sec`` measured against ``server_time_int``).
    sale_ms = product.sale_start_ms()
    start_text = ""
    if sale_ms is not None and sale_ms > time.time() * 1000:
        start_text = product.format_sale_start(sale_ms)
        start_note = (
            f"✅ 已根据商品信息自动填写开售时间：**{start_text}**（北京时间），"
            "可在「开始抢票」页手动修改。"
        )
    elif sale_ms is not None:
        start_note = (
            "ℹ️ 商品信息中的开售时间已过，开售时间留空（将立即运行）。"
        )
    else:
        start_note = (
            "ℹ️ 商品未提供开售时间（可能已在售），开售时间留空表示立即运行；"
            "如平台页面显示开售倒计时，也可手动填写。"
        )

    event_markdown = (
        product.describe()
        + f"\n\n{start_note}"
        + "\n\n> 票档库存/状态来自小芒页面接口，可能在下单前变化；开售时间以平台实际页面为准。"
    )
    viewer_update, viewer_info = _viewer_widgets(
        client,
        product,
        selected,  # type: ignore[arg-type]
        int(quantity or 1),
    )
    settings = STORE.load_settings()
    settings["goods_id"] = str(goods_id)
    STORE.save_settings(settings)
    return (
        event_markdown,
        gr.update(choices=choices, value=str(selected.sku_id)),
        viewer_update,
        viewer_info,
        start_text,
    )


def _export_config(
    goods_input: str,
    sku_value: str,
    quantity: int,
    viewer_values: list[str] | None,
    contact_phone: str,
    start_time: str,
    interval_ms: float | int,
    duration_minutes: float | int,
    order_mode: str,
    submit_at_start: bool,
    auto_payment: bool,
    order_note: str,
) -> tuple[Any, str]:
    """Export event + tier snapshot and run settings as a JSON file."""

    def _fail(message: str) -> tuple[Any, str]:
        gr.Warning(message)
        return gr.update(value=None, visible=False), f"❌ {message}"

    try:
        goods_id, _ = parse_event_link(goods_input)
    except ValueError:
        return _fail("请先加载演出并选择票档，再导出配置。")
    if not sku_value:
        return _fail("请先选择票档，再导出配置。")

    client = XiaomangClient(STORE.load())
    try:
        product = client.get_product(goods_id)
    except XiaomangError as exc:
        return _fail(f"读取演出失败：{exc}")

    try:
        payload = build_config(
            product,
            sku_id=sku_value,
            goods_num=int(quantity or 1),
            viewer_ids=list(viewer_values or []),
            run={
                "start_time": str(start_time or "").strip(),
                "interval_ms": int(interval_ms or DEFAULT_INTERVAL_MS),
                "duration_minutes": int(
                    duration_minutes or DEFAULT_DURATION_MINUTES
                ),
                "order_mode": order_mode or "auto",
                "submit_at_start": bool(submit_at_start),
                "auto_payment": bool(auto_payment),
                "contact_phone": str(contact_phone or "").strip(),
                "contact_iso_code": _current_contact_iso(),
                "order_note": str(order_note or "").strip(),
            },
        )
    except ValueError as exc:
        return _fail(str(exc))

    STORE.ensure_dir()
    export_dir = STORE.root / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(CN_TZ).strftime("%Y%m%d-%H%M%S")
    path = dump_config(
        export_dir / f"xmt-config-{goods_id}-{stamp}.json", payload
    )
    sku = product.find_sku(sku_value)
    tier = sku.title if sku else str(sku_value)
    feedback = (
        f"✅ 已导出配置：**{product.goods_name}**｜票档 {tier}｜"
        f"共 {len(product.skus)} 个票档｜观演人 {len(viewer_values or [])} 位。"
        f"文件：`{path}`（含演出/票档快照与开售、重试等设置，"
        "可在本页或另一台电脑用「导入配置」恢复）"
    )
    return gr.update(value=str(path), visible=True), feedback


_IMPORT_OUTPUT_COUNT = 16  # ...event fields..., feedback, run-tab summary


def _import_config(file_path: Any) -> tuple[Any, ...]:
    """Restore event, tier, viewers and run settings from an exported file."""

    noop = gr.update()

    def _fail(message: str) -> tuple[Any, ...]:
        gr.Warning(message)
        updates = [noop] * _IMPORT_OUTPUT_COUNT
        updates[14] = f"❌ {message}"
        return tuple(updates)

    if not file_path:
        # The user cleared the file picker (change fires with None); keep the
        # previous feedback instead of raising an error.
        return tuple(noop for _ in range(_IMPORT_OUTPUT_COUNT))
    try:
        cfg = import_config(str(file_path))
    except ValueError as exc:
        return _fail(str(exc))

    goods_id = cfg.goods_id
    client = XiaomangClient(STORE.load())
    source = "实时"
    try:
        product = client.get_product(goods_id)
    except XiaomangError:
        product = cfg.product
        source = "配置快照"

    sku = product.find_sku(cfg.sku_id)
    sku_note = ""
    if sku is None:
        fallback = product.available_skus() or product.skus
        if not fallback:
            return _fail("配置中的演出当前没有可用票档。")
        sku = fallback[0]
        sku_note = f"；原票档 {cfg.sku_id} 已失效，已改为「{sku.title}」"

    event_md = (
        product.describe()
        + f"\n\n✅ 已导入配置：**{product.goods_name}**｜票档 {sku.title}｜"
        f"数量 {cfg.goods_num}｜观演人 {len(cfg.viewer_ids)} 位"
        f"（商品信息来源：{source}{sku_note}）。"
    )

    viewer_update, viewer_info = _viewer_widgets(
        client,
        product,
        sku,
        cfg.goods_num,
        current_values=cfg.viewer_ids,
    )
    run = cfg.run
    updates: list[Any] = [noop] * _IMPORT_OUTPUT_COUNT
    updates[0] = gr.update(value=str(goods_id))
    updates[1] = gr.update(value=cfg.goods_num)
    updates[2] = gr.update(value=str(run.get("contact_phone") or ""))
    updates[3] = gr.update(value=str(run.get("start_time") or ""))
    updates[4] = gr.update(
        value=int(run.get("interval_ms") or DEFAULT_INTERVAL_MS)
    )
    updates[5] = gr.update(
        value=int(run.get("duration_minutes") or DEFAULT_DURATION_MINUTES)
    )
    updates[6] = gr.update(value=str(run.get("order_mode") or "auto"))
    updates[7] = gr.update(value=bool(run.get("submit_at_start", True)))
    updates[8] = gr.update(value=bool(run.get("auto_payment", True)))
    updates[9] = gr.update(value=str(run.get("order_note") or ""))
    updates[10] = event_md
    updates[11] = gr.update(
        choices=[(item.label, str(item.sku_id)) for item in product.skus],
        value=str(sku.sku_id),
    )
    updates[12] = viewer_update
    updates[13] = viewer_info
    updates[14] = (
        f"✅ 配置导入成功：{product.goods_name}｜{sku.title}｜×{cfg.goods_num}。"
        "已回填演出、票档、数量、联系人、开售时间与抢票设置；"
        "观演人已按当前账号可用列表勾选。"
    )
    mode_labels = {
        "auto": "自动（订单队列优先，必要时回退直接下单）",
        "queue": "仅订单队列",
        "direct": "直接下单",
    }
    start_text = str(run.get("start_time") or "").strip()
    updates[15] = (
        "### 当前要抢的配置（已导入）\n"
        f"- **演出**：{product.goods_name}（商品 ID `{goods_id}`）\n"
        f"- **票档**：{sku.title}（SKU `{sku.sku_id}`）｜数量 **×{cfg.goods_num}**\n"
        f"- **观演人**：{len(cfg.viewer_ids)} 位（来自配置，已按账号可用列表勾选）\n"
        f"- **开售时间**：{start_text or '未设置（留空 = 立即运行）'}（北京时间）\n"
        f"- **重试**：{int(run.get('interval_ms') or DEFAULT_INTERVAL_MS)} ms｜"
        f"最长 {int(run.get('duration_minutes') or DEFAULT_DURATION_MINUTES)} 分钟｜"
        f"{mode_labels.get(str(run.get('order_mode') or 'auto'), '自动')}｜"
        f"{'开售瞬间直接下单重试' if run.get('submit_at_start', True) else '有票才下单（蹲回流）'}\n"
        f"- **联系人**：{_mask_phone(str(run.get('contact_phone') or '')) or '-'}"
        + (
            "｜自动获取支付码"
            if run.get("auto_payment", True)
            else "｜不自动获取支付码"
        )
    )
    gr.Info("配置导入成功")
    return tuple(updates)


def _refresh_viewers(
    goods_input: str,
    sku_value: str,
    quantity: int,
    current_viewers: list[str] | None = None,
) -> tuple[Any, str]:
    credentials = STORE.load()
    client = XiaomangClient(credentials)
    return _load_event_viewers(
        client,
        goods_input,
        sku_value,
        quantity,
        current_values=list(current_viewers or []),
    )


def _search_events(keyword: str) -> tuple[Any, str]:
    keyword = (keyword or "").strip()
    if not keyword:
        return gr.update(choices=[], value=None), "请输入演出/艺人关键词。"
    client = XiaomangClient(STORE.load())
    try:
        items = client.search_goods(keyword, page_size=20)
    except XiaomangError as exc:
        return gr.update(choices=[], value=None), f"❌ 搜索失败：{_e(exc)}"
    if not items:
        return gr.update(choices=[], value=None), "没有搜索到结果。"
    choices: list[tuple[str, str]] = []
    for item in items[:20]:
        goods_id = item.get("goods_id")
        name = str(item.get("goods_name") or "")
        price = item.get("shop_price")
        price_text = f" · ¥{int(price) / 100:.2f}" if price else ""
        if goods_id:
            choices.append((f"{name}{price_text} · ID {goods_id}", str(goods_id)))
    return (
        gr.update(choices=choices, value=None),
        "搜索完成。结果里可能混有周边/卡牌，请选真正的「演出票务」商品，"
        "然后点击「填入商品 ID」再加载。",
    )


def _fill_search_result(selected: str | None) -> tuple[str, str]:
    if not selected:
        return "", "请先选择一个搜索结果。"
    return str(selected), f"已填入商品 ID：{_e(selected)}，请点击「加载演出」。"


def _login_with_code(
    phone: str,
    sms_code: str,
    area_value: str,
    goods_input: str,
    sku_value: str,
    quantity: int,
) -> tuple[str, str, str, Any, Any, str]:
    """Return account html, message, code field, contact update, viewers, info."""

    if not sms_code:
        return (
            _account_html(),
            "❌ 请先获取并填写短信验证码。",
            "",
            gr.update(),
            gr.update(),
            "",
        )
    try:
        credentials = _credentials_for_login(phone, sms_code, area_value)
    except XiaomangError as exc:
        return (
            _account_html(),
            _login_message_from_error(exc),
            "",
            gr.update(),
            gr.update(),
            "",
        )
    # Reuse a normal client with the freshly saved state for the viewer lookup.
    client = XiaomangClient(credentials)
    viewer_update, viewer_info = _load_event_viewers(
        client, goods_input, sku_value, int(quantity or 1)
    )
    contact = (credentials.phone or phone or "").strip()
    return (
        _account_html(),
        "✅ 登录成功。温馨提示：不要把登录态或 cookie 分享给别人。",
        "",
        gr.update(value=contact) if contact else gr.update(),
        viewer_update,
        viewer_info,
    )


def _import_login_state(
    cookie_text: str,
    ticket_value: str,
    uuid_value: str,
    area_value: str,
    goods_input: str,
    sku_value: str,
    quantity: int,
) -> tuple[str, str, str, str, str, Any, Any, str]:
    try:
        ticket, user_uuid, extra_cookies = extract_login_state(
            cookie_text, ticket_value, uuid_value
        )
        if not ticket or not user_uuid:
            return (
                _account_html(),
                "❌ 没有找到 ticket/uuid。请粘贴完整的包含 HDCN 与 uuid 的 cookie，"
                "或分别填写 ticket、uuid。",
                "",
                "",
                "",
                gr.update(),
                gr.update(),
                "",
            )
        area = _area_digits(area_value)
        stored = STORE.load()
        client = XiaomangClient(
            Credentials(device_id=stored.device_id, phone=stored.phone, area_code=area)
        )
        credentials = client.import_login_state(
            ticket,
            user_uuid,
            area_code=area,
            extra_cookies=extra_cookies,
        )
        STORE.save(client.capture_session())
    except XiaomangError as exc:
        return (
            _account_html(),
            _login_message_from_error(exc),
            ticket_value,
            uuid_value,
            cookie_text,
            gr.update(),
            gr.update(),
            "",
        )

    client = XiaomangClient(credentials)
    viewer_update, viewer_info = _load_event_viewers(
        client, goods_input, sku_value, int(quantity or 1)
    )
    contact = (credentials.phone or "").strip()
    return (
        _account_html(),
        "✅ 浏览器登录态导入成功。",
        "",
        "",
        "",
        gr.update(value=contact) if contact else gr.update(),
        viewer_update,
        viewer_info,
    )


def _logout() -> tuple[str, str, Any, str]:
    RUNNER.stop()
    credentials = STORE.load()
    client = XiaomangClient(credentials)
    client.logout()
    STORE.clear(client.credentials)
    return (
        _account_html(),
        "已退出登录。",
        gr.update(choices=[], value=None),
        "已退出登录。",
    )


def _export_login_state() -> tuple[Any, str]:
    """Export ticket/uuid/cookies to a local JSON file (owner-only perms)."""

    credentials = STORE.load()
    if not credentials.is_logged_in:
        gr.Warning("请先登录，再导出登录态")
        return (
            gr.update(value=None, visible=False),
            "❌ 当前未登录，无法导出登录态。",
        )
    payload = build_login_export(credentials)
    STORE.ensure_dir()
    export_dir = STORE.root / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(CN_TZ).strftime("%Y%m%d-%H%M%S")
    path = dump_login_export(export_dir / f"xmt-login-{stamp}.json", payload)
    account = credentials.nickname or credentials.phone or "小芒账号"
    feedback = (
        f"✅ 已导出登录态：**{_e(account)}**。\n\n"
        "⚠️ **该文件包含 ticket/uuid，等同于账号密码**，请勿分享或上传；"
        "只在自己可信的电脑之间迁移时使用，用完建议删除。\n\n"
        f"文件：`{path}`（POSIX 下权限为 600）"
    )
    return gr.update(value=str(path), visible=True), feedback


def _import_login_file(
    file_path: Any,
    goods_input: str,
    sku_value: str,
    quantity: int,
) -> tuple[Any, ...]:
    """Restore login state from an exported file, then refresh viewers."""

    if not file_path:
        # The user cleared the file picker; keep the previous feedback.
        noop = gr.update()
        return (noop, noop, noop, noop, noop)
    try:
        login = load_login_export(str(file_path))
    except ValueError as exc:
        return (
            _account_html(),
            f"❌ {exc}",
            gr.update(),
            gr.update(),
            "",
        )

    stored = STORE.load()
    client = XiaomangClient(
        Credentials(
            device_id=stored.device_id,
            phone=login["phone"] or stored.phone,
            area_code=login["area_code"],
        )
    )
    try:
        credentials = client.import_login_state(
            login["ticket"],
            login["uuid"],
            phone=login["phone"],
            area_code=login["area_code"],
            extra_cookies=login["cookies"],
        )
        STORE.save(client.capture_session())
    except XiaomangError as exc:
        return (
            _account_html(),
            f"❌ 登录态文件校验失败：{_e(exc)}（文件可能已过期或被篡改）",
            gr.update(),
            gr.update(),
            "",
        )

    account = credentials.nickname or credentials.phone or "小芒账号"
    viewer_update, viewer_info = _load_event_viewers(
        XiaomangClient(credentials),
        goods_input,
        sku_value,
        quantity,
    )
    contact = (credentials.phone or login["phone"] or "").strip()
    return (
        _account_html(),
        f"✅ 登录态导入成功：**{_e(account)}**（已向小芒校验有效）。"
        "建议用完后删除该文件。",
        gr.update(value=contact) if contact else gr.update(),
        viewer_update,
        viewer_info,
    )


def _current_contact_iso() -> str:
    return AREA_TO_ISO.get(STORE.load().country_code, "CN")


def _on_start(
    goods_input: str,
    sku_value: str,
    quantity: float | int,
    viewer_values: list[str] | None,
    contact_phone: str,
    start_time: str,
    interval_ms: float | int,
    duration_minutes: float | int,
    order_mode: str,
    submit_at_start: bool,
    auto_payment: bool,
    order_note: str,
) -> str:
    try:
        credentials = STORE.load()
        if not credentials.is_logged_in:
            raise XiaomangError("请先在「账号登录」中登录小芒账号")
        goods_id, _ = parse_event_link(goods_input)
        if not sku_value:
            raise XiaomangError("请先在「演出与票档」中加载演出并选择票档")
        if not (contact_phone or "").strip():
            raise XiaomangError("请填写联系人手机号")
        parse_start_time(start_time)
        config = RunConfig(
            goods_id=goods_id,
            sku_id=int(str(sku_value)),
            goods_num=int(quantity or 1),
            viewer_ids=list(viewer_values or []),
            start_time=start_time or "",
            interval_ms=int(interval_ms or DEFAULT_INTERVAL_MS),
            duration_minutes=int(duration_minutes or DEFAULT_DURATION_MINUTES),
            order_mode=order_mode or "auto",
            submit_at_start=bool(submit_at_start),
            auto_payment=bool(auto_payment),
            contact_phone=str(contact_phone).strip(),
            contact_iso_code=_current_contact_iso(),
            order_note=str(order_note or "").strip(),
        )
        RUNNER.start(config)
        settings = STORE.load_settings()
        settings.update(
            {
                "goods_id": str(goods_id),
                "sku_id": str(sku_value),
                "goods_num": int(quantity or 1),
                "start_time": start_time or "",
                "interval_ms": int(interval_ms or DEFAULT_INTERVAL_MS),
                "duration_minutes": int(duration_minutes or DEFAULT_DURATION_MINUTES),
                "order_mode": order_mode or "auto",
                "submit_at_start": bool(submit_at_start),
                "auto_payment": bool(auto_payment),
                "contact_phone": str(contact_phone).strip(),
                "order_note": str(order_note or "").strip(),
            }
        )
        STORE.save_settings(settings)
    except (ValueError, XiaomangError) as exc:
        gr.Warning(str(exc))
        return f"❌ {_e(exc)}"
    except Exception as exc:  # keep UI usable on unexpected errors
        gr.Warning(str(exc))
        return f"❌ 启动失败：{_e(exc)}"
    gr.Info("抢票任务已启动")
    return "✅ 任务已启动。下面状态和日志会自动刷新，请保持本页打开。"


def _on_stop() -> str:
    RUNNER.stop()
    return "⏹ 已请求停止。若订单已进入平台队列，程序会等待当前队列结果，避免丢单。"


def _link(url: str, text: str) -> str:
    parsed = urlparse(url or "")
    if parsed.scheme not in {"http", "https"}:
        return _e(text)
    return (
        f'<a href="{_e(url)}" target="_blank" rel="noopener noreferrer">'
        f"{_e(text)}</a>"
    )


def _status_html(state: str, result: RunResult | None) -> str:
    if state == "running":
        return (
            '<div class="xm-run-status xm-run-status--running">'
            "⏳ <strong>正在运行</strong> · 日志实时刷新中。"
            "请勿关闭本页或注销登录。"
            "</div>"
        )
    if result and result.success:
        return (
            '<div class="xm-run-status xm-run-status--running">'
            "✅ <strong>下单成功</strong> · 请尽快支付，订单通常会超时取消。"
            "</div>"
        )
    if result and result.state == "failed":
        return (
            '<div class="xm-run-status">'
            "❌ <strong>运行失败</strong> · 请查看下方日志。"
            "</div>"
        )
    if result and result.state == "stopped":
        return (
            '<div class="xm-run-status">'
            "⏹ <strong>已停止</strong> · 尚未成功下单。"
            "</div>"
        )
    if state == "idle":
        return (
            '<div class="xm-run-status">'
            "💤 <strong>等待任务</strong> · 在「演出与票档」选好票档后，到本页开始。"
            "</div>"
        )
    return (
        '<div class="xm-run-status">'
        "💤 <strong>等待任务</strong>"
        "</div>"
    )


def _result_html(result: RunResult | None) -> str:
    if result is None:
        return ""
    if result.success:
        order = result.order
        lines = [
            '<div class="xm-result xm-result--success">',
            "<h3 style=\"margin-top:0\">🎉 已成功创建订单，请尽快支付</h3>",
        ]
        if order:
            if order.order_id:
                lines.append(f"<p>订单号：<code>{_e(order.order_id)}</code></p>")
            if order.forder_id:
                lines.append(
                    f"<p>支付单号（forder_id）：<code>{_e(order.forder_id)}</code></p>"
                )
            if order.pay_price:
                lines.append(f"<p>待支付金额：<strong>¥{order.pay_price / 100:.2f}</strong></p>")
            if result.order_detail_url:
                lines.append(
                    f"<p>订单详情：{_link(result.order_detail_url, '在浏览器中打开（需登录小芒）')}</p>"
                )
        if result.pay_url:
            lines.append(
                f"<p>支付链接：{_link(result.pay_url, '打开支付页面')}"
                f"（{_e(result.pay_channel or '支付')}）</p>"
            )
            lines.append(
                '<p><strong>请尽快使用支付宝/微信扫描下方二维码，或打开上面的支付链接。</strong>'
                "支付码通常有时效；若二维码无法支付，请到小芒 App/网页订单页完成支付。</p>"
            )
        else:
            lines.append(
                "<p>未自动获取支付链接。请到小芒 App 或网页的订单页手动完成支付；"
                "本工具不会替你付款。</p>"
            )
        lines.append("</div>")
        return "".join(lines)

    title = "运行失败" if result.state == "failed" else "任务已停止"
    return (
        f'<div class="xm-result xm-result--failed">'
        f"<h3 style=\"margin-top:0\">{_e(title)}</h3>"
        f"<p>{_e(result.message)}</p>"
        "</div>"
    )


def _poll_run() -> tuple[str, str, str, Any]:
    state, logs, result = RUNNER.snapshot()
    qr_path = ""
    if result and result.success and result.qr_path:
        path = Path(result.qr_path)
        if path.is_file():
            qr_path = str(path)
    qr_update = gr.update(
        value=qr_path or None,
        visible=bool(qr_path),
    )
    return (
        _status_html(state, result),
        _result_html(result),
        logs,
        qr_update,
    )


def _initial_area() -> str:
    area = "+" + STORE.load().country_code
    return area if any(value == area for _, value in AREA_CHOICES) else "+86"


def _guide_markdown() -> str:
    data_path = _e(STORE.root)
    return f"""
## 使用步骤

1. 在「账号登录」中使用手机验证码登录。若平台触发滑块验证，可在浏览器打开
   [{LOGIN_URL}]({LOGIN_URL}) 登录后，把浏览器 cookie（`HDCN`、`uuid`）导入下方。
2. 在「演出与票档」粘贴小芒演出链接或商品 ID，点击「加载演出」。
3. 选择票档与数量，点击「刷新观演人」，勾选实名观演人（按顺序使用）。
4. 在「开始抢票」填写开售时间。时间按**北京时间（UTC+8）**解释。
5. 点击「开始抢票」。开售前请保持程序运行；成功后界面会显示订单信息和支付二维码。

## 两种运行方式

- **开售瞬间直接下单重试**：到达开售时间后不等待库存接口刷新，按重试间隔持续下单。
  适合已知开售时刻的热门场次。
- **取消勾选**：改为持续刷新票档库存，检测到有票才下单。适合蹲回流票。

## 重要提醒

- 本工具是非官方辅助工具，仅供个人学习与自用；不得用于代抢、倒卖、商业化或违法用途。
- 下单成功后**不会自动付款**。请在订单关闭前自行到小芒 App/网页或使用生成的支付码付款。
- 支付码/支付链接有时效，且可能因平台风控、支付渠道限制而无法生成。
- 频繁请求可能触发小芒滑块验证、限流、订单队列或账号风控。请合理设置重试间隔（默认
  {DEFAULT_INTERVAL_MS}ms）与运行时长（默认 {DEFAULT_DURATION_MINUTES} 分钟）。
- 若下单请求发生网络中断，程序会停止重试，避免重复创建订单。请先到小芒订单列表核实。
- 需要先在 App/网页的「常用观演人」中添加实名信息；本工具不会修改实名资料。
- 本工具不处理选座（需要选座的场次）以及自定义备注/优惠券/拼团等特殊下单流程。
- 登录态、cookie、订单信息只保存在本机：`{data_path}`。请勿把这些文件分享给他人。
- macOS 首次打开未签名应用时，可在“系统设置 → 隐私与安全性”中允许打开，或右键应用选择“打开”。

## 常见问题

- **短信登录提示需要滑块验证**：使用浏览器登录后导入登录态；工具不会绕过验证码。
- **刷新观演人失败**：确认已登录、App 中已添加观演人，并且该场次要求实名制。
- **下单后没有支付码**：订单已经创建，请立即到小芒订单页支付；界面会保留订单号。
- **提示“请重新登录”**：登录态过期。重新验证登录或重新导入最新 cookie。

## 关于

本项目是基于 [biliTickerBuy](https://github.com/mikumifa/biliTickerBuy) 及其 fork `b_ticket`
的界面/打包思路重新实现的小芒版本；协议与接口可能随平台更新而变化。
"""


def ui_cmd(
    *,
    server_name: str = "127.0.0.1",
    server_port: int = 17870,
    inbrowser: bool = True,
) -> None:
    """Build and launch the Gradio interface."""

    settings = STORE.load_settings()
    stored_credentials = STORE.load()
    initial_goods = str(settings.get("goods_id") or "")
    initial_contact = str(
        settings.get("contact_phone") or stored_credentials.phone or ""
    )
    initial_area = _initial_area()
    icon_path = resource_path("assets", "icon.png")
    favicon = str(icon_path) if icon_path.is_file() else None
    asset_styles = resource_path("assets", "style.css")

    with gr.Blocks(title="小芒抢票助手") as demo:
        gr.HTML(_hero_html())
        with gr.Tabs(elem_id="xmt-main-tabs", elem_classes="xm-top-tabs"):
            with gr.Tab("账号登录", id="account"):
                with gr.Column(elem_classes=["xm-panel"]):
                    gr.Markdown("### 当前账号")
                    account_html = gr.HTML(_account_html())
                    gr.Markdown(
                        "短信登录若提示滑块/安全验证，可改用浏览器登录态导入（见下方折叠区）。"
                    )
                    with gr.Row():
                        login_phone = gr.Textbox(
                            label="手机号",
                            placeholder="请输入手机号",
                            scale=2,
                        )
                        login_area = gr.Dropdown(
                            choices=AREA_CHOICES,
                            value=initial_area,
                            label="国家/地区",
                            scale=1,
                        )
                        send_button = gr.Button("发送验证码", variant="secondary")
                    with gr.Row():
                        sms_code = gr.Textbox(
                            label="短信验证码",
                            placeholder="6 位验证码",
                            max_length=8,
                        )
                        login_button = gr.Button(
                            "验证码登录", variant="primary", elem_classes="xm-primary-btn"
                        )
                    login_feedback = gr.Markdown("")
                    with gr.Accordion("导入浏览器登录态（登录/滑块受限时使用）", open=False):
                        gr.Markdown(
                            f"先在浏览器登录 [{LOGIN_URL}]({LOGIN_URL})，"
                            "然后从开发者工具中复制 cookie：`HDCN`（门票 ticket，可能带时间戳后缀）和 "
                            "`uuid`。也可以直接粘贴整段 cookie 字符串。"
                        )
                        cookie_input = gr.Textbox(
                            label="Cookie 字符串（可选）",
                            placeholder="HDCN=...; uuid=...",
                            lines=3,
                        )
                        with gr.Row():
                            ticket_input = gr.Textbox(
                                label="ticket / HDCN",
                                type="password",
                                placeholder="登录 ticket",
                            )
                            uuid_input = gr.Textbox(
                                label="uuid",
                                type="password",
                                placeholder="登录 uuid",
                            )
                        import_button = gr.Button(
                            "导入登录态", variant="primary", elem_classes="xm-primary-btn"
                        )
                        import_feedback = gr.Markdown("")
                    with gr.Row():
                        logout_button = gr.Button("退出登录", variant="secondary")
                    gr.Markdown(
                        "<div class='xm-note'>登录态只保存在本机凭据文件中，"
                        "不会上传到第三方服务。请勿分享 cookie 或在公共电脑上保存。</div>"
                    )
                    gr.Markdown("### 登录态文件（跨设备迁移）")
                    with gr.Row():
                        export_login_button = gr.Button(
                            "导出登录态",
                            variant="secondary",
                            elem_classes="xm-stop-btn",
                        )
                        import_login_file = gr.File(
                            label="导入登录态（JSON）",
                            file_types=[".json"],
                            type="filepath",
                            scale=2,
                        )
                    export_login_file = gr.File(
                        label="导出的登录态文件", visible=False
                    )
                    login_file_feedback = gr.Markdown(
                        "把本机登录态（ticket/uuid）导出为文件，可在另一台电脑导入，"
                        "免去重新短信登录。**文件等同账号密码**：仅限本人可信设备之间"
                        "迁移，勿分享；导入时会先向小芒校验有效性。"
                    )

            with gr.Tab("演出与票档", id="event"):
                with gr.Column(elem_classes=["xm-panel"]):
                    gr.Markdown("### 加载演出")
                    with gr.Row():
                        goods_input = gr.Textbox(
                            label="小芒演出链接 / 商品 ID",
                            value=initial_goods,
                            placeholder="例如 279306 或 https://xm.mgtv.com/shop/detail/279306.html",
                            scale=4,
                        )
                        load_button = gr.Button(
                            "加载演出", variant="primary", elem_classes="xm-primary-btn"
                        )
                    event_info = gr.Markdown(
                        "尚未加载演出。输入商品 ID 或链接后点击「加载演出」。",
                        elem_classes="xm-event",
                    )
                    with gr.Accordion("搜一搜演出/商品（可选）", open=False):
                        with gr.Row():
                            search_input = gr.Textbox(
                                label="关键词",
                                placeholder="例如：演唱会、音乐节、CP31",
                            )
                            search_button = gr.Button("搜索")
                        search_results = gr.Dropdown(
                            label="搜索结果",
                            choices=[],
                            value=None,
                        )
                        with gr.Row():
                            fill_search_button = gr.Button("填入商品 ID")
                        search_feedback = gr.Markdown("")
                    gr.Markdown("### 选择票档与观演人")
                    sku_dropdown = gr.Dropdown(
                        label="票档",
                        choices=[],
                        value=None,
                        info="每个票档显示场次、价格和库存提示；加载后请选择要抢的票档。",
                    )
                    with gr.Row():
                        quantity = gr.Number(
                            label="购票数量",
                            value=int(settings.get("goods_num") or 1),
                            minimum=1,
                            maximum=10,
                            precision=0,
                        )
                        contact_phone = gr.Textbox(
                            label="联系人手机号",
                            value=initial_contact,
                            placeholder="用于订单联系",
                        )
                    viewers_dropdown = gr.Dropdown(
                        label="实名观演人（按顺序使用）",
                        choices=[],
                        value=None,
                        multiselect=True,
                        info="需要实名制的演出必须选择。多选时按勾选顺序填入 idcard_ids。",
                    )
                    with gr.Row():
                        refresh_viewers_button = gr.Button("刷新观演人")
                    viewer_info = gr.Markdown("登录并加载演出后可读取常用观演人。")
                    gr.Markdown(
                        "<div class='xm-warning'>抢票前请确认观演人已在「常用观演人」中完成实名；"
                        "开售后观演人信息可能无法修改。</div>"
                    )
                    gr.Markdown("### 配置导入 / 导出")
                    with gr.Row():
                        export_button = gr.Button(
                            "导出配置",
                            variant="secondary",
                            elem_classes="xm-stop-btn",
                        )
                        import_file = gr.File(
                            label="导入配置（JSON）",
                            file_types=[".json"],
                            type="filepath",
                            scale=2,
                        )
                    export_file = gr.File(label="导出的配置文件", visible=False)
                    export_feedback = gr.Markdown("")
                    import_feedback = gr.Markdown(
                        "导出的 JSON 包含演出与全部票档的快照、所选票档/数量/观演人，"
                        "以及开售时间、重试间隔等抢票设置；导入会回填本页与"
                        "「开始抢票」页的全部字段（票档库存会重新实时读取）。"
                    )

            with gr.Tab("开始抢票", id="run"):
                with gr.Column(elem_classes=["xm-panel"]):
                    gr.Markdown("### 导入抢票配置")
                    run_import_file = gr.File(
                        label="导入抢票配置（JSON）",
                        file_types=[".json"],
                        type="filepath",
                    )
                    run_import_summary = gr.Markdown(
                        "在这里导入「演出与票档」页导出的 xmt-config JSON，"
                        "下方会显示**要抢的演出、票档、数量与开售时间**概要，"
                        "并自动回填全部抢票设置——开抢前先核对这里。"
                    )
                    gr.Markdown("### 开售与重试设置")
                    with gr.Row():
                        start_time_input = gr.Textbox(
                            label="开售时间（北京时间）",
                            value=str(settings.get("start_time") or ""),
                            placeholder="2026-12-31 20:00:00；留空则立即运行或按页面倒计时",
                            scale=2,
                        )
                        interval_input = gr.Number(
                            label="重试间隔（毫秒）",
                            value=int(settings.get("interval_ms") or DEFAULT_INTERVAL_MS),
                            minimum=200,
                            maximum=5000,
                            precision=0,
                        )
                        duration_input = gr.Number(
                            label="最长运行（分钟）",
                            value=int(settings.get("duration_minutes") or DEFAULT_DURATION_MINUTES),
                            minimum=1,
                            maximum=120,
                            precision=0,
                        )
                    with gr.Row():
                        order_mode_input = gr.Dropdown(
                            label="下单接口模式",
                            choices=[
                                ("自动：优先订单队列，必要时回退直接下单", "auto"),
                                ("仅订单队列（/order/create）", "queue"),
                                ("直接下单（/order/goods/order）", "direct"),
                            ],
                            value=str(settings.get("order_mode") or "auto"),
                        )
                        submit_at_start_input = gr.Checkbox(
                            label="开售瞬间直接下单重试",
                            value=bool(settings.get("submit_at_start", True)),
                            info="勾选后会直接提交订单；取消勾选则先看库存，有票才下单（适合回流票）。",
                        )
                        auto_payment_input = gr.Checkbox(
                            label="成功后自动获取支付码",
                            value=bool(settings.get("auto_payment", True)),
                            info="仅生成支付链接/二维码，不会自动付款。",
                        )
                    order_note_input = gr.Textbox(
                        label="订单备注（可选）",
                        value=str(settings.get("order_note") or ""),
                        placeholder="部分活动把备注设为必填；一般留空即可",
                        info="本工具只抢一个票档，该备注会用于当前订单的各个子订单行。",
                    )
                    with gr.Row():
                        start_button = gr.Button(
                            "开始抢票",
                            variant="primary",
                            size="lg",
                            elem_classes="xm-primary-btn",
                        )
                        stop_button = gr.Button(
                            "停止",
                            variant="stop",
                            size="lg",
                            elem_classes="xm-stop-btn",
                        )
                    run_feedback = gr.Markdown("")
                    gr.Markdown(
                        "<div class='xm-warning'>开售时间按北京时间（UTC+8）计算。"
                        "如果订单成功创建，工具会停止继续下单并显示支付信息；"
                        "排队任务已提交后，停止按钮不会撤销该订单。</div>"
                    )
                run_status = gr.HTML(_status_html("idle", None))
                result_html = gr.HTML("")
                qr_image = gr.Image(
                    label="支付二维码",
                    type="filepath",
                    visible=False,
                    height=320,
                    elem_classes="xm-qr",
                )
                with gr.Column(elem_classes=["xm-panel"]):
                    gr.Markdown("### 运行日志")
                    log_box = gr.Textbox(
                        label="",
                        value="",
                        lines=16,
                        max_lines=24,
                        interactive=False,
                        autoscroll=True,
                        elem_classes="xm-log",
                        show_label=False,
                    )

            with gr.Tab("使用说明", id="guide"):
                gr.Markdown(_guide_markdown(), elem_classes="xm-tips")

        gr.HTML(
            "<div class='xm-footer'>"
            "小芒抢票助手 · 非官方工具 · 仅供个人学习与自用 · "
            "请遵守平台规则和当地法律"
            "</div>"
        )

        # ------------------------------------------------------------------
        # event wiring
        # ------------------------------------------------------------------
        send_button.click(
            fn=_send_code,
            inputs=[login_phone, login_area],
            outputs=[login_feedback],
        )
        login_button.click(
            fn=_login_with_code,
            inputs=[
                login_phone,
                sms_code,
                login_area,
                goods_input,
                sku_dropdown,
                quantity,
            ],
            outputs=[
                account_html,
                login_feedback,
                sms_code,
                contact_phone,
                viewers_dropdown,
                viewer_info,
            ],
        )
        import_button.click(
            fn=_import_login_state,
            inputs=[
                cookie_input,
                ticket_input,
                uuid_input,
                login_area,
                goods_input,
                sku_dropdown,
                quantity,
            ],
            outputs=[
                account_html,
                import_feedback,
                ticket_input,
                uuid_input,
                cookie_input,
                contact_phone,
                viewers_dropdown,
                viewer_info,
            ],
        )
        logout_button.click(
            fn=_logout,
            inputs=None,
            outputs=[account_html, login_feedback, viewers_dropdown, viewer_info],
        )
        export_login_button.click(
            fn=_export_login_state,
            inputs=None,
            outputs=[export_login_file, login_file_feedback],
        )
        import_login_file.change(
            fn=_import_login_file,
            inputs=[import_login_file, goods_input, sku_dropdown, quantity],
            outputs=[
                account_html,
                login_file_feedback,
                contact_phone,
                viewers_dropdown,
                viewer_info,
            ],
        )

        load_button.click(
            fn=_load_product,
            inputs=[goods_input, quantity],
            outputs=[
                event_info,
                sku_dropdown,
                viewers_dropdown,
                viewer_info,
                start_time_input,
            ],
        )
        goods_input.submit(
            fn=_load_product,
            inputs=[goods_input, quantity],
            outputs=[
                event_info,
                sku_dropdown,
                viewers_dropdown,
                viewer_info,
                start_time_input,
            ],
        )
        refresh_viewers_button.click(
            fn=_refresh_viewers,
            inputs=[goods_input, sku_dropdown, quantity, viewers_dropdown],
            outputs=[viewers_dropdown, viewer_info],
        )
        sku_dropdown.change(
            fn=_refresh_viewers,
            inputs=[goods_input, sku_dropdown, quantity, viewers_dropdown],
            outputs=[viewers_dropdown, viewer_info],
        )
        export_button.click(
            fn=_export_config,
            inputs=[
                goods_input,
                sku_dropdown,
                quantity,
                viewers_dropdown,
                contact_phone,
                start_time_input,
                interval_input,
                duration_input,
                order_mode_input,
                submit_at_start_input,
                auto_payment_input,
                order_note_input,
            ],
            outputs=[export_file, export_feedback],
        )
        import_config_outputs = [
            goods_input,
            quantity,
            contact_phone,
            start_time_input,
            interval_input,
            duration_input,
            order_mode_input,
            submit_at_start_input,
            auto_payment_input,
            order_note_input,
            event_info,
            sku_dropdown,
            viewers_dropdown,
            viewer_info,
            import_feedback,
            run_import_summary,
        ]
        import_file.change(
            fn=_import_config,
            inputs=[import_file],
            outputs=import_config_outputs,
        )
        run_import_file.change(
            fn=_import_config,
            inputs=[run_import_file],
            outputs=import_config_outputs,
        )

        search_button.click(
            fn=_search_events,
            inputs=[search_input],
            outputs=[search_results, search_feedback],
        )
        search_input.submit(
            fn=_search_events,
            inputs=[search_input],
            outputs=[search_results, search_feedback],
        )
        fill_search_button.click(
            fn=_fill_search_result,
            inputs=[search_results],
            outputs=[goods_input, search_feedback],
        )

        start_button.click(
            fn=_on_start,
            inputs=[
                goods_input,
                sku_dropdown,
                quantity,
                viewers_dropdown,
                contact_phone,
                start_time_input,
                interval_input,
                duration_input,
                order_mode_input,
                submit_at_start_input,
                auto_payment_input,
                order_note_input,
            ],
            outputs=[run_feedback],
        )
        stop_button.click(fn=_on_stop, inputs=None, outputs=[run_feedback])

        timer = gr.Timer(0.8, active=True)
        timer.tick(
            fn=_poll_run,
            inputs=None,
            outputs=[run_status, result_html, log_box, qr_image],
            show_progress="hidden",
        )
        demo.load(
            fn=_account_html,
            inputs=None,
            outputs=[account_html],
            show_progress="hidden",
        )

    if hasattr(demo, "_queue") and demo._queue is not None:
        demo._queue.sleep_when_free = 0.05
        demo._queue.progress_update_sleep_when_free = 0.1

    allowed_paths = [str(STORE.root)]
    demo.queue(default_concurrency_limit=8)
    demo.launch(
        inbrowser=inbrowser,
        server_name=server_name,
        server_port=server_port,
        allowed_paths=allowed_paths,
        footer_links=[],
        favicon_path=favicon,
        css_paths=[asset_styles],
        quiet=True,
        prevent_thread_lock=True,
    )
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        loguru.logger.info("收到 Ctrl+C，正在退出")
        demo.close()


__all__ = ["ui_cmd"]
