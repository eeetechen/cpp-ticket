"""Safely import an AllCPP App session from a Stream HAR capture.

Only cookies and non-secret App headers from authenticated ``*.allcpp.cn``
requests are considered.  Third-party analytics, push SDK and image traffic is
ignored.  Cookie values (including the App's quoted ``token`` value) are kept
verbatim so the replayed Cookie header matches the captured App request.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .app_protocol import AppDeviceProfile
from .models import Credentials

_COOKIE_NAME_RE = re.compile(r"^[A-Za-z0-9_\-]+$")
_ALLCPP_HOSTS = {"allcpp.cn", "www.allcpp.cn", "user.allcpp.cn", "api.allcpp.cn"}


class HarImportError(ValueError):
    """The HAR did not contain a usable native AllCPP login session."""


@dataclass(frozen=True, slots=True)
class HarImportSummary:
    source_entry_index: int
    captured_at: str
    cookie_names: tuple[str, ...]
    app_version: str
    device_version: str
    host: str


def parse_raw_cookie_header(value: str) -> dict[str, str]:
    """Parse a Cookie header without stripping quotes from cookie values."""

    cookies: dict[str, str] = {}
    for chunk in str(value or "").split(";"):
        if "=" not in chunk:
            continue
        name, raw_value = chunk.split("=", 1)
        name = name.strip()
        raw_value = raw_value.strip()
        if not name or not _COOKIE_NAME_RE.match(name):
            continue
        cookies[name] = raw_value
    return cookies


def _entry_timestamp(entry: dict[str, Any]) -> float:
    raw = str(entry.get("startedDateTime") or "").strip()
    if not raw:
        return 0.0
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _request_headers(entry: dict[str, Any]) -> dict[str, str]:
    request = entry.get("request")
    if not isinstance(request, dict):
        return {}
    headers: dict[str, str] = {}
    for item in request.get("headers") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip().lower()
        value = item.get("value")
        if name and isinstance(value, (str, int, float)):
            headers[name] = str(value)
    return headers


def import_har_auth(
    path: str | Path,
) -> tuple[Credentials, AppDeviceProfile, HarImportSummary]:
    """Return the newest authenticated native App cookies and device profile."""

    target = Path(path).expanduser()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except OSError as exc:
        raise HarImportError(f"无法读取 HAR 文件：{exc}") from exc
    except ValueError as exc:
        raise HarImportError("HAR 文件不是合法 JSON") from exc
    log = payload.get("log") if isinstance(payload, dict) else None
    entries = log.get("entries") if isinstance(log, dict) else None
    if not isinstance(entries, list):
        raise HarImportError("HAR 文件缺少 log.entries")

    candidates: list[tuple[int, int, float, dict[str, str], dict[str, str], str, str]] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        request = entry.get("request")
        if not isinstance(request, dict):
            continue
        try:
            parsed_url = urlsplit(str(request.get("url") or ""))
            host = (parsed_url.hostname or "").lower()
        except ValueError:
            continue
        if host not in _ALLCPP_HOSTS:
            continue
        headers = _request_headers(entry)
        cookies = parse_raw_cookie_header(headers.get("cookie", ""))
        token = cookies.get("token", "")
        if not token:
            continue
        has_session = 1 if cookies.get("JSESSIONID") else 0
        started = str(entry.get("startedDateTime") or "")
        candidates.append(
            (has_session, index, _entry_timestamp(entry), cookies, headers, started, host)
        )

    if not candidates:
        raise HarImportError(
            "抓包里没有找到已登录的 AllCPP App 请求（需包含 token Cookie；"
            "请确认导出时已登录并浏览过活动/票档）"
        )
    has_session, index, timestamp, cookies, headers, started, host = max(
        candidates, key=lambda item: (item[0], item[2], item[1])
    )
    if not has_session:
        raise HarImportError("抓包中的登录请求缺少 JSESSIONID，无法还原原生 App 会话")
    if timestamp <= 0:
        raise HarImportError("无法确定抓包中登录请求的时间")
    # Keep the raw Cookie values byte-for-byte.  In particular the captured
    # token contains '+', '/', '=' and is sent by the App inside double quotes.
    raw_token = cookies["token"]
    credentials = Credentials(
        token=raw_token,
        cookies=dict(cookies),
        updated_at=time.time(),
    )
    profile_data = {
        "appVersion": headers.get("appversion"),
        "deviceVersion": headers.get("deviceversion"),
        "deviceSpec": headers.get("devicespec"),
        "mobileSource": headers.get("mobilesource"),
        "equipmentType": headers.get("equipmenttype"),
        "appHeader": headers.get("appheader"),
        "userAgent": headers.get("user-agent"),
    }
    profile = AppDeviceProfile.from_mapping(profile_data)
    summary = HarImportSummary(
        source_entry_index=index,
        captured_at=started,
        cookie_names=tuple(cookies),
        app_version=profile.app_version,
        device_version=profile.device_version,
        host=host,
    )
    return credentials, profile, summary


__all__ = [
    "HarImportError",
    "HarImportSummary",
    "import_har_auth",
    "parse_raw_cookie_header",
]
