"""Local and remote notifications for ticket results.

The delivery behaviour (bounded retries with exponential backoff, generic
messages, no payment/credential leakage) is inspired by biliTickerBuy's
notifier stack, adapted for cpp-ticket and its native AllCPP App flow.
"""

from __future__ import annotations

import base64
import html
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Protocol
from urllib.parse import quote, urlsplit

import requests

NOTIFY_EVENTS = ("success", "uncertain", "blocked", "failed", "stopped")
DEFAULT_NOTIFY_EVENTS = ("success", "uncertain", "blocked")
CHANNEL_LABELS = {
    "local": "本机通知",
    "Bark": "Bark",
    "ServerChanTurbo": "Server酱 Turbo",
    "PushPlus": "PushPlus",
    "Ntfy": "ntfy",
    "Telegram": "Telegram",
}


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or "").strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    return default


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clean_secret(value: Any) -> str:
    return str(value or "").strip()


def _parse_events(value: Any) -> tuple[str, ...]:
    if value is None:
        return DEFAULT_NOTIFY_EVENTS
    if isinstance(value, str):
        raw = value.replace("，", ",").split(",")
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        return DEFAULT_NOTIFY_EVENTS
    events: list[str] = []
    for item in raw:
        name = str(item or "").strip().lower()
        if name in NOTIFY_EVENTS and name not in events:
            events.append(name)
    return tuple(events)


@dataclass(slots=True)
class NotificationConfig:
    """User notification preferences; remote tokens live only in local data."""

    local_enabled: bool = True
    sound: bool = True
    events: tuple[str, ...] = DEFAULT_NOTIFY_EVENTS
    bark_token: str = field(default="", repr=False)
    serverchan_key: str = field(default="", repr=False)
    pushplus_token: str = field(default="", repr=False)
    ntfy_url: str = field(default="", repr=False)
    ntfy_username: str = field(default="", repr=False)
    ntfy_password: str = field(default="", repr=False)
    telegram_bot_token: str = field(default="", repr=False)
    telegram_chat_id: str = field(default="", repr=False)
    telegram_http_proxy: str = field(default="", repr=False)
    retries: int = 3
    backoff_seconds: float = 0.5
    connect_timeout: float = 3.0
    read_timeout: float = 5.0

    def normalized(self) -> NotificationConfig:
        retries = max(1, min(10, _as_int(self.retries, 3)))
        backoff = max(0.0, min(10.0, _as_float(self.backoff_seconds, 0.5)))
        connect = max(0.5, min(30.0, _as_float(self.connect_timeout, 3.0)))
        read = max(0.5, min(60.0, _as_float(self.read_timeout, 5.0)))
        return replace(
            self,
            local_enabled=_as_bool(self.local_enabled, True),
            sound=_as_bool(self.sound, True),
            events=_parse_events(self.events),
            bark_token=_clean_secret(self.bark_token),
            serverchan_key=_clean_secret(self.serverchan_key),
            pushplus_token=_clean_secret(self.pushplus_token),
            ntfy_url=_clean_secret(self.ntfy_url),
            ntfy_username=_clean_secret(self.ntfy_username),
            ntfy_password=_clean_secret(self.ntfy_password),
            telegram_bot_token=_clean_secret(self.telegram_bot_token),
            telegram_chat_id=_clean_secret(self.telegram_chat_id),
            telegram_http_proxy=_clean_secret(self.telegram_http_proxy),
            retries=retries,
            backoff_seconds=backoff,
            connect_timeout=connect,
            read_timeout=read,
        )

    @classmethod
    def from_mapping(cls, data: Any) -> NotificationConfig:
        if not isinstance(data, dict):
            return cls().normalized()
        return cls(
            local_enabled=_as_bool(data.get("local_enabled"), True),
            sound=_as_bool(data.get("sound"), True),
            events=_parse_events(data.get("events")),
            bark_token=_clean_secret(data.get("bark_token")),
            serverchan_key=_clean_secret(data.get("serverchan_key")),
            pushplus_token=_clean_secret(data.get("pushplus_token")),
            ntfy_url=_clean_secret(data.get("ntfy_url")),
            ntfy_username=_clean_secret(data.get("ntfy_username")),
            ntfy_password=_clean_secret(data.get("ntfy_password")),
            telegram_bot_token=_clean_secret(data.get("telegram_bot_token")),
            telegram_chat_id=_clean_secret(data.get("telegram_chat_id")),
            telegram_http_proxy=_clean_secret(data.get("telegram_http_proxy")),
            retries=_as_int(data.get("retries"), 3),
            backoff_seconds=_as_float(data.get("backoff_seconds"), 0.5),
            connect_timeout=_as_float(data.get("connect_timeout"), 3.0),
            read_timeout=_as_float(data.get("read_timeout"), 5.0),
        ).normalized()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "cpp-ticket/notifications",
            "version": 1,
            "local_enabled": self.local_enabled,
            "sound": self.sound,
            "events": list(self.events),
            "bark_token": self.bark_token,
            "serverchan_key": self.serverchan_key,
            "pushplus_token": self.pushplus_token,
            "ntfy_url": self.ntfy_url,
            "ntfy_username": self.ntfy_username,
            "ntfy_password": self.ntfy_password,
            "telegram_bot_token": self.telegram_bot_token,
            "telegram_chat_id": self.telegram_chat_id,
            "telegram_http_proxy": self.telegram_http_proxy,
            "retries": self.retries,
            "backoff_seconds": self.backoff_seconds,
            "connect_timeout": self.connect_timeout,
            "read_timeout": self.read_timeout,
        }

    @property
    def channel_names(self) -> list[str]:
        names: list[str] = []
        if self.local_enabled:
            names.append("local")
        if self.bark_token:
            names.append("Bark")
        if self.serverchan_key:
            names.append("ServerChanTurbo")
        if self.pushplus_token:
            names.append("PushPlus")
        if self.ntfy_url:
            names.append("Ntfy")
        if self.telegram_bot_token and self.telegram_chat_id:
            names.append("Telegram")
        return names

    @property
    def channel_summary(self) -> str:
        names = [CHANNEL_LABELS.get(name, name) for name in self.channel_names]
        if self.local_enabled:
            names[0] = "本机通知（声音开）" if self.sound else "本机通知（静音）"
        return "、".join(names) if names else "未配置"

    def validation_issues(self) -> list[str]:
        issues: list[str] = []
        if bool(self.telegram_bot_token) != bool(self.telegram_chat_id):
            issues.append("Telegram 需要同时配置 bot token 与 chat_id")
        if self.ntfy_url:
            parsed = urlsplit(self.ntfy_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                issues.append("ntfy URL 必须是完整的 http(s) 地址")
        if self.bark_token.lower().startswith(("http://", "https://")):
            parsed = urlsplit(self.bark_token)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                issues.append("Bark 自建地址无效")
        elif self.bark_token and any(ch in self.bark_token for ch in "/?#\r\n "):
            issues.append("Bark key 格式无效（如需自建服务器请填完整 http(s) 地址）")
        if self.telegram_http_proxy and urlsplit(self.telegram_http_proxy).scheme not in {
            "http",
            "https",
            "socks5",
            "socks5h",
        }:
            issues.append("Telegram 代理 URL 格式无效")
        return issues


class NotificationError(Exception):
    """A provider rejected the notification or returned an error code."""


class Channel(Protocol):
    channel_id: str
    display_name: str

    def send(self, title: str, body: str) -> None: ...


def _safe_error(exc: BaseException) -> str:
    """Describe an error without echoing URLs/tokens or request bodies."""

    if isinstance(exc, NotificationError):
        return str(exc)
    if isinstance(exc, subprocess.TimeoutExpired):
        return "Timeout"
    if isinstance(exc, subprocess.CalledProcessError):
        return "osascript failed"
    if isinstance(exc, requests.exceptions.Timeout):
        return "Timeout"
    if isinstance(exc, requests.exceptions.SSLError):
        return "SSL error"
    if isinstance(exc, requests.exceptions.ProxyError):
        return "Proxy error"
    if isinstance(exc, requests.exceptions.HTTPError):
        response = getattr(exc, "response", None)
        code = getattr(response, "status_code", None)
        return f"HTTP {code}" if code else "HTTP error"
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "Connection error"
    if isinstance(exc, requests.exceptions.RequestException):
        return "Network error"
    return type(exc).__name__


def _apple_script_quote(text: str) -> str:
    cleaned = "".join(ch for ch in str(text) if ch not in "\r\n\x00")
    return '"' + cleaned.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _terminal_bell() -> None:
    try:
        stream = sys.stderr
        if getattr(stream, "isatty", lambda: False)():
            stream.write("\a")
            stream.flush()
    except (OSError, ValueError):
        pass


class LocalChannel:
    channel_id = "local"
    display_name = "本机通知"

    def __init__(self, *, sound: bool = True) -> None:
        self.sound = bool(sound)

    def send(self, title: str, body: str) -> None:
        if sys.platform != "darwin" or not shutil.which("osascript"):
            _terminal_bell()
            return
        script = (
            f"display notification {_apple_script_quote(body)} "
            f"with title {_apple_script_quote(title)}"
        )
        if self.sound:
            script += ' sound name "Glass"'
        subprocess.run(
            ["osascript", "-e", script],
            check=True,
            timeout=3.0,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


class BarkChannel:
    channel_id = "Bark"
    display_name = "Bark"

    def __init__(self, token: str, *, timeout: tuple[float, float]) -> None:
        self._token = token.strip()
        self.timeout = timeout

    def send(self, title: str, body: str) -> None:
        base = (
            self._token.rstrip("/")
            if self._token.lower().startswith(("http://", "https://"))
            else f"https://api.day.app/{quote(self._token, safe='')}"
        )
        url = f"{base}/{quote(title, safe='')}/{quote(body, safe='')}"
        payload = {
            "group": "cpp-ticket",
            "sound": "telegraph",
            "level": "critical",
            "volume": 10,
        }
        response = requests.post(url, json=payload, timeout=self.timeout)
        response.raise_for_status()
        try:
            data = response.json()
        except Exception:
            return
        if isinstance(data, dict) and data.get("code") not in (None, 200):
            raise NotificationError(f"Bark 返回错误码 {data.get('code')}")


class ServerChanTurboChannel:
    channel_id = "ServerChanTurbo"
    display_name = "Server酱 Turbo"

    def __init__(self, key: str, *, timeout: tuple[float, float]) -> None:
        self._key = key.strip()
        self.timeout = timeout

    def send(self, title: str, body: str) -> None:
        url = f"https://sctapi.ftqq.com/{quote(self._key, safe='')}.send"
        response = requests.post(
            url,
            json={"title": title, "desp": body},
            timeout=self.timeout,
        )
        response.raise_for_status()
        try:
            data = response.json()
        except Exception:
            return
        if isinstance(data, dict) and data.get("code") not in (None, 0):
            raise NotificationError(f"Server酱返回错误码 {data.get('code')}")


class PushPlusChannel:
    channel_id = "PushPlus"
    display_name = "PushPlus"

    def __init__(self, token: str, *, timeout: tuple[float, float]) -> None:
        self._token = token.strip()
        self.timeout = timeout

    def send(self, title: str, body: str) -> None:
        response = requests.post(
            "https://www.pushplus.plus/send",
            json={"token": self._token, "title": title, "content": body, "template": "txt"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        try:
            data = response.json()
        except Exception:
            return
        if isinstance(data, dict) and data.get("code") not in (None, 200):
            raise NotificationError(f"PushPlus 返回错误码 {data.get('code')}")


class NtfyChannel:
    channel_id = "Ntfy"
    display_name = "ntfy"

    def __init__(
        self,
        url: str,
        *,
        username: str = "",
        password: str = "",
        timeout: tuple[float, float],
    ) -> None:
        self._url = url.strip()
        self._username = username
        self._password = password
        self.timeout = timeout

    def send(self, title: str, body: str) -> None:
        encoded_title = base64.b64encode(title.encode("utf-8")).decode("ascii")
        headers = {
            "Title": f"=?UTF-8?B?{encoded_title}?=",
            "Priority": "5",
            "Tags": "rotating_light",
        }
        if self._username or self._password:
            raw = f"{self._username}:{self._password}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
        response = requests.post(
            self._url,
            data=body.encode("utf-8"),
            headers=headers,
            timeout=self.timeout,
        )
        response.raise_for_status()


class TelegramChannel:
    channel_id = "Telegram"
    display_name = "Telegram"

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        *,
        http_proxy: str = "",
        timeout: tuple[float, float],
    ) -> None:
        self._token = bot_token.strip()
        self._chat_id = chat_id.strip()
        self._proxy = http_proxy.strip()
        self.timeout = timeout

    def send(self, title: str, body: str) -> None:
        url = f"https://api.telegram.org/bot{self._token}/sendMessage"
        text = f"<b>{html.escape(title)}</b>\n\n{html.escape(body)}"
        proxies = {"http": self._proxy, "https": self._proxy} if self._proxy else None
        response = requests.post(
            url,
            json={"chat_id": self._chat_id, "text": text, "parse_mode": "HTML"},
            proxies=proxies,
            timeout=self.timeout,
        )
        response.raise_for_status()
        try:
            data = response.json()
        except Exception:
            return
        if isinstance(data, dict) and data.get("ok") is False:
            raise NotificationError("Telegram 返回 ok=false")


def build_channels(config: NotificationConfig) -> list[Channel]:
    cfg = config.normalized()
    timeout = (cfg.connect_timeout, cfg.read_timeout)
    channels: list[Channel] = []
    if cfg.local_enabled:
        channels.append(LocalChannel(sound=cfg.sound))
    if cfg.bark_token:
        channels.append(BarkChannel(cfg.bark_token, timeout=timeout))
    if cfg.serverchan_key:
        channels.append(ServerChanTurboChannel(cfg.serverchan_key, timeout=timeout))
    if cfg.pushplus_token:
        channels.append(PushPlusChannel(cfg.pushplus_token, timeout=timeout))
    if cfg.ntfy_url and not any(issue.startswith("ntfy URL") for issue in cfg.validation_issues()):
        channels.append(
            NtfyChannel(
                cfg.ntfy_url,
                username=cfg.ntfy_username,
                password=cfg.ntfy_password,
                timeout=timeout,
            )
        )
    if cfg.telegram_bot_token and cfg.telegram_chat_id:
        channels.append(
            TelegramChannel(
                cfg.telegram_bot_token,
                cfg.telegram_chat_id,
                http_proxy=cfg.telegram_http_proxy,
                timeout=timeout,
            )
        )
    return channels


@dataclass(frozen=True, slots=True)
class NotificationResult:
    channel: str
    ok: bool
    attempts: int
    error: str = ""


def notification_message(state: str) -> tuple[str, str]:
    """Return a generic message that never includes order/payment/PII data."""

    if state == "success":
        return (
            "AllCPP 抢票成功",
            "原生 App 已返回下单成功。请立即打开官方 CPP App → 我的票单 → 待付款 完成支付。",
        )
    if state == "uncertain":
        return (
            "AllCPP 订单结果不确定",
            "下单请求结果无法确认。请立即打开官方 CPP App → 我的票单 → 待付款 核实；不要重复下单。",
        )
    if state == "blocked":
        return (
            "AllCPP 需要人工处理",
            "平台要求答题或人机校验。请打开官方 CPP App 手动处理，本工具不会绕过验证。",
        )
    if state == "stopped":
        return (
            "AllCPP 已停止",
            "本次运行已停止。若最后阶段已提交过订单，请到官方 CPP App 待付款核实。",
        )
    return (
        "AllCPP 本次运行未成功",
        "程序已结束。请查看电脑上的本机日志，并到官方 CPP App 待付款核对；不要盲目重复提交订单。",
    )


class TicketNotifier:
    """Send generic, bounded-retry notifications for selected run states."""

    def __init__(
        self,
        config: NotificationConfig | None = None,
        *,
        channels: list[Channel] | None = None,
        log: Callable[[str], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = (config or NotificationConfig()).normalized()
        self._channels = list(channels) if channels is not None else build_channels(self.config)
        self._log = log or (lambda _message: None)
        self._sleep = sleep

    @property
    def channel_ids(self) -> list[str]:
        return [channel.channel_id for channel in self._channels]

    def notify_state(self, state: str) -> list[NotificationResult]:
        if state not in self.config.events:
            return []
        title, body = notification_message(state)
        return self.send(title, body)

    def send(self, title: str, body: str, *, event: str | None = None) -> list[NotificationResult]:
        if event is not None and event not in self.config.events:
            return []
        if not self._channels:
            self._log(
                "[通知] 未配置可用通知渠道；本机通知已关闭且没有远程渠道，"
                "可运行 ./cpp-app notify status 查看"
            )
            return []
        attempts_limit = self.config.retries
        results: list[NotificationResult] = []
        for channel in self._channels:
            last_error = ""
            delivered = False
            attempt = 0
            for attempt in range(1, attempts_limit + 1):
                try:
                    channel.send(title, body)
                    delivered = True
                    break
                except Exception as exc:  # delivery failures must not affect orders
                    last_error = _safe_error(exc)
                    if attempt < attempts_limit:
                        wait = self.config.backoff_seconds * (2 ** (attempt - 1))
                        self._log(
                            f"[通知] {channel.display_name} 第 {attempt}/{attempts_limit} 次发送失败"
                            f"（{last_error}），{wait:g} 秒后重试"
                        )
                        if wait > 0:
                            self._sleep(wait)
            if delivered:
                self._log(
                    f"[通知] {channel.display_name} 发送成功（第 {attempt}/{attempts_limit} 次）"
                )
            else:
                self._log(
                    f"[通知] {channel.display_name} 发送失败（{last_error or '未知错误'}），"
                    "不影响下单结果"
                )
            results.append(
                NotificationResult(
                    channel=channel.channel_id,
                    ok=delivered,
                    attempts=attempt,
                    error="" if delivered else last_error,
                )
            )
        return results


__all__ = [
    "CHANNEL_LABELS",
    "DEFAULT_NOTIFY_EVENTS",
    "NOTIFY_EVENTS",
    "NotificationConfig",
    "NotificationResult",
    "TicketNotifier",
    "build_channels",
    "notification_message",
]
