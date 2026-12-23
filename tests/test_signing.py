from __future__ import annotations

from cpp_ticket.constants import NONCE_ALPHABET, NONCE_LENGTH
from cpp_ticket.signing import make_nonce, sign_ticket, sms_sign


def test_ticket_signature_known_vector():
    assert sign_ticket(12345, 1700000000, "abc") == "6976dc56dcdf1620a02423cfdcb78bf8"


def test_nonce_uses_allowed_alphabet_and_length():
    nonce = make_nonce()
    assert len(nonce) == NONCE_LENGTH
    assert set(nonce) <= set(NONCE_ALPHABET)


def test_sms_signature_is_md5_of_phone_plus_salt():
    assert sms_sign("13800000000") == "fd83e549bd0610168eecb0e15ba571cc"
