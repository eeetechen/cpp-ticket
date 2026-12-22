"""Exceptions raised by the Xiaomang client."""

from __future__ import annotations

from typing import Any


class XiaomangError(RuntimeError):
    """Base error carrying the server's business error code and message."""

    def __init__(
        self,
        message: str,
        *,
        code: int | str | None = None,
        data: Any = None,
        payload: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.data = data
        self.payload = payload

    def __str__(self) -> str:
        base = super().__str__()
        if self.code is None:
            return base
        return f"{base}（错误码 {self.code}）"


class XiaomangAuthError(XiaomangError):
    """The login state is missing or expired."""


class XiaomangChallengeError(XiaomangError):
    """The platform requires an interactive slider/risk verification."""

    def __init__(self, message: str, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)


class XiaomangRateLimitError(XiaomangError):
    """Too many requests / queue device limit reached."""


class XiaomangProtocolError(XiaomangError):
    """The response did not match the protocol we expect."""


class XiaomangNetworkError(XiaomangError):
    """A network request failed before a usable response was received."""

