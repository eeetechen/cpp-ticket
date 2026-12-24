"""Gradio desktop UI for the CPP ticket helper (native iOS App mode)."""

from __future__ import annotations

import base64
import html
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from util.env_sanitize import sanitize_no_proxy_for_httpx

# Gradio imports httpx.  The sanitizer must run before the first Gradio import
# on macOS terminals whose NO_PROXY contains IPv6 entries.
sanitize_no_proxy_for_httpx()

import gradio as gr
import loguru

from app_version import get_app_version
from cpp_ticket.app_auth import AppAuthClient
from cpp_ticket.app_client import AppCppClient
from cpp_ticket.constants import (
    APP_NAME,
    DEFAULT_DURATION_MINUTES,
    DEFAULT_INTERVAL_MS,
    DEFAULT_WARMUP_SECONDS,
    LOGIN_URL,
    MAX_DURATION_MINUTES,
    MAX_INTERVAL_MS,
    MAX_WARMUP_SECONDS,
    MIN_INTERVAL_MS,
    PAY_CHANNELS,
    USER_TICKETS_URL,
)
from cpp_ticket.exceptions import CppError
from cpp_ticket.har_import import HarImportError, import_har_auth
from cpp_ticket.models import (
    Credentials,
    EventInfo,
    RunConfig,
    TicketType,
    format_time_ms,
    mask_phone,
)
from cpp_ticket.notify import (
    NOTIFY_EVENTS,
    NotificationConfig,
    TicketNotifier,
)
from cpp_ticket.parsing import parse_event_id
from cpp_ticket.runner import RunManager, RunnerSnapshot, RunResult, parse_start_time
from cpp_ticket.store import CredentialStore, extract_login_state
from util.paths import resource_path

STORE = CredentialStore()
RUNNER = RunManager(
    STORE,
    notifier_factory=lambda log: TicketNotifier(STORE.load_notification_config(), log=log),
)
_APP_LOGIN_LOCK = threading.Lock()
_PENDING_APP_LOGIN: AppAuthClient | None = None
_PENDING_APP_PHONE = ""

_NOTIFY_EVENT_CHOICES = [
    ("下单成功", "success"),
    ("结果不确定", "uncertain"),
    ("需人工处理（校验/答题）", "blocked"),
    ("运行失败/超时", "failed"),
    ("手动停止", "stopped"),
]


# ---------------------------------------------------------------------------
# small presentation helpers
# ---------------------------------------------------------------------------
def _e(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _data_uri(path: Path) -> str:
    if not path.is_file():
        return ""
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _plain_text(value: str, *, limit: int = 180) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", str(value or ""))
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


def _mask_account(account: str) -> str:
    text = str(account or "")
    if not text:
        return "未记录账号"
    if "@" in text:
        name, _, domain = text.partition("@")
        return (name[:2] + "***@" + domain) if len(name) > 2 else "***@" + domain
    if text.isdigit():
        return mask_phone(text)
    return text[:2] + "***" if len(text) > 2 else "***"


def _safe_int(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(maximum, parsed))


def _close_quietly(client: Any) -> None:
    close = getattr(client, "close", None)
    if callable(close):
        close()


def _header_html(credentials: Credentials | None = None) -> str:
    creds = credentials if credentials is not None else STORE.load()
    icon_data = _data_uri(resource_path("assets", "icon.png"))
    version = get_app_version()
    if not creds.is_logged_in:
        status_cls = "cpp-header__status--off"
        dot_cls = "cpp-dot--off"
        status_text = "未登录 · 请前往「账号与通知」登录"
    elif creds.account_status == 2:
        status_cls = "cpp-header__status--warn"
        dot_cls = "cpp-dot--warn"
        name = _e(creds.nickname or _mask_account(creds.account) or "CPP 账号")
        status_text = f"{name} · 尚未完成答题"
    else:
        status_cls = "cpp-header__status--ok"
        dot_cls = "cpp-dot--ok"
        name = _e(creds.nickname or _mask_account(creds.account) or "CPP 账号")
        status_text = f"已登录 · {name}"

    icon_tag = (
        f'<img class="cpp-header__icon" src="{icon_data}" alt="CPP抢票助手">' if icon_data else ""
    )
    return (
        '<header class="cpp-header">'
        '<div class="cpp-header__brand">'
        f"{icon_tag}"
        "<div>"
        '<div class="cpp-header__title-row">'
        f'<h1 class="cpp-header__title">{_e(APP_NAME)}</h1>'
        f'<span class="cpp-header__ver">v{_e(version)} · 原生 App 协议</span>'
        "</div>"
        '<div class="cpp-header__sub">AllCPP 本地抢票工作台 · 账号与配置仅存本机</div>'
        "</div>"
        "</div>"
        f'<div class="cpp-header__status {status_cls}">'
        f'<span class="cpp-dot {dot_cls}"></span>'
        f"<span>{status_text}</span>"
        "</div>"
        "</header>"
    )


def _account_html(credentials: Credentials | None = None) -> str:
    creds = credentials if credentials is not None else STORE.load()
    if not creds.is_logged_in:
        return (
            '<div class="cpp-account-card cpp-account-card--empty">'
            "尚未登录。推荐使用下方「原生 App 短信登录」，或展开备用方式导入 Stream HAR 抓包 / 浏览器 Cookie。"
            "</div>"
        )
    name = _e(creds.nickname or "CPP 账号")
    account = _e(_mask_account(creds.account))
    uid = f" · UID {creds.user_id}" if creds.user_id else ""
    verified = "已验证" if creds.verified else "待验证"
    status = ""
    if creds.account_status == 2:
        status = (
            '<div class="cpp-account-warning">'
            "⚠️ 该账号还未完成答题，购票前请先到官方 CPP App / 官网完成答题。"
            "</div>"
        )
    return (
        '<div class="cpp-account-card">'
        f"✅ 已登录：<strong>{name}</strong> · {account}{uid}"
        f'<span style="color:#4b5563"> · {verified}</span>'
        f"{status}"
        "</div>"
    )


def _event_html(event: EventInfo) -> str:
    description = _plain_text(event.description)
    image = (
        f'<img class="cpp-event__cover" src="{_e(event.logo_url)}" alt="">'
        if event.logo_url
        else ""
    )
    link = f'<a href="{_e(event.detail_url)}" target="_blank">打开 CPP 官方页面 ↗</a>'
    return (
        '<div class="cpp-event-card">'
        f"{image}"
        '<div class="cpp-event-card__body">'
        f'<div class="cpp-kicker">{_e(event.type_name or "同人活动")}</div>'
        f"<h3>{_e(event.name)}</h3>"
        f'<div class="cpp-event-meta">{_e(event.date_range)}</div>'
        f'<div class="cpp-event-meta">{_e(event.place)}</div>'
        + (
            f'<div class="cpp-note" style="margin-top:4px">{_e(description)}</div>'
            if description
            else ""
        )
        + f'<div class="cpp-event-links">{link}</div>'
        "</div>"
        "</div>"
    )


def _ticket_state(ticket: TicketType) -> dict[str, Any]:
    return {
        "id": ticket.id,
        "name": ticket.name,
        "price": ticket.price,
        "remainder": ticket.remainder,
        "purchase_num": ticket.purchase_num,
        "lock_num": ticket.lock_num,
        "sell_start_ms": ticket.sell_start_ms,
        "realname_auth": ticket.realname_auth,
        "square": ticket.square,
        "label": ticket.label,
    }


def _ticket_limit(ticket: dict[str, Any]) -> int:
    limit = int(ticket.get("purchase_num") or 0)
    return max(1, min(4, limit)) if limit else 4


def _ticket_remaining_quota(ticket: dict[str, Any]) -> int | None:
    limit = int(ticket.get("purchase_num") or 0)
    if not limit:
        return None
    locked = int(ticket.get("lock_num") or 0)
    return max(0, limit - locked)


def _ticket_note(ticket: dict[str, Any] | None) -> str:
    if not ticket:
        return ""
    price = int(ticket.get("price") or 0) / 100
    remainder = int(ticket.get("remainder") or 0)
    limit = int(ticket.get("purchase_num") or 0)
    locked = int(ticket.get("lock_num") or 0)
    limit_text = f"{limit} 张" + (f"（已锁 {locked}）" if locked else "") if limit else "不限"
    sale_text = (
        format_time_ms(ticket["sell_start_ms"]) if ticket.get("sell_start_ms") else "未公布 / 即时"
    )
    realname_text = (
        "<strong>需要实名</strong>（勾选人数须等于数量）"
        if ticket.get("realname_auth")
        else "无需实名购票人"
    )
    square = f"（{_e(ticket.get('square'))}）" if ticket.get("square") else ""
    return (
        '<div class="cpp-ticket-note">'
        f'<div class="cpp-ticket-note__full">票档：<strong>{_e(ticket.get("name"))}</strong>{square}</div>'
        f"<div>单价：<strong>¥{price:.2f}</strong></div>"
        f"<div>当前余票：<strong>{remainder}</strong></div>"
        f"<div>每人限购：{limit_text}</div>"
        f"<div>开售时间：{_e(sale_text)}</div>"
        f'<div class="cpp-ticket-note__full">实名要求：{realname_text}</div>'
        "</div>"
    )


def _order_summary_html(
    tickets_state: dict[str, Any] | None,
    ticket_value: str | None,
    quantity: float | int | None,
    selected_purchasers: list[str] | None,
) -> str:
    state = tickets_state or {}
    ticket = state.get(str(ticket_value or ""))
    if not isinstance(ticket, dict):
        return (
            '<div class="cpp-summary-card cpp-summary-card--empty">'
            "请在左侧加载活动并选择票档，此处会实时汇总待下单信息。"
            "</div>"
        )
    event_meta = state.get("__event__") if isinstance(state.get("__event__"), dict) else {}
    event_name = str(event_meta.get("name") or f"活动 {event_meta.get('id', '')}").strip()
    count = _safe_int(quantity, 1, minimum=1, maximum=_ticket_limit(ticket))
    total_yuan = int(ticket.get("price") or 0) * count / 100
    selected_count = len(selected_purchasers or [])
    quota = _ticket_remaining_quota(ticket)

    if quota is not None and quota < count:
        badge_cls = "cpp-summary-card__badge--warn"
        badge_text = f"剩余限购额度不足（可再购 {quota} 张）"
    elif ticket.get("realname_auth"):
        if selected_count == count:
            badge_cls = "cpp-summary-card__badge--ok"
            badge_text = f"实名购票人已就绪（{selected_count}/{count}）"
        else:
            badge_cls = "cpp-summary-card__badge--warn"
            badge_text = f"需要实名：已选 {selected_count} 位，需恰好 {count} 位"
    elif selected_count > count:
        badge_cls = "cpp-summary-card__badge--warn"
        badge_text = f"已选购票人 {selected_count} 位超过购买数量 {count}"
    else:
        badge_cls = "cpp-summary-card__badge--ok"
        badge_text = "非实名票档 · 配置就绪"

    return (
        '<div class="cpp-summary-card">'
        '<div class="cpp-summary-card__head">'
        f"<strong>{_e(event_name)} · {_e(ticket.get('name'))} × {count}</strong>"
        f'<span class="cpp-summary-card__price">¥{total_yuan:.2f}</span>'
        "</div>"
        '<div class="cpp-summary-card__meta">'
        "下单通道：原生 App 支付宝下单（仅建单，成功后在官方 App「待付款」手动付款）"
        "</div>"
        f'<span class="cpp-summary-card__badge {badge_cls}">{_e(badge_text)}</span>'
        "</div>"
    )


def _notify_summary_html(config: NotificationConfig | None = None) -> str:
    cfg = config if config is not None else STORE.load_notification_config()
    remote_names = [name for name in cfg.channel_names if name != "local"]
    remote_text = "、".join(remote_names) if remote_names else "未配置"
    issues = cfg.validation_issues()
    issue_html = (
        "".join(f'<div style="color:#b91c1c">⚠️ {_e(item)}</div>' for item in issues)
        if issues
        else ""
    )
    return (
        '<div class="cpp-notify-summary">'
        f"<div>当前启用渠道：<strong>{_e(cfg.channel_summary)}</strong></div>"
        f"<div>已启用远程推送：{_e(remote_text)}</div>"
        "<div>配置仅写入本机私有文件（权限 0600）；通知正文不含账号、购票人或支付信息。</div>"
        f"{issue_html}"
        "</div>"
    )


def _purchaser_choices(purchasers: list[Any]) -> list[tuple[str, str]]:
    return [(purchaser.label, str(purchaser.id)) for purchaser in purchasers]


def _preserve_selected(current: list[str] | None, choices: list[tuple[str, str]]) -> list[str]:
    allowed = {value for _, value in choices}
    return [str(value) for value in (current or []) if str(value) in allowed]


def _load_credentials() -> Credentials:
    return STORE.load()


def _client_from_store() -> AppCppClient:
    """Use the native App protocol for ticket, buyer and order operations."""

    return AppCppClient(_load_credentials(), profile=STORE.load_app_profile())


def _login_error_text(exc: Exception) -> str:
    if isinstance(exc, CppError):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


def _enrich_native_session(credentials: Credentials) -> Credentials:
    """Add the anonymous native device cookie and App-style quoted token."""

    try:
        auth = AppAuthClient(profile=STORE.load_app_profile())
        try:
            auth.bootstrap()
            merged = dict(credentials.cookies)
            for cookie in auth.session.cookies:
                if str(cookie.name).startswith("JALKS") and cookie.value:
                    merged.setdefault(str(cookie.name), str(cookie.value))
        finally:
            auth.close()
        raw_token = merged.get("token") or credentials.token
        if raw_token:
            if not (len(raw_token) >= 2 and raw_token.startswith('"') and raw_token.endswith('"')):
                raw_token = json.dumps(raw_token, ensure_ascii=False)
            credentials.token = raw_token
            merged["token"] = raw_token
        credentials.cookies = merged
    except Exception:
        pass
    return credentials


# ---------------------------------------------------------------------------
# callbacks: account & notifications
# ---------------------------------------------------------------------------
def _send_sms(phone: str) -> str:
    """Send an SMS via the captured native App endpoint and keep its session."""

    global _PENDING_APP_LOGIN, _PENDING_APP_PHONE
    phone = str(phone or "").strip()
    if not phone:
        return "❌ 请输入手机号。"
    auth = AppAuthClient(profile=STORE.load_app_profile())
    try:
        auth.bootstrap()
        if not auth.check_phone(phone):
            auth.close()
            return "❌ 没有查到该手机号对应的已注册账号，请检查手机号。"
        message = auth.send_sms_code(phone)
    except Exception as exc:
        auth.close()
        return f"❌ 验证码发送失败：{_e(_login_error_text(exc))}"
    with _APP_LOGIN_LOCK:
        old = _PENDING_APP_LOGIN
        _PENDING_APP_LOGIN = auth
        _PENDING_APP_PHONE = phone
    if old is not None:
        old.close()
    return (
        f"✅ 已按原生 App 流程向 {_e(mask_phone(phone))} 发送验证码（{_e(message)}）。"
        "请保持页面打开并尽快输入验证码，不要连续点击发送。"
    )


def _login_sms(phone: str, code: str) -> tuple[str, str, str, Any]:
    """Exchange the SMS code using the same native session that requested it."""

    global _PENDING_APP_LOGIN, _PENDING_APP_PHONE
    phone = str(phone or "").strip()
    code = str(code or "").strip()
    if not phone or not code:
        creds = _load_credentials()
        return _header_html(creds), _account_html(creds), "❌ 请输入手机号和验证码。", gr.update()
    with _APP_LOGIN_LOCK:
        auth = _PENDING_APP_LOGIN if _PENDING_APP_PHONE == phone else None
    if auth is None:
        auth = AppAuthClient(profile=STORE.load_app_profile())
        try:
            auth.bootstrap()
        except Exception as exc:
            auth.close()
            creds = _load_credentials()
            return (
                _header_html(creds),
                _account_html(creds),
                f"❌ 原生登录初始化失败：{_e(_login_error_text(exc))}",
                gr.update(),
            )
        with _APP_LOGIN_LOCK:
            old = _PENDING_APP_LOGIN
            _PENDING_APP_LOGIN = auth
            _PENDING_APP_PHONE = phone
        if old is not None:
            old.close()
    try:
        credentials = auth.login_with_code(phone, code)
        verifier = AppCppClient(credentials, profile=auth.profile)
        try:
            credentials = verifier.sync_user()
        finally:
            verifier.close()
    except Exception as exc:
        creds = _load_credentials()
        return (
            _header_html(creds),
            _account_html(creds),
            f"❌ 短信登录失败：{_e(_login_error_text(exc))}",
            gr.update(),
        )
    STORE.save(credentials)
    STORE.save_app_profile(auth.profile)
    with _APP_LOGIN_LOCK:
        _PENDING_APP_LOGIN = None
        _PENDING_APP_PHONE = ""
    auth.close()
    name = credentials.nickname or credentials.account or phone
    return (
        _header_html(credentials),
        _account_html(credentials),
        f"✅ 原生 App 短信登录成功：**{_e(name)}**。会话已保存到本机私有文件。",
        gr.update(value=""),
    )


def _import_har_file(file_path: Any) -> tuple[str, str, str]:
    """Import native App credentials and device profile from a Stream HAR capture."""

    if not file_path:
        creds = _load_credentials()
        return _header_html(creds), _account_html(creds), gr.update()
    try:
        credentials, profile, summary = import_har_auth(str(file_path))
    except HarImportError as exc:
        creds = _load_credentials()
        return _header_html(creds), _account_html(creds), f"❌ HAR 导入失败：{_e(exc)}"
    verifier = AppCppClient(credentials, profile=profile)
    try:
        credentials = verifier.sync_user()
    except Exception as exc:
        creds = _load_credentials()
        return (
            _header_html(creds),
            _account_html(creds),
            f"❌ HAR 登录态校验失败：{_e(_login_error_text(exc))}（抓包可能已过期）。",
        )
    finally:
        _close_quietly(verifier)
    STORE.save(credentials)
    STORE.save_app_profile(profile)
    name = credentials.nickname or credentials.account or f"UID {credentials.user_id}"
    return (
        _header_html(credentials),
        _account_html(credentials),
        f"✅ HAR 抓包导入成功：**{_e(name)}**（App {_e(summary.app_version)} / iOS {_e(summary.device_version)}）。",
    )


def _import_cookie(cookie_text: str) -> tuple[str, str, str, Any]:
    cookies = extract_login_state(cookie_text)
    if not cookies:
        creds = _load_credentials()
        return (
            _header_html(creds),
            _account_html(creds),
            "❌ 没识别到 Cookie。请粘贴 `token=...; JSESSIONID=...` 或浏览器导出的 Cookie JSON。",
            gr.update(),
        )
    if not cookies.get("token"):
        creds = _load_credentials()
        return (
            _header_html(creds),
            _account_html(creds),
            "❌ Cookie 中缺少 `token`，请从 cp.allcpp.cn 重新复制。",
            gr.update(),
        )
    candidate = _enrich_native_session(
        Credentials(token=cookies["token"], cookies=cookies, updated_at=time.time())
    )
    client = AppCppClient(candidate, profile=STORE.load_app_profile())
    try:
        credentials = client.sync_user()
    except Exception as exc:
        creds = _load_credentials()
        return (
            _header_html(creds),
            _account_html(creds),
            f"❌ 登录态校验失败：{_e(_login_error_text(exc))}。若原生网关不接受网页 Cookie，请改用短信登录或 HAR 抓包。",
            gr.update(),
        )
    finally:
        _close_quietly(client)
    STORE.save(credentials)
    return (
        _header_html(credentials),
        _account_html(credentials),
        "✅ Cookie 校验通过并已保存（已按原生 App 协议验证）。",
        gr.update(value=""),
    )


def _verify_account() -> tuple[str, str, str]:
    credentials = _load_credentials()
    if not credentials.is_logged_in:
        return (
            _header_html(credentials),
            _account_html(credentials),
            "⚠️ 当前尚未登录，请先使用短信登录或导入 HAR 抓包。",
        )
    client = _client_from_store()
    try:
        verified = client.sync_user()
    except Exception as exc:
        return (
            _header_html(credentials),
            _account_html(credentials),
            f"❌ 登录态校验失败：{_e(_login_error_text(exc))}，请重新登录。",
        )
    finally:
        _close_quietly(client)
    STORE.save(verified)
    name = verified.nickname or verified.account or f"UID {verified.user_id}"
    return (
        _header_html(verified),
        _account_html(verified),
        f"✅ 原生 App 会话有效：**{_e(name)}**（UID {verified.user_id}）。",
    )


def _logout() -> tuple[str, str, str, Any, str]:
    global _PENDING_APP_LOGIN, _PENDING_APP_PHONE
    with _APP_LOGIN_LOCK:
        pending = _PENDING_APP_LOGIN
        _PENDING_APP_LOGIN = None
        _PENDING_APP_PHONE = ""
    if pending is not None:
        pending.close()
    empty = STORE.clear()
    return (
        _header_html(empty),
        _account_html(empty),
        "已退出本地登录态。服务器端会话可能需要等待自然过期。",
        gr.update(choices=[], value=[]),
        "登录后可读取购票人。",
    )


def _save_notification_settings(
    local_enabled: bool,
    sound: bool,
    events: list[str] | None,
    ntfy_url: str = "",
    ntfy_username: str = "",
    ntfy_password: str = "",
    bark_token: str = "",
    serverchan_key: str = "",
    pushplus_token: str = "",
    telegram_bot_token: str = "",
    telegram_chat_id: str = "",
    telegram_http_proxy: str = "",
) -> tuple[str, str]:
    current = STORE.load_notification_config().to_dict()
    current["local_enabled"] = bool(local_enabled)
    current["sound"] = bool(sound)
    current["events"] = [event for event in (events or []) if event in NOTIFY_EVENTS]
    current["ntfy_url"] = str(ntfy_url or "").strip()
    current["ntfy_username"] = str(ntfy_username or "").strip()
    current["ntfy_password"] = str(ntfy_password or "").strip()
    current["bark_token"] = str(bark_token or "").strip()
    current["serverchan_key"] = str(serverchan_key or "").strip()
    current["pushplus_token"] = str(pushplus_token or "").strip()
    current["telegram_bot_token"] = str(telegram_bot_token or "").strip()
    current["telegram_chat_id"] = str(telegram_chat_id or "").strip()
    current["telegram_http_proxy"] = str(telegram_http_proxy or "").strip()
    config = NotificationConfig.from_mapping(current).normalized()
    issues = config.validation_issues()
    if issues:
        return _notify_summary_html(config), "❌ 配置校验失败：" + "；".join(_e(i) for i in issues)
    try:
        STORE.save_notification_config(config)
    except OSError as exc:
        return _notify_summary_html(config), f"❌ 保存通知配置失败：{_e(exc)}"
    return _notify_summary_html(config), "✅ 通知设置已保存到本机私有文件，将在下次抢票生效。"


def _test_notification(
    local_enabled: bool,
    sound: bool,
    events: list[str] | None,
    ntfy_url: str = "",
    ntfy_username: str = "",
    ntfy_password: str = "",
    bark_token: str = "",
    serverchan_key: str = "",
    pushplus_token: str = "",
    telegram_bot_token: str = "",
    telegram_chat_id: str = "",
    telegram_http_proxy: str = "",
) -> tuple[str, str]:
    summary_html, save_msg = _save_notification_settings(
        local_enabled,
        sound,
        events,
        ntfy_url,
        ntfy_username,
        ntfy_password,
        bark_token,
        serverchan_key,
        pushplus_token,
        telegram_bot_token,
        telegram_chat_id,
        telegram_http_proxy,
    )
    if save_msg.startswith("❌"):
        return summary_html, save_msg
    config = STORE.load_notification_config()
    notifier = TicketNotifier(config)
    if not notifier.channel_ids:
        return summary_html, "⚠️ 未启用任何通知渠道（请开启本机通知或填写 ntfy / 其他远程渠道）。"
    results = notifier.send(
        "AllCPP 通知测试",
        "这是一条测试通知，不代表抢票结果。",
    )
    delivered = sum(1 for item in results if item.ok)
    if delivered == len(results):
        return summary_html, f"✅ 测试通知已送达（{delivered}/{len(results)} 个渠道）。"
    failed = "、".join(f"{item.channel}: {item.error}" for item in results if not item.ok)
    return summary_html, f"⚠️ 测试通知部分失败（{delivered}/{len(results)} 送达）：{_e(failed)}"


# ---------------------------------------------------------------------------
# callbacks: event, ticket and purchasers
# ---------------------------------------------------------------------------
def _refresh_purchasers(
    selected: list[str] | None,
) -> tuple[Any, str]:
    credentials = _load_credentials()
    if not credentials.is_logged_in:
        return (
            gr.update(choices=[], value=[]),
            "登录后可读取常用购票人。",
        )
    client = _client_from_store()
    try:
        purchasers = client.get_purchasers()
    except Exception as exc:
        return (
            gr.update(choices=[], value=[]),
            f"❌ 读取购票人失败：{_e(exc)}",
        )
    finally:
        _close_quietly(client)
    choices = _purchaser_choices(purchasers)
    selected_values = _preserve_selected(selected, choices)
    if not choices:
        info = "账号下暂无常用购票人。请先在官方 CPP App 的「购票人管理」中添加实名信息。"
    else:
        info = f"已读取 {len(choices)} 位常用购票人；实名票档请按购买数量勾选。"
    return gr.update(choices=choices, value=selected_values), info


def _load_event(
    event_input: str,
    current_ticket: str | None,
    current_quantity: float | int | None,
    current_purchasers: list[str] | None,
) -> tuple[Any, ...]:
    try:
        event_id = parse_event_id(event_input)
    except ValueError as exc:
        return (
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            f"❌ {_e(exc)}",
        )

    client = _client_from_store()
    try:
        event = client.get_event(event_id)
        ticket_data = client.get_ticket_data(event_id)
    except CppError as exc:
        return (
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            gr.update(),
            f"❌ 加载失败：{_e(exc)}",
        )
    finally:
        _close_quietly(client)

    if not event.name and ticket_data.event.name:
        event.name = ticket_data.event.name
    tickets = ticket_data.tickets
    if not tickets:
        empty_summary = _order_summary_html({}, None, 1, [])
        return (
            _event_html(event),
            gr.update(choices=[], value=None),
            gr.update(),
            gr.update(),
            gr.update(choices=[], value=[]),
            "",
            {},
            empty_summary,
            "",
            "❌ 该活动当前没有可售票档（或尚未公布票档）。",
        )

    choices = [(ticket.label, str(ticket.id)) for ticket in tickets]
    allowed = {str(ticket.id) for ticket in tickets}
    ticket_id = str(current_ticket or "")
    if ticket_id not in allowed:
        ticket_id = str(tickets[0].id)
    selected_ticket = next(ticket for ticket in tickets if str(ticket.id) == ticket_id)
    selected_dict = _ticket_state(selected_ticket)
    limit = _ticket_limit(selected_dict)
    quantity = _safe_int(current_quantity, 1, minimum=1, maximum=limit)
    start_update = (
        format_time_ms(selected_ticket.sell_start_ms)
        if selected_ticket.sell_start_ms
        else gr.update()
    )
    state: dict[str, Any] = {str(ticket.id): _ticket_state(ticket) for ticket in tickets}
    state["__event__"] = {
        "id": event.id,
        "name": event.name,
        "date": event.date_range,
        "place": event.place,
    }

    logged_in = _load_credentials().is_logged_in
    if logged_in:
        purchaser_update, purchaser_info = _refresh_purchasers(current_purchasers)
        selected_purchasers = list(purchaser_update.get("value") or [])
    else:
        purchaser_update = gr.update(choices=[], value=[])
        selected_purchasers = []
        purchaser_info = "登录后可读取常用购票人；当前仍可预览活动与票档。"

    summary = _order_summary_html(state, ticket_id, quantity, selected_purchasers)
    feedback = f"✅ 已加载 **{_e(event.name)}**，共 {len(tickets)} 个票档。" + (
        " 登录后可选择实名购票人。" if not logged_in else ""
    )
    return (
        _event_html(event),
        gr.update(choices=choices, value=ticket_id),
        gr.update(value=quantity, maximum=limit),
        start_update,
        purchaser_update,
        _ticket_note(selected_dict),
        state,
        summary,
        purchaser_info,
        feedback,
    )


def _on_ticket_change(
    ticket_value: str | None,
    current_quantity: float | int | None,
    selected_purchasers: list[str] | None,
    tickets_state: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any]:
    state = tickets_state or {}
    ticket = state.get(str(ticket_value or ""))
    if not isinstance(ticket, dict):
        return gr.update(), gr.update(), gr.update(), _order_summary_html(state, None, 1, [])
    limit = _ticket_limit(ticket)
    quantity = _safe_int(current_quantity, 1, minimum=1, maximum=limit)
    start_update = (
        format_time_ms(ticket.get("sell_start_ms")) if ticket.get("sell_start_ms") else gr.update()
    )
    return (
        _ticket_note(ticket),
        gr.update(value=quantity, maximum=limit),
        start_update,
        _order_summary_html(state, ticket_value, quantity, selected_purchasers),
    )


def _refresh_summary(
    ticket_value: str | None,
    quantity: float | int | None,
    selected_purchasers: list[str] | None,
    tickets_state: dict[str, Any] | None,
) -> str:
    return _order_summary_html(tickets_state, ticket_value, quantity, selected_purchasers)


# ---------------------------------------------------------------------------
# callbacks: run
# ---------------------------------------------------------------------------
def _on_start(
    event_input: str,
    ticket_value: str | None,
    quantity: float | int | None,
    selected_purchasers: list[str] | None,
    start_time: str,
    interval_ms: float | int | None,
    duration_minutes: float | int | None,
    warmup_seconds: float | int | None,
    submit_at_start: bool,
    tickets_state: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any, Any]:
    unchanged = (gr.update(), gr.update(), gr.update(), gr.update())

    if RUNNER.is_running:
        return ("⚠️ 当前已有抢票任务在运行，请先停止或等待结束。", *unchanged)
    credentials = _load_credentials()
    if not credentials.is_logged_in:
        return ("❌ 请先在「账号与通知」中登录 AllCPP 账号。", *unchanged)
    try:
        event_id = parse_event_id(event_input)
    except ValueError as exc:
        return (f"❌ {_e(exc)}", *unchanged)
    try:
        ticket_id = int(ticket_value or 0)
    except (TypeError, ValueError):
        ticket_id = 0
    if not ticket_id:
        return ("❌ 请先加载活动并选择票档。", *unchanged)

    state = tickets_state or {}
    event_meta = state.get("__event__") if isinstance(state.get("__event__"), dict) else {}
    loaded_event_id = int(event_meta.get("id") or 0)
    if loaded_event_id and loaded_event_id != event_id:
        return ("❌ 活动输入框已修改，请先点击「加载活动」刷新票档后再开始。", *unchanged)

    ticket = state.get(str(ticket_id))
    if not isinstance(ticket, dict):
        return ("❌ 票档信息已失效，请重新加载活动。", *unchanged)

    try:
        raw_count = int(quantity)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ("❌ 购买数量必须是正整数。", *unchanged)
    limit = _ticket_limit(ticket)
    if raw_count < 1 or raw_count > limit:
        return (f"❌ 购买数量需在 1–{limit} 张之间。", *unchanged)
    quota = _ticket_remaining_quota(ticket)
    if quota is not None and quota < raw_count:
        return (
            f"❌ 该票档每人限购 {ticket.get('purchase_num')} 张，已锁 {ticket.get('lock_num')} 张，最多还可购 {quota} 张。",
            *unchanged,
        )

    purchaser_ids = [
        int(value)
        for value in (selected_purchasers or [])
        if str(value).isdigit() and int(value) > 0
    ]
    if ticket.get("realname_auth") and len(purchaser_ids) != raw_count:
        return (f"❌ 该票档需要实名购票人，请勾选恰好 {raw_count} 位购票人。", *unchanged)
    if len(purchaser_ids) > raw_count:
        return ("❌ 勾选的购票人数量不能多于购买数量。", *unchanged)

    clean_start = str(start_time or "").strip()
    if clean_start:
        try:
            parse_start_time(clean_start)
        except ValueError as exc:
            return (f"❌ {_e(exc)}", *unchanged)

    interval = _safe_int(
        interval_ms, DEFAULT_INTERVAL_MS, minimum=MIN_INTERVAL_MS, maximum=MAX_INTERVAL_MS
    )
    duration = _safe_int(
        duration_minutes, DEFAULT_DURATION_MINUTES, minimum=1, maximum=MAX_DURATION_MINUTES
    )
    warmup = _safe_int(
        warmup_seconds, DEFAULT_WARMUP_SECONDS, minimum=0, maximum=MAX_WARMUP_SECONDS
    )

    try:
        client = _client_from_store()
        config = RunConfig(
            event_id=event_id,
            ticket_type_id=ticket_id,
            ticket_name=str(ticket.get("name") or ""),
            event_name=str(event_meta.get("name") or ""),
            count=raw_count,
            purchaser_ids=purchaser_ids,
            start_time=clean_start,
            interval_ms=interval,
            duration_minutes=duration,
            warmup_seconds=warmup,
            payment_channel="alipay",
            submit_at_start=bool(submit_at_start),
        )
        RUNNER.start(config, client)
    except Exception as exc:
        return (f"❌ 启动失败：{_e(_login_error_text(exc))}", *unchanged)

    STORE.save_settings(
        {
            "event": str(event_input or "").strip(),
            "ticket_id": ticket_id,
            "quantity": raw_count,
            "start_time": clean_start,
            "interval_ms": interval,
            "duration_minutes": duration,
            "warmup_seconds": warmup,
            "payment_channel": "alipay",
            "submit_at_start": bool(submit_at_start),
        }
    )
    target = f"；计划开售时间 {clean_start}" if clean_start else "；立即开始"
    return (
        f"✅ 已启动抢票{_e(target)}。请保持页面打开，成功后请立即在官方 App 付款。",
        _status_html("running", None),
        "",
        "",
        None,
    )


def _on_stop() -> str:
    if RUNNER.stop():
        return "⏹ 已发送停止请求。若下单请求已经发出，程序会等待该请求返回。"
    return "当前没有正在运行的抢票任务。"


def _status_html(state: str, result: RunResult | None) -> str:
    if state == "running":
        return (
            '<div class="cpp-run-status cpp-run-status--running">'
            '<span class="cpp-dot cpp-dot--run"></span>'
            "<span><strong>正在运行</strong>：请保持程序打开，不要关闭本页面。</span>"
            "</div>"
        )
    if state in {"success", "failed", "blocked", "uncertain", "stopped"}:
        meta = {
            "success": ("cpp-run-status--success", "cpp-dot--ok", "下单成功"),
            "failed": ("cpp-run-status--error", "cpp-dot--err", "未抢到 / 运行结束"),
            "blocked": ("cpp-run-status--error", "cpp-dot--err", "需要人工处理"),
            "uncertain": ("cpp-run-status--error", "cpp-dot--warn", "订单结果不确定"),
            "stopped": ("", "cpp-dot--off", "已停止"),
        }[state]
        cls, dot, label = meta
        detail = f"：{_e(result.message)}" if result and result.message else ""
        return (
            f'<div class="cpp-run-status {cls}">'
            f'<span class="cpp-dot {dot}"></span>'
            f"<span><strong>{label}</strong>{detail}</span>"
            "</div>"
        )
    return (
        '<div class="cpp-run-status">'
        '<span class="cpp-dot cpp-dot--off"></span>'
        "<span>尚未开始。选择场次、票档与实名购票人后点击「开始抢票」。</span>"
        "</div>"
    )


def _result_html(result: RunResult | None) -> str:
    if not result:
        return ""
    if not result.success:
        if result.state == "uncertain":
            return (
                '<div class="cpp-result cpp-result--failed">'
                "⚠️ <strong>下单结果不确定</strong>。请不要重复提交，立刻打开官方 CPP App「我的票单 → 待付款」"
                "核实是否已经生成订单；如已生成请立即支付。"
                "</div>"
            )
        if result.state == "blocked":
            return (
                '<div class="cpp-result cpp-result--failed">'
                "⛔ <strong>平台要求完成人机校验或答题</strong>。本工具不会自动破解验证码也不会代答，"
                "请到官方 CPP App / 官网手动完成后再试。"
                "</div>"
            )
        return ""

    order = result.order
    lines = [
        "<div class='cpp-result cpp-result--success'>",
        "<strong>🎉 原生 App 下单成功</strong>",
    ]
    if order and order.order_id:
        lines.append(f"<div>订单号：<code>{_e(order.order_id)}</code></div>")
    lines.append(
        "<div>请立刻打开手机官方 CPP App →「我的票单」→「待付款」核对场次并完成支付；本工具不会自动付款。</div>"
    )
    if order:
        lines.append(f"<div>支付方式：{_e(PAY_CHANNELS.get(order.channel, order.channel))}</div>")
    lines.append(
        f"<div>网页端核对：<a href='{_e(USER_TICKETS_URL)}' target='_blank'>打开 CPP 我的票单 ↗</a></div>"
    )
    lines.append("</div>")
    return "".join(lines)


def _poll_signature(snapshot: RunnerSnapshot) -> tuple[str, int, str]:
    result = snapshot.result
    result_sig = (
        f"{result.state}:{result.success}:{result.order_id}:{result.message}"
        if result is not None
        else ""
    )
    return (snapshot.state, len(snapshot.logs), result_sig)


def _poll_run(last_sig: tuple[str, int, str] | None) -> tuple[Any, Any, Any, tuple[str, int, str]]:
    snapshot = RUNNER.snapshot()
    sig = _poll_signature(snapshot)
    if sig == last_sig:
        return gr.update(), gr.update(), gr.update(), sig
    result = snapshot.result
    return (
        _status_html(snapshot.state, result),
        _result_html(result),
        snapshot.logs,
        sig,
    )


def _on_page_load() -> tuple[Any, ...]:
    creds = STORE.load()
    notify_cfg = STORE.load_notification_config()
    snapshot = RUNNER.snapshot()
    result = snapshot.result
    return (
        _header_html(creds),
        _account_html(creds),
        _status_html(snapshot.state, result),
        _result_html(result),
        snapshot.logs,
        _poll_signature(snapshot),
        _notify_summary_html(notify_cfg),
        notify_cfg.local_enabled,
        notify_cfg.sound,
        list(notify_cfg.events),
        notify_cfg.ntfy_url,
        notify_cfg.ntfy_username,
        notify_cfg.ntfy_password,
        notify_cfg.bark_token,
        notify_cfg.serverchan_key,
        notify_cfg.pushplus_token,
        notify_cfg.telegram_bot_token,
        notify_cfg.telegram_chat_id,
        notify_cfg.telegram_http_proxy,
    )


# ---------------------------------------------------------------------------
# guide
# ---------------------------------------------------------------------------
def _guide_markdown() -> str:
    data_path = _e(STORE.root)
    return f"""
## 快速使用

1. **登录账号**：进入「账号与通知」，输入大陆手机号 → 点击「发送验证码」→ 填入 6 位验证码 → 点击「原生 App 登录」。
   如果已有 iOS 抓包，可展开「备用导入」直接上传 `.har` 文件或粘贴浏览器 Cookie。
2. **选择场次与票档**：回到「抢票工作台」，粘贴活动 ID（如 `7454`）或活动链接并加载；选择票档、数量，刷新并勾选实名购票人（勾选顺序即提交顺序）。
3. **核对并启动**：确认右侧「待下单核对」卡片中的金额与实名人数无误，设置开售时间（北京时间 UTC+8）、重试间隔与开售前复检秒数，提前 5–10 分钟点击「开始抢票」。
4. **手动付款**：下单成功后本工具会自动停止并发送通知，**请立刻打开手机官方 CPP App →「我的票单」→「待付款」完成支付**。

## 运行模式与开售复检

- **开售瞬间直接提交（默认）**：到点直接按间隔提交订单，适合已知准确开售时间的预售。
- **取消勾选（回流/捡漏模式）**：持续轮询票档余票，接口确认已开售且余票足够时才提交订单。
- **开售前复检（默认提前 {DEFAULT_WARMUP_SECONDS} 秒）**：到点前自动复查官方票档与开售时间，若官方推迟则自动顺延；手动填写的二开时间不会被旧接口时间改回。设为 `0` 可关闭。

## 注意事项

- 本工具为非官方辅助工具，仅供个人学习与自用，请遵守 AllCPP 与主办方规则。
- **不绕过验证、不代付款**：遇到人机校验或答题会立即停止；遇到 5xx / 读超时 / 结果不确定时会立即停止以防重复下单，请先去官方 App「待付款」核实。
- 登录态与配置仅保存在本机：`{data_path}`（权限 `0600`），请勿分享给他人。
- 同一账号/票档不要在网页与命令行同时运行。
"""


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
def ui_cmd(
    *,
    server_name: str = "127.0.0.1",
    server_port: int = 17880,
    inbrowser: bool = True,
) -> None:
    """Build and launch the Gradio interface."""

    settings = STORE.load_settings()
    notify_cfg = STORE.load_notification_config()
    initial_event = str(settings.get("event") or "")
    initial_quantity = _safe_int(settings.get("quantity"), 1, minimum=1, maximum=4)
    initial_interval = _safe_int(
        settings.get("interval_ms"),
        DEFAULT_INTERVAL_MS,
        minimum=MIN_INTERVAL_MS,
        maximum=MAX_INTERVAL_MS,
    )
    initial_duration = _safe_int(
        settings.get("duration_minutes"),
        DEFAULT_DURATION_MINUTES,
        minimum=1,
        maximum=MAX_DURATION_MINUTES,
    )
    initial_warmup = _safe_int(
        settings.get("warmup_seconds"),
        DEFAULT_WARMUP_SECONDS,
        minimum=0,
        maximum=MAX_WARMUP_SECONDS,
    )
    initial_start_time = str(settings.get("start_time") or "")
    icon_path = resource_path("assets", "icon.png")
    favicon = str(icon_path) if icon_path.is_file() else None
    asset_styles = resource_path("assets", "style.css")

    with gr.Blocks(title=APP_NAME) as demo:
        header_html = gr.HTML(_header_html())

        with gr.Tabs(elem_id="cpp-main-tabs", elem_classes="cpp-top-tabs"):
            # ------------------------------------------------------------------
            with gr.Tab("抢票工作台", id="workbench"):
                tickets_state = gr.State({})
                poll_sig_state = gr.State(None)

                with gr.Row(elem_classes="cpp-workbench"):
                    # Left column: event, ticket & purchasers
                    with gr.Column(scale=5, elem_classes=["cpp-panel"]):
                        gr.Markdown("### 1. 场次与票档", elem_classes="cpp-section-title")
                        with gr.Row():
                            event_input = gr.Textbox(
                                label="活动链接或 ID",
                                value=initial_event,
                                placeholder="7454 或 https://cp.allcpp.cn/#/ticket/detail?event=7454",
                                scale=4,
                            )
                            load_button = gr.Button(
                                "加载活动",
                                variant="primary",
                                elem_classes="cpp-primary-btn",
                                scale=1,
                            )
                        event_feedback = gr.Markdown("")
                        event_info = gr.HTML(
                            "<div class='cpp-event-card cpp-event-card--empty'>"
                            "粘贴活动链接或 ID 后点击「加载活动」。"
                            "</div>"
                        )
                        with gr.Row():
                            ticket_dropdown = gr.Dropdown(
                                label="票档",
                                choices=[],
                                value=None,
                                interactive=True,
                                scale=3,
                            )
                            quantity = gr.Number(
                                label="数量",
                                value=initial_quantity,
                                minimum=1,
                                maximum=4,
                                precision=0,
                                scale=1,
                            )
                        ticket_note = gr.HTML("")
                        with gr.Row():
                            purchaser_dropdown = gr.CheckboxGroup(
                                label="实名购票人（按勾选顺序提交）",
                                choices=[],
                                value=[],
                                scale=4,
                            )
                            refresh_purchasers_button = gr.Button(
                                "刷新购票人",
                                variant="secondary",
                                scale=1,
                            )
                        purchaser_info = gr.Markdown("登录后可读取常用购票人。")

                    # Right column: run settings, controls & live logs
                    with gr.Column(scale=6, elem_classes=["cpp-panel"]):
                        gr.Markdown("### 2. 开售策略与执行", elem_classes="cpp-section-title")
                        order_summary = gr.HTML(_order_summary_html({}, None, initial_quantity, []))
                        with gr.Row():
                            start_time_input = gr.Textbox(
                                label="开售时间（北京时间 UTC+8）",
                                value=initial_start_time,
                                placeholder="2026-12-24 20:00:00；留空按票档时间或立即运行",
                                scale=3,
                            )
                            submit_at_start_input = gr.Checkbox(
                                label="开售瞬间直接提交",
                                value=bool(settings.get("submit_at_start", True)),
                                info="取消勾选则先轮询余票（回流模式）",
                                scale=2,
                            )
                        with gr.Row():
                            interval_input = gr.Number(
                                label="重试间隔 (ms)",
                                value=initial_interval,
                                minimum=MIN_INTERVAL_MS,
                                maximum=MAX_INTERVAL_MS,
                                precision=0,
                            )
                            duration_input = gr.Number(
                                label="最长运行 (分钟)",
                                value=initial_duration,
                                minimum=1,
                                maximum=MAX_DURATION_MINUTES,
                                precision=0,
                            )
                            warmup_input = gr.Number(
                                label="开售前复检 (秒)",
                                value=initial_warmup,
                                minimum=0,
                                maximum=MAX_WARMUP_SECONDS,
                                precision=0,
                            )
                        with gr.Row():
                            start_button = gr.Button(
                                "开始抢票",
                                variant="primary",
                                size="lg",
                                elem_classes="cpp-primary-btn",
                            )
                            stop_button = gr.Button(
                                "停止",
                                variant="stop",
                                size="lg",
                                elem_classes="cpp-stop-btn",
                            )
                        run_feedback = gr.Markdown("")
                        run_status = gr.HTML(_status_html("idle", None))
                        result_html = gr.HTML("")
                        log_box = gr.Textbox(
                            label="运行日志",
                            value="",
                            lines=13,
                            max_lines=22,
                            interactive=False,
                            autoscroll=True,
                            elem_classes="cpp-log",
                            placeholder="启动抢票后，实时日志会显示在这里…",
                        )

            # ------------------------------------------------------------------
            with gr.Tab("账号与通知", id="account"):
                with gr.Row(elem_classes="cpp-workbench"):
                    with gr.Column(scale=6, elem_classes=["cpp-panel"]):
                        gr.Markdown("### 账号会话", elem_classes="cpp-section-title")
                        account_html = gr.HTML(_account_html())
                        with gr.Row():
                            verify_account_button = gr.Button("刷新校验登录态", variant="secondary")
                            logout_button = gr.Button("退出登录", variant="secondary")

                        gr.Markdown("#### 原生 App 短信登录（推荐）")
                        with gr.Row():
                            sms_phone = gr.Textbox(
                                label="中国大陆手机号",
                                placeholder="11 位手机号",
                                scale=3,
                            )
                            send_sms_button = gr.Button(
                                "发送验证码",
                                variant="secondary",
                                scale=1,
                            )
                        with gr.Row():
                            sms_code = gr.Textbox(
                                label="短信验证码",
                                placeholder="6 位验证码",
                                scale=3,
                            )
                            sms_login_button = gr.Button(
                                "原生 App 登录",
                                variant="primary",
                                elem_classes="cpp-primary-btn",
                                scale=1,
                            )
                        auth_feedback = gr.Markdown("")

                        with gr.Accordion("备用方式：导入 HAR 抓包 / 浏览器 Cookie", open=False):
                            gr.Markdown("**方式 A：导入 Stream HAR 抓包（推荐备用）**")
                            har_file_input = gr.File(
                                label="选择或拖入 .har 抓包文件",
                                file_types=[".har"],
                                type="filepath",
                            )
                            gr.Markdown(
                                f"**方式 B：粘贴浏览器 Cookie**（先在 [{LOGIN_URL}]({LOGIN_URL}) 登录，"
                                "复制 `token` 与 `JSESSIONID`）"
                            )
                            cookie_input = gr.Textbox(
                                label="Cookie 字符串或 JSON",
                                placeholder="token=...; JSESSIONID=...",
                                lines=2,
                            )
                            import_cookie_button = gr.Button(
                                "导入并校验 Cookie",
                                variant="secondary",
                            )

                    with gr.Column(scale=5, elem_classes=["cpp-panel"]):
                        gr.Markdown("### 结果通知设置", elem_classes="cpp-section-title")
                        notify_summary = gr.HTML(_notify_summary_html(notify_cfg))
                        with gr.Row():
                            notify_local_input = gr.Checkbox(
                                label="开启本机通知",
                                value=notify_cfg.local_enabled,
                            )
                            notify_sound_input = gr.Checkbox(
                                label="播放提示音（macOS Glass）",
                                value=notify_cfg.sound,
                            )
                        notify_events_input = gr.CheckboxGroup(
                            label="触发通知的事件",
                            choices=_NOTIFY_EVENT_CHOICES,
                            value=list(notify_cfg.events),
                        )
                        gr.Markdown("#### ntfy 远程推送")
                        ntfy_url_input = gr.Textbox(
                            label="ntfy Topic URL",
                            value=notify_cfg.ntfy_url,
                            placeholder="https://ntfy.sh/你的私有topic（留空则不启用）",
                        )
                        with gr.Row():
                            ntfy_user_input = gr.Textbox(
                                label="ntfy 用户名（可选）",
                                value=notify_cfg.ntfy_username,
                                placeholder="公开 topic 可留空",
                            )
                            ntfy_pass_input = gr.Textbox(
                                label="ntfy 密码（可选）",
                                value=notify_cfg.ntfy_password,
                                type="password",
                                placeholder="公开 topic 可留空",
                            )
                        with gr.Accordion(
                            "其他远程推送（Bark / Server酱 / PushPlus / Telegram）",
                            open=False,
                        ):
                            bark_token_input = gr.Textbox(
                                label="Bark Key 或自建地址",
                                value=notify_cfg.bark_token,
                                type="password",
                                placeholder="留空不启用",
                            )
                            serverchan_key_input = gr.Textbox(
                                label="Server酱 Turbo SendKey",
                                value=notify_cfg.serverchan_key,
                                type="password",
                                placeholder="留空不启用",
                            )
                            pushplus_token_input = gr.Textbox(
                                label="PushPlus Token",
                                value=notify_cfg.pushplus_token,
                                type="password",
                                placeholder="留空不启用",
                            )
                            with gr.Row():
                                tg_token_input = gr.Textbox(
                                    label="Telegram Bot Token",
                                    value=notify_cfg.telegram_bot_token,
                                    type="password",
                                    placeholder="留空不启用",
                                )
                                tg_chat_input = gr.Textbox(
                                    label="Telegram Chat ID",
                                    value=notify_cfg.telegram_chat_id,
                                    placeholder="需与 Bot Token 同时填写",
                                )
                            tg_proxy_input = gr.Textbox(
                                label="Telegram 代理（可选）",
                                value=notify_cfg.telegram_http_proxy,
                                placeholder="例如 http://127.0.0.1:7890",
                            )
                        with gr.Row():
                            notify_save_button = gr.Button(
                                "保存通知设置",
                                variant="primary",
                                elem_classes="cpp-primary-btn",
                            )
                            notify_test_button = gr.Button(
                                "保存并发送测试通知",
                                variant="secondary",
                            )
                        notify_feedback = gr.Markdown("")

            # ------------------------------------------------------------------
            with gr.Tab("使用说明", id="guide"):
                with gr.Column(elem_classes=["cpp-panel"]):
                    gr.Markdown(_guide_markdown(), elem_classes="cpp-tips")

        gr.HTML(
            "<div class='cpp-footer'>"
            "CPP抢票助手 · 原生 App 协议 · 非官方工具，仅供个人学习与自用"
            "</div>"
        )

        # ------------------------------------------------------------------
        # event wiring: account & notifications
        # ------------------------------------------------------------------
        send_sms_button.click(
            fn=_send_sms,
            inputs=[sms_phone],
            outputs=[auth_feedback],
        )
        sms_login_button.click(
            fn=_login_sms,
            inputs=[sms_phone, sms_code],
            outputs=[header_html, account_html, auth_feedback, sms_code],
        )
        sms_code.submit(
            fn=_login_sms,
            inputs=[sms_phone, sms_code],
            outputs=[header_html, account_html, auth_feedback, sms_code],
        )
        har_file_input.change(
            fn=_import_har_file,
            inputs=[har_file_input],
            outputs=[header_html, account_html, auth_feedback],
        )
        import_cookie_button.click(
            fn=_import_cookie,
            inputs=[cookie_input],
            outputs=[header_html, account_html, auth_feedback, cookie_input],
        )
        verify_account_button.click(
            fn=_verify_account,
            inputs=None,
            outputs=[header_html, account_html, auth_feedback],
        )
        logout_button.click(
            fn=_logout,
            inputs=None,
            outputs=[
                header_html,
                account_html,
                auth_feedback,
                purchaser_dropdown,
                purchaser_info,
            ],
        )
        notify_inputs = [
            notify_local_input,
            notify_sound_input,
            notify_events_input,
            ntfy_url_input,
            ntfy_user_input,
            ntfy_pass_input,
            bark_token_input,
            serverchan_key_input,
            pushplus_token_input,
            tg_token_input,
            tg_chat_input,
            tg_proxy_input,
        ]
        notify_save_button.click(
            fn=_save_notification_settings,
            inputs=notify_inputs,
            outputs=[notify_summary, notify_feedback],
        )
        notify_test_button.click(
            fn=_test_notification,
            inputs=notify_inputs,
            outputs=[notify_summary, notify_feedback],
        )

        # ------------------------------------------------------------------
        # event wiring: workbench
        # ------------------------------------------------------------------
        load_outputs = [
            event_info,
            ticket_dropdown,
            quantity,
            start_time_input,
            purchaser_dropdown,
            ticket_note,
            tickets_state,
            order_summary,
            purchaser_info,
            event_feedback,
        ]
        load_inputs = [
            event_input,
            ticket_dropdown,
            quantity,
            purchaser_dropdown,
        ]
        load_button.click(fn=_load_event, inputs=load_inputs, outputs=load_outputs)
        event_input.submit(fn=_load_event, inputs=load_inputs, outputs=load_outputs)

        ticket_dropdown.change(
            fn=_on_ticket_change,
            inputs=[ticket_dropdown, quantity, purchaser_dropdown, tickets_state],
            outputs=[ticket_note, quantity, start_time_input, order_summary],
        )
        quantity.change(
            fn=_refresh_summary,
            inputs=[ticket_dropdown, quantity, purchaser_dropdown, tickets_state],
            outputs=[order_summary],
            show_progress="hidden",
        )
        purchaser_dropdown.change(
            fn=_refresh_summary,
            inputs=[ticket_dropdown, quantity, purchaser_dropdown, tickets_state],
            outputs=[order_summary],
            show_progress="hidden",
        )
        refresh_purchasers_button.click(
            fn=_refresh_purchasers,
            inputs=[purchaser_dropdown],
            outputs=[purchaser_dropdown, purchaser_info],
        )

        start_button.click(
            fn=_on_start,
            inputs=[
                event_input,
                ticket_dropdown,
                quantity,
                purchaser_dropdown,
                start_time_input,
                interval_input,
                duration_input,
                warmup_input,
                submit_at_start_input,
                tickets_state,
            ],
            outputs=[run_feedback, run_status, result_html, log_box, poll_sig_state],
        )
        stop_button.click(
            fn=_on_stop,
            inputs=None,
            outputs=[run_feedback],
        )

        timer = gr.Timer(0.7, active=True)
        timer.tick(
            fn=_poll_run,
            inputs=[poll_sig_state],
            outputs=[run_status, result_html, log_box, poll_sig_state],
            show_progress="hidden",
        )
        demo.load(
            fn=_on_page_load,
            inputs=None,
            outputs=[
                header_html,
                account_html,
                run_status,
                result_html,
                log_box,
                poll_sig_state,
                notify_summary,
                *notify_inputs,
            ],
            show_progress="hidden",
        )

    demo.queue(default_concurrency_limit=8)
    if hasattr(demo, "_queue") and demo._queue is not None:
        demo._queue.sleep_when_free = 0.05
        demo._queue.progress_update_sleep_when_free = 0.1

    allowed_paths = [str(STORE.root)]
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
