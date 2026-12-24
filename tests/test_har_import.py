from __future__ import annotations

import json
import stat

import pytest

from cpp_ticket.har_import import HarImportError, import_har_auth, parse_raw_cookie_header
from cpp_ticket.store import CredentialStore


def _entry(url: str, started: str, *, cookie: str = "", **headers: str) -> dict:
    request_headers = [{"name": "Cookie", "value": cookie}] if cookie else []
    request_headers.extend({"name": name, "value": value} for name, value in headers.items())
    return {
        "startedDateTime": started,
        "request": {"method": "GET", "url": url, "headers": request_headers},
        "response": {"status": 200},
    }


def _write_har(path, entries):
    path.write_text(json.dumps({"log": {"version": "1.2", "entries": entries}}), encoding="utf-8")
    return path


def test_raw_cookie_parser_preserves_quotes_and_characters():
    cookies = parse_raw_cookie_header('token="abc+def/ghi=="; JSESSIONID=sid; acw_tc=a%20b')
    assert cookies == {"token": '"abc+def/ghi=="', "JSESSIONID": "sid", "acw_tc": "a%20b"}


def test_import_har_selects_newest_authenticated_allcpp_app_request(tmp_path):
    raw_token = '"new+token/with=quotes"'
    entries = [
        _entry(
            "https://analytics.example.com/collect",
            "2026-12-24T09:59:00.000Z",
            cookie='token="third-party"; JSESSIONID=wrong',
        ),
        _entry(
            "https://www.allcpp.cn/allcpp/user/purchaser/getList.do",
            "2026-12-24T09:40:00.000Z",
            cookie='token="old"; JSESSIONID=old-sid',
            appVersion="3.25.0",
            **{"User-Agent": "CPP/3.25.0 (iPhone; iOS 18.0; Scale/3.00)"},
        ),
        _entry(
            "https://www.allcpp.cn/allcpp/ticket/getTicketTypeList.do?eventMainId=7454",
            "2026-12-24T09:49:58.591Z",
            cookie=f"token={raw_token}; JALKSJFJASKDFJKALSJDFLJSF=device; acw_tc=gateway; JSESSIONID=sid32",
            appVersion="3.27.8",
            deviceVersion="27.0.1",
            deviceSpec="iOS",
            mobileSource="iOS",
            equipmentType="0",
            appHeader="mobile",
            **{"User-Agent": "CPP/3.27.8 (iPhone; iOS 27.0.1; Scale/3.00)"},
        ),
        _entry(
            "https://user.allcpp.cn/api/code/phone",
            "2026-12-24T09:59:59.000Z",
            cookie="JALKSJFJASKDFJKALSJDFLJSF=anonymous-only; JSESSIONID=anonymous",
        ),
    ]
    credentials, profile, summary = import_har_auth(_write_har(tmp_path / "capture.har", entries))

    assert credentials.is_logged_in
    assert credentials.token == raw_token
    assert credentials.cookies["token"] == raw_token
    assert credentials.cookies["JSESSIONID"] == "sid32"
    assert credentials.cookies["JALKSJFJASKDFJKALSJDFLJSF"] == "device"
    assert "third-party" not in credentials.cookies.values()
    assert credentials.auth_cookies()["token"] == raw_token
    assert profile.app_version == "3.27.8"
    assert profile.device_version == "27.0.1"
    assert profile.headers()["appHeader"] == "mobile"
    assert summary.source_entry_index == 2
    assert summary.host == "www.allcpp.cn"
    assert summary.cookie_names == (
        "token",
        "JALKSJFJASKDFJKALSJDFLJSF",
        "acw_tc",
        "JSESSIONID",
    )
    assert raw_token not in repr(summary)


def test_import_har_requires_token_and_session(tmp_path):
    only_anonymous = [
        _entry(
            "https://user.allcpp.cn/api/code/phone",
            "2026-12-24T09:48:49.000Z",
            cookie="JSESSIONID=anonymous",
        )
    ]
    with pytest.raises(HarImportError, match="没有找到已登录"):
        import_har_auth(_write_har(tmp_path / "anonymous.har", only_anonymous))
    missing_session = [
        _entry(
            "https://user.allcpp.cn/rest/my",
            "2026-12-24T09:49:00.000Z",
            cookie='token="abc"',
        )
    ]
    with pytest.raises(HarImportError, match="JSESSIONID"):
        import_har_auth(_write_har(tmp_path / "no-session.har", missing_session))


def test_import_har_rejects_invalid_files(tmp_path):
    with pytest.raises(HarImportError, match="无法读取"):
        import_har_auth(tmp_path / "missing.har")
    bad = tmp_path / "bad.har"
    bad.write_text("{not-json", encoding="utf-8")
    with pytest.raises(HarImportError, match="合法 JSON"):
        import_har_auth(bad)
    wrong = tmp_path / "wrong.har"
    wrong.write_text(json.dumps({"foo": []}), encoding="utf-8")
    with pytest.raises(HarImportError, match="log.entries"):
        import_har_auth(wrong)


def test_imported_credentials_and_profile_are_saved_owner_only(tmp_path):
    entries = [
        _entry(
            "https://user.allcpp.cn/rest/my",
            "2026-12-24T09:49:00.000Z",
            cookie='token="secret-token"; JSESSIONID=secret-sid',
            appVersion="3.27.8",
            deviceVersion="27.0.1",
        )
    ]
    credentials, profile, _ = import_har_auth(_write_har(tmp_path / "capture.har", entries))
    store = CredentialStore(tmp_path / "data")
    store.save(credentials)
    store.save_app_profile(profile)
    assert stat.S_IMODE(store.credentials_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.app_profile_path.stat().st_mode) == 0o600
    restored = store.load()
    assert restored.token == credentials.token
    assert restored.cookies == credentials.cookies
    assert store.load_app_profile() == profile
    assert "secret-token" not in repr(restored)
