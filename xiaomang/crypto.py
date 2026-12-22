"""Signing and encryption helpers ported from the Xiaomang H5 client.

The web client uses four distinct mechanisms:

* ``xm_dig_v1``: an MD5 signature over normalized query parameters (plus an
  optional JSON body) with a fixed application secret.
* ``dysign``: Base64(XXTEA-json) keyed by an MD5 string derived from the user
  UUID and the client version.
* ``masign``: a small proof-of-work variant of ``dysign`` whose Base64 text
  must satisfy a lookup prefix/suffix rule.
* AES-ECB for the login phone number and SMS code.

Everything here is deterministic except the salt and proof-of-work search.
The test-suite contains vectors captured from the live H5 bundle.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import random
import struct
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .constants import (
    AES_KEY,
    APP_KEY,
    APP_SECRET,
    DEFAULT_VERSION_MA_BIG,
    DEFAULT_VERSION_MA_SI,
    SMS_SIGN_SECRET,
)

_DELTA = 0x9E3779B9
_MASK = 0xFFFFFFFF


def md5_hex(text: str) -> str:
    """Return the lowercase hexadecimal MD5 of *text* (UTF-8)."""

    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _js_lower(text: str) -> str:
    # The H5 code calls String.prototype.toLowerCase().  For the ASCII/Chinese
    # payloads used here Python's lower() is equivalent.
    return text.lower()


def _js_string(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (dict, list)):
        # This branch is not used by Xiaomang's signing code; keep a JS-like
        # fallback rather than leaking Python-specific representations.
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _sort_object(value: Any) -> Any:
    """Recursively sort object keys, keeping array order (JS ``s0``)."""

    if isinstance(value, Mapping):
        return {key: _sort_object(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, (list, tuple)):
        return [_sort_object(item) for item in value]
    return value


def compact_json(value: Any, *, sort_keys: bool = True) -> str:
    """Serialize like ``JSON.stringify`` with optional recursive key sorting."""

    normalized = _sort_object(value) if sort_keys else value
    return json.dumps(
        normalized,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def _parse_query(query: str) -> dict[str, str]:
    query = query[1:] if query.startswith("?") else query
    params: dict[str, str] = {}
    for key, value in parse_qsl(query, keep_blank_values=True):
        params[key] = value
    return params


def xm_dig_v1(
    query: str | Mapping[str, Any],
    data: Any = None,
    *,
    app_key: str | None = None,
    app_secret: str = APP_SECRET,
) -> str:
    """Compute the ``xm_dig_v1`` request signature.

    ``query`` is the URL query that will be sent (with or without a leading
    ``?``).  ``data`` is the JSON body for JSON POST requests.  Form bodies are
    deliberately not signed: the H5 interceptor converts form data to
    ``URLSearchParams`` before calling the signer, so its signer sees no object
    body.  Pass ``data=None`` for GET/form requests.
    """

    if isinstance(query, str):
        params: dict[str, Any] = _parse_query(query)
    else:
        params = {str(key): value for key, value in query.items()}

    # The H5 signer deletes dysign and xm_dig_v1 before calculating the digest.
    params.pop("dysign", None)
    params.pop("xm_dig_v1", None)
    if app_key is None:
        params.setdefault("app_key", APP_KEY)
        app_key = str(params["app_key"])
    else:
        params.setdefault("app_key", app_key)

    if isinstance(data, str):
        try:
            parsed = json.loads(data)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            data = parsed
    if isinstance(data, Mapping):
        # H5 adds the body as a compact, recursively sorted JSON string.
        params["body"] = compact_json(dict(data))

    filtered = {
        str(key): _js_string(value)
        for key, value in params.items()
        if value is not None and value != ""
    }
    raw = "&".join(f"{key}={filtered[key]}" for key in sorted(filtered))
    raw = _js_lower(raw) + f"&app_secret={app_secret}"
    return md5_hex(raw)


def _to_words(data: bytes, *, include_length: bool) -> list[int]:
    word_count = (len(data) + 3) // 4
    words = [0] * (word_count + (1 if include_length else 0))
    for index, byte in enumerate(data):
        words[index >> 2] |= byte << ((index & 3) * 8)
    if include_length:
        words[word_count] = len(data)
    return words


def _from_words(words: list[int]) -> bytes:
    return b"".join(struct.pack("<I", word & _MASK) for word in words)


def _mx(
    sum_: int,
    y: int,
    z: int,
    p: int,
    e: int,
    key: list[int],
) -> int:
    return (
        (((z >> 5) ^ (y << 2)) + ((y >> 3) ^ (z << 4)))
        ^ ((sum_ ^ y) + (key[(p & 3) ^ e] ^ z))
    ) & _MASK


def xxtea_encrypt(data: bytes, key: bytes) -> bytes:
    """XXTEA encryption compatible with the H5 client's implementation."""

    if not data or not key:
        raise ValueError("XXTEA requires non-empty data and key")
    words = _to_words(data, include_length=True)
    key_words = _to_words(key, include_length=False)
    while len(key_words) < 4:
        key_words.append(0)

    n = len(words) - 1
    z = words[n]
    total = 0
    rounds = 6 + 52 // (n + 1)
    while rounds > 0:
        rounds -= 1
        total = (total + _DELTA) & _MASK
        e = (total >> 2) & 3
        for p in range(n):
            y = words[p + 1]
            words[p] = (words[p] + _mx(total, y, z, p, e, key_words)) & _MASK
            z = words[p]
        y = words[0]
        words[n] = (words[n] + _mx(total, y, z, n, e, key_words)) & _MASK
        z = words[n]
    return _from_words(words)


def _server_seconds(now_ms: float) -> int:
    return int(now_ms / 1000)


def _dy_key(uuid: str, version: str) -> bytes:
    source = f'string xiaomang = "{uuid}|{version}";'
    return md5_hex(source).encode("ascii")


def _ma_key(uuid: str, version: str) -> bytes:
    source = f'string ma = "{uuid}|{version}";'
    return md5_hex(source).encode("ascii")


def dy_sign(uuid: str, version: str, now_ms: float) -> str:
    payload = compact_json(
        {"uuid": uuid, "reunixtime": _server_seconds(now_ms)},
        sort_keys=False,
    )
    cipher = xxtea_encrypt(payload.encode("utf-8"), _dy_key(uuid, version))
    return base64.b64encode(cipher).decode("ascii")


def ma_sign_once(
    uuid: str,
    version: str,
    now_ms: float,
    salt: int,
) -> str:
    payload = compact_json(
        {
            "uuid": uuid,
            "reunixtime": _server_seconds(now_ms),
            "salt": int(salt),
        },
        sort_keys=False,
    )
    cipher = xxtea_encrypt(payload.encode("utf-8"), _ma_key(uuid, version))
    return base64.b64encode(cipher).decode("ascii")


def ma_sign(
    uuid: str,
    version: str,
    now_ms: float,
    *,
    big: str = DEFAULT_VERSION_MA_BIG,
    si: str = DEFAULT_VERSION_MA_SI,
    max_attempts: int = 100_000,
    rng: random.Random | None = None,
) -> str:
    """Find a ``masign`` proof-of-work accepted by the H5 verifier."""

    random_source = rng.random if rng is not None else random.random
    key = _ma_key(uuid, version)
    for _ in range(max_attempts):
        # Math.floor(Math.random() * 2 ** 32) + 1, multiplied by 38833.
        salt = (math.floor(random_source() * 2**32) + 1) * 38833
        candidate = base64.b64encode(
            xxtea_encrypt(
                compact_json(
                    {
                        "uuid": uuid,
                        "reunixtime": _server_seconds(now_ms),
                        "salt": salt,
                    },
                    sort_keys=False,
                ).encode("utf-8"),
                key,
            )
        ).decode("ascii")
        if candidate <= big and si in candidate:
            return candidate
    raise RuntimeError("masign proof-of-work search exceeded its attempt limit")


def aes_ecb_encrypt_base64(value: str, key: str = AES_KEY) -> str:
    """Encrypt a login field the way ``L4`` does (AES-ECB/PKCS7/Base64)."""

    if not value:
        return ""
    padder = padding.PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(value.encode("utf-8")) + padder.finalize()
    cipher = Cipher(algorithms.AES(key.encode("utf-8")), modes.ECB())
    encryptor = cipher.encryptor()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(encrypted).decode("ascii")


def sms_sign(
    mobile: str,
    operation: str = "mobilecodelogin",
    *,
    invoker: str = "mecom",
    secret: str = SMS_SIGN_SECRET,
) -> str:
    """Signature used by ``/v3/GetMobileCode``."""

    parts = sorted(
        {
            "invoker": invoker,
            "mobile": mobile,
            "operation": operation,
        }.items()
    )
    raw = "&".join(f"{key}={value}" for key, value in parts)
    return md5_hex(f"{raw}&secret_key={secret}".lower())


__all__ = [
    "aes_ecb_encrypt_base64",
    "compact_json",
    "dy_sign",
    "ma_sign",
    "ma_sign_once",
    "md5_hex",
    "sms_sign",
    "xm_dig_v1",
    "xxtea_encrypt",
]
