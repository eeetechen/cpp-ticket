from __future__ import annotations

import os

import pytest

from xiaomang.models import Credentials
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


def test_login_export_roundtrip(tmp_path):
    from xiaomang.store import (
        build_login_export,
        dump_login_export,
        load_login_export,
    )

    creds = Credentials(
        ticket="t-123",
        uuid="u-456",
        phone="13800138000",
        area_code="86",
        nickname="测试",
        device_id="device",
        session_id="sid",
        cookies={"SESSIONID_KEY": "sid"},
    )
    payload = build_login_export(creds)
    assert payload["schema"] == "xiaomang-ticket/login"
    assert payload["login"]["ticket"] == "t-123"
    assert "等同于账号密码" in payload["warning"]

    path = dump_login_export(tmp_path / "login.json", payload)
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600

    loaded = load_login_export(path)
    assert loaded["ticket"] == "t-123"
    assert loaded["uuid"] == "u-456"
    assert loaded["phone"] == "13800138000"
    assert loaded["area_code"] == "86"
    assert loaded["cookies"] == {"SESSIONID_KEY": "sid"}


def test_login_export_requires_login():
    from xiaomang.store import build_login_export

    with pytest.raises(ValueError, match="未登录"):
        build_login_export(Credentials(device_id="d"))


def test_login_file_validation(tmp_path):
    import json as _json

    from xiaomang.store import build_login_export, dump_login_export, load_login_export

    creds = Credentials(ticket="t", uuid="u", device_id="d")
    good = build_login_export(creds)

    # wrong schema
    bad = dict(good, schema="other/login")
    p1 = dump_login_export(tmp_path / "a.json", bad)
    with pytest.raises(ValueError, match="schema"):
        load_login_export(p1)

    # missing ticket
    no_ticket = _json.loads(_json.dumps(good))
    no_ticket["login"]["ticket"] = ""
    p2 = dump_login_export(tmp_path / "b.json", no_ticket)
    with pytest.raises(ValueError, match="ticket"):
        load_login_export(p2)

    # not JSON
    p3 = tmp_path / "c.json"
    p3.write_text("{oops", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON"):
        load_login_export(p3)

    # missing file
    with pytest.raises(ValueError, match="无法读取"):
        load_login_export(tmp_path / "missing.json")
