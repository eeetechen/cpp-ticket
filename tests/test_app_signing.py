from __future__ import annotations

import pytest

from cpp_ticket.app_signing import (
    make_app_nonce,
    sign_app_ticket,
    sign_app_ticket_now,
)
from cpp_ticket.constants import APP_NONCE_ALPHABET, APP_NONCE_LENGTH


@pytest.mark.parametrize(
    ("timestamp", "nonce", "ticket_id", "expected"),
    [
        (1700000000000, "ABCDE", "6525", "23914ce933de0be43df429b09dbea779"),
        (1798113600123, "WXYZ2", "6521", "2290ff666ff4b452a12281868f69b1f0"),
    ],
)
def test_native_app_signature_matches_ranarun_vectors(timestamp, nonce, ticket_id, expected):
    assert sign_app_ticket(ticket_id, timestamp, nonce) == expected


def test_native_app_signature_normalizes_nonce_case_as_part_of_whole_reverse():
    assert sign_app_ticket(6525, 1700000000000, "abcde") == sign_app_ticket(
        6525, 1700000000000, "ABCDE"
    )
    assert sign_app_ticket(6525, 1700000000000, "ABCDE") != sign_app_ticket(
        6526, 1700000000000, "ABCDE"
    )


def test_native_app_signature_requires_millisecond_timestamp_and_nonce():
    with pytest.raises(ValueError, match="milliseconds"):
        sign_app_ticket(6525, 1700000000, "ABCDE")
    with pytest.raises(ValueError, match="nonce"):
        sign_app_ticket(6525, 1700000000000, "")


def test_native_app_nonce_alphabet_and_length():
    nonce = make_app_nonce()
    assert len(nonce) == APP_NONCE_LENGTH == 5
    assert set(nonce) <= set(APP_NONCE_ALPHABET)
    assert APP_NONCE_ALPHABET == "ABCDEFGHJKMNPQRSTWXYZ"


def test_native_app_signed_request_uses_millisecond_timestamp(monkeypatch):
    monkeypatch.setattr("cpp_ticket.app_signing.time.time", lambda: 1700000000.1239)
    monkeypatch.setattr("cpp_ticket.app_signing.make_app_nonce", lambda: "ABCDE")
    signed = sign_app_ticket_now(6525)
    assert signed.timestamp == 1700000000123
    assert signed.timestamp > 10_000_000_000
    assert signed.signature == sign_app_ticket(6525, 1700000000123, "ABCDE")
