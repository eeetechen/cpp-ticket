"""Message classification for AllCPP ticket order responses."""

from __future__ import annotations

from .constants import (
    AUTH_MESSAGE_HINTS,
    BLOCKED_MESSAGE_HINTS,
    EXISTING_ORDER_HINTS,
    LIMIT_HINTS,
    NOT_STARTED_HINTS,
    RATE_LIMIT_HINTS,
    SOLD_OUT_HINTS,
    TERMINAL_MESSAGE_HINTS,
)

# Returned by classify_message().
RETRY = "retry"
RATE_LIMIT = "rate_limit"
SOLD_OUT = "sold_out"
NOT_STARTED = "not_started"
LIMIT = "limit"
EXISTING_ORDER = "existing_order"
CHALLENGE = "challenge"
AUTH = "auth"
TERMINAL = "terminal"


def _contains(text: str, hints: tuple[str, ...]) -> bool:
    return any(hint in text for hint in hints)


def classify_message(message: str) -> str:
    """Map an AllCPP message to a retry/terminal policy.

    Order matters: specific cases first, the broad "无法购买" style buckets
    later.  Unknown server errors stay retryable so a sale-time transient
    does not kill the task.
    """

    text = str(message or "").strip()
    if not text:
        return RETRY
    if "答题" in text or _contains(text, BLOCKED_MESSAGE_HINTS):
        return CHALLENGE
    if _contains(text, AUTH_MESSAGE_HINTS) or "用户未登录" in text:
        return AUTH
    if _contains(text, EXISTING_ORDER_HINTS):
        return EXISTING_ORDER
    if _contains(text, LIMIT_HINTS):
        return LIMIT
    if _contains(text, SOLD_OUT_HINTS):
        return SOLD_OUT
    if _contains(text, NOT_STARTED_HINTS):
        return NOT_STARTED
    if _contains(text, RATE_LIMIT_HINTS):
        return RATE_LIMIT
    if _contains(text, TERMINAL_MESSAGE_HINTS):
        return TERMINAL
    return RETRY


__all__ = [
    "AUTH",
    "CHALLENGE",
    "EXISTING_ORDER",
    "LIMIT",
    "NOT_STARTED",
    "RATE_LIMIT",
    "RETRY",
    "SOLD_OUT",
    "TERMINAL",
    "classify_message",
]
