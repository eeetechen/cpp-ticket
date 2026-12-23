"""Request signing helpers reverse-engineered from the AllCPP web client.

The values are deliberately isolated here and covered by tests.  This project
does not attempt to defeat CAPTCHA, device fingerprinting or other access
controls; it only performs the ordinary client-side request signing used by
the public ticket page.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass

from .constants import (
    NONCE_ALPHABET,
    NONCE_LENGTH,
    SMS_SIGN_SALT,
    TICKET_SIGN_PREFIX,
    TICKET_SIGN_SUFFIX,
)


def make_nonce(length: int = NONCE_LENGTH) -> str:
    return "".join(secrets.choice(NONCE_ALPHABET) for _ in range(length))


@dataclass(frozen=True, slots=True)
class SignedTicketRequest:
    nonce: str
    timestamp: int
    signature: str


def sign_ticket(
    ticket_type_id: int | str,
    timestamp: int,
    nonce: str,
) -> str:
    """Return MD5(prefix + timestamp + nonce + ticketTypeId + suffix)."""

    payload = f"{TICKET_SIGN_PREFIX}{int(timestamp)}{nonce}{ticket_type_id}{TICKET_SIGN_SUFFIX}"
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def sign_ticket_now(ticket_type_id: int | str) -> SignedTicketRequest:
    nonce = make_nonce()
    timestamp = int(time.time())
    return SignedTicketRequest(
        nonce=nonce,
        timestamp=timestamp,
        signature=sign_ticket(ticket_type_id, timestamp, nonce),
    )


def sms_sign(phone: str) -> str:
    """Return the signature required by the current SMS-code endpoint."""

    return hashlib.md5(f"{phone}{SMS_SIGN_SALT}".encode()).hexdigest()


__all__ = [
    "SignedTicketRequest",
    "make_nonce",
    "sign_ticket",
    "sign_ticket_now",
    "sms_sign",
]
