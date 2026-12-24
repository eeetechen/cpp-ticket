"""Optional success notifications for common push channels.

All network errors are contained per channel and retried a couple of times.
A broken notification channel must never affect the ticket order itself.
"""

from __future__ import annotations

import html
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import requests


@dataclass(frozen=True, slots=True)
class NotifyResult:
    channel: str
    ok: bool
    error: str = ""


@dataclass(slots=True)
class NotifierConfig:
    serverchan_key: str = ""
    bark_url: str = ""
    pushplus_token: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    webhook_url: str = ""
    timeout: float = 8.0
    retries: int = 2
    backoff_seconds: float = 0.5

    @property
    def enabled(self) -> bool:
        return bool(
            self.serverchan_key
            or self.bark_url
            or self.pushplus_token
            or (self.telegram_bot_token and self.telegram_chat_id)
            or self.webhook_url
        )

    def _send(self, channel: str, action: Any) -> NotifyResult:
        error = ""
        for attempt in range(max(0, int(self.retries)) + 1):
            try:
                action()
                return NotifyResult(channel=channel, ok=True)
            except Exception as exc:  # noqa: BLE001 - notifications are best effort
                error = f"{type(exc).__name__}: {exc}"
                if attempt < self.retries:
                    time.sleep(self.backoff_seconds * (2**attempt))
        return NotifyResult(channel=channel, ok=False, error=error)

    def notify(
        self,
        title: str,
        content: str,
        *,
        url: str = "",
        extra: dict[str, Any] | None = None,
    ) -> list[NotifyResult]:
        if not self.enabled:
            return []
        results: list[NotifyResult] = []
        timeout = float(self.timeout)
        extra = dict(extra or {})

        if self.serverchan_key:

            def send_serverchan() -> None:
                response = requests.post(
                    f"https://sctapi.ftqq.com/{self.serverchan_key}.send",
                    json={"title": title, "desp": content},
                    timeout=timeout,
                )
                response.raise_for_status()

            results.append(self._send("serverchan", send_serverchan))

        if self.bark_url:

            def send_bark() -> None:
                base = self.bark_url.rstrip("/")
                if not base.startswith(("http://", "https://")):
                    base = f"https://api.day.app/{base}"
                target = f"{base}/{quote(title, safe='')}/{quote(content, safe='')}"
                payload = {
                    "group": "cpp-ticket",
                    "sound": "telegraph",
                    "level": "critical",
                    "url": url,
                }
                response = requests.post(target, json=payload, timeout=timeout)
                response.raise_for_status()

            results.append(self._send("bark", send_bark))

        if self.pushplus_token:

            def send_pushplus() -> None:
                response = requests.post(
                    "https://www.pushplus.plus/send",
                    json={
                        "token": self.pushplus_token,
                        "title": title,
                        "content": content,
                        "template": "markdown",
                    },
                    timeout=timeout,
                )
                response.raise_for_status()

            results.append(self._send("pushplus", send_pushplus))

        if self.telegram_bot_token and self.telegram_chat_id:

            def send_telegram() -> None:
                text = f"<b>{html.escape(title)}</b>\n\n{html.escape(content)}"
                if url:
                    text += f'\n\n<a href="{html.escape(url, quote=True)}">打开订单</a>'
                response = requests.post(
                    f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage",
                    json={
                        "chat_id": self.telegram_chat_id,
                        "text": text,
                        "parse_mode": "HTML",
                    },
                    timeout=timeout,
                )
                response.raise_for_status()

            results.append(self._send("telegram", send_telegram))

        if self.webhook_url:

            def send_webhook() -> None:
                response = requests.post(
                    self.webhook_url,
                    json={
                        "title": title,
                        "content": content,
                        "url": url,
                        "event": "cpp_ticket_success",
                        **extra,
                    },
                    timeout=timeout,
                )
                response.raise_for_status()

            results.append(self._send("webhook", send_webhook))

        return results


__all__ = ["NotifierConfig", "NotifyResult"]
