"""Signing helpers for the native AllCPP iOS App ticket order endpoint.

The native App does not use the H5/MD5 scheme in :mod:`cpp_ticket.signing`.
Its order payload uses a millisecond timestamp and a short nonce; the raw
string is reversed, uppercased and then hashed with MD5.  The constants and
algorithm match RanaRun's ``utils/signer/gen.py``.

Only ordinary request signing is implemented here.  CAPTCHA, human checks and
device attestation remain outside this project and are never bypassed.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass

from .constants import (
    APP_NONCE_ALPHABET,
    APP_NONCE_LENGTH,
    APP_SIGN_PREFIX,
    APP_SIGN_SUFFIX,
)


def make_app_nonce(length: int = APP_NONCE_LENGTH) -> str:
    """Return a random nonce using the native App's observed alphabet."""

    if length <= 0:
        raise ValueError("nonce length must be positive")
    return "".join(secrets.choice(APP_NONCE_ALPHABET) for _ in range(length))


@dataclass(frozen=True, slots=True)
class SignedAppRequest:
    nonce: str
    timestamp: int
    signature: str


def sign_app_ticket(
    ticket_type_id: int | str,
    timestamp_ms: int,
    nonce: str,
) -> str:
    """Return ``md5(upper(reverse(prefix + ts + nonce + ticket + suffix)))``.

    ``timestamp_ms`` is a 13-digit Unix millisecond timestamp.  The nonce is
    not modified separately: uppercasing the whole reversed string affects it
    as well, exactly like the reference implementation.
    """

    timestamp = int(timestamp_ms)
    if timestamp < 10_000_000_000:
        raise ValueError("App order timestamps must be in milliseconds")
    if not nonce:
        raise ValueError("App order signature requires a non-empty nonce")
    raw = f"{APP_SIGN_PREFIX}{timestamp}{nonce}{ticket_type_id}{APP_SIGN_SUFFIX}"
    return hashlib.md5(raw[::-1].upper().encode("utf-8")).hexdigest()


def sign_app_ticket_now(
    ticket_type_id: int | str, *, timestamp_ms: int | None = None
) -> SignedAppRequest:
    """Create a fresh signed App order request.

    ``timestamp_ms`` can be supplied from the client's calibrated clock.  When
    omitted, the local wall clock is used like in the reference implementation.
    """

    nonce = make_app_nonce()
    timestamp = int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms)
    return SignedAppRequest(
        nonce=nonce,
        timestamp=timestamp,
        signature=sign_app_ticket(ticket_type_id, timestamp, nonce),
    )


__all__ = [
    "SignedAppRequest",
    "make_app_nonce",
    "sign_app_ticket",
    "sign_app_ticket_now",
]
