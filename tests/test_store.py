from __future__ import annotations

import os

from xiaomang.store import (
    CredentialStore,
    extract_login_state,
    parse_cookie_string,
)


def test_cookie_parser_and_hdcn_suffix():
    cookie_text = "HDCN=abc123-1797924342714; uuid=user-uuid; SESSIONID_KEY=sid; theme=dark"
    cookies = parse_cookie_string(cookie_text)
    ticket, user_uuid, extra = extract_login_state(cookie_text)
    assert cookies["HDCN"] == "abc123-1797924342714"
    assert ticket == "abc123"
    assert user_uuid == "user-uuid"
    assert extra["SESSIONID_KEY"] == "sid"
    assert "HDCN" not in extra


def test_explicit_ticket_uuid_wins():
    ticket, user_uuid, _ = extract_login_state(
        "HDCN=old-1797924342714; uuid=old-uuid",
        "new-ticket",
        "new-uuid",
    )
    assert ticket == "new-ticket"
    assert user_uuid == "new-uuid"


def test_credential_store_roundtrip(tmp_path):
    store = CredentialStore(tmp_path)
    creds = store.load()
    assert creds.device_id
    saved = store.credentials_path
    assert saved.exists()
    if os.name != "nt":
        assert saved.stat().st_mode & 0o777 == 0o600

    creds.ticket = "ticket-value"
    creds.uuid = "user-uuid"
    creds.phone = "13800138000"
    creds.cookies = {"SESSIONID_KEY": "sid"}
    store.save(creds)
    loaded = store.load()
    assert loaded.ticket == "ticket-value"
    assert loaded.uuid == "user-uuid"
    assert loaded.phone == "13800138000"
    assert loaded.cookies == {"SESSIONID_KEY": "sid"}

    cleared = store.clear(loaded)
    assert not cleared.is_logged_in
    assert cleared.device_id == creds.device_id


def test_corrupt_credentials_file_is_ignored(tmp_path):
    store = CredentialStore(tmp_path)
    store.ensure_dir()
    store.credentials_path.write_text("{not-json", encoding="utf-8")
    creds = store.load()
    assert creds.device_id
    assert not creds.is_logged_in


def test_settings_roundtrip(tmp_path):
    store = CredentialStore(tmp_path)
    store.save_settings({"goods_id": "123", "submit_at_start": True})
    assert store.load_settings() == {
        "goods_id": "123",
        "submit_at_start": True,
    }
