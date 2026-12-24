"""Exceptions raised by the AllCPP client and runner."""

from __future__ import annotations


class CppError(Exception):
    """Base error shown to the user."""


class CppAuthError(CppError):
    """Login state is missing, invalid or expired."""


class CppChallengeError(CppError):
    """AllCPP requested a human-verification challenge.

    The tool never attempts to solve or bypass the challenge.  The user must
    complete it in the official app/web and then update the login state.
    """


class CppNetworkError(CppError):
    """Network failure while talking to AllCPP.

    ``uncertain`` is true when the request might have reached the server and
    could have created an order (for example a read timeout after sending a
    purchase request).  Callers must not blindly resubmit in that case.
    """

    def __init__(self, message: str, *, uncertain: bool = False) -> None:
        super().__init__(message)
        self.uncertain = uncertain


class CppProtocolError(CppError):
    """The server returned an unexpected payload."""

    def __init__(self, message: str, *, uncertain: bool = False) -> None:
        super().__init__(message)
        self.uncertain = uncertain


class CppRateLimitError(CppError):
    """The server explicitly rate limited the request."""


class CppSoldOutError(CppError):
    """The requested quantity is not available right now."""


class CppNotStartedError(CppError):
    """The ticket is not on sale yet."""


class CppLimitError(CppError):
    """The account already bought the maximum or is over the purchase limit."""


class CppExistingOrderError(CppLimitError):
    """An unpaid / duplicate order already exists for this event.

    The runner can recover it from the account's unpaid order list instead of
    abandoning a ticket the user may already hold.
    """


class CppApiError(CppError):
    """An explicit error response returned by AllCPP."""

    def __init__(self, message: str, *, code: object = None) -> None:
        super().__init__(message)
        self.code = code


__all__ = [
    "CppApiError",
    "CppAuthError",
    "CppChallengeError",
    "CppError",
    "CppExistingOrderError",
    "CppLimitError",
    "CppNetworkError",
    "CppNotStartedError",
    "CppProtocolError",
    "CppRateLimitError",
    "CppSoldOutError",
]
