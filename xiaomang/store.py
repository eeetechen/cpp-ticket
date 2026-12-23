"""Local credential/settings persistence and login-cookie import helpers."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import uuid
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from util.paths import project_root

from .models import Credentials

DATA_DIR_ENV = "XMT_DATA_DIR"


def data_dir() -> Path:
    raw = os.environ.get(DATA_DIR_ENV)
    if raw:
        return Path(raw).expanduser().resolve()
    candidates = [
        Path.home() / ".xiaomang-ticket",
        project_root() / "xmt_data",
        Path(sys.executable).resolve().parent / "xmt_data",
        Path(tempfile.gettempdir()) / "xiaomang-ticket",
    ]
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
            resolved.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        if os.access(resolved, os.W_OK):
            return resolved
    # Let the caller surface a useful PermissionError if every candidate failed.
    return (Path.home() / ".xiaomang-ticket").resolve()


def _atomic_write_json(path: Path, payload: dict[str, Any], *, private: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if private:
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        except OSError:
            pass


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class CredentialStore:
    """Store the login cookie and last-used UI settings under the user's home."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root).expanduser().resolve() if root else data_dir()
        self.credentials_path = self.root / "credentials.json"
        self.settings_path = self.root / "settings.json"

    def ensure_dir(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    def load(self) -> Credentials:
        data = _load_json(self.credentials_path)
        credentials = Credentials.from_dict(data)
        if not credentials.device_id:
            credentials = replace(credentials, device_id=str(uuid.uuid4()))
            self.save(credentials)
        return credentials

    def save(self, credentials: Credentials) -> None:
        self.ensure_dir()
        _atomic_write_json(
            self.credentials_path,
            credentials.to_dict(),
            private=True,
        )

    def clear(self, credentials: Credentials | None = None) -> Credentials:
        device_id = (credentials.device_id if credentials else "") or str(uuid.uuid4())
        empty = Credentials(device_id=device_id)
        self.save(empty)
        return empty

    def load_settings(self) -> dict[str, Any]:
        return _load_json(self.settings_path)

    def save_settings(self, settings: dict[str, Any]) -> None:
        self.ensure_dir()
        _atomic_write_json(self.settings_path, settings, private=False)


_COOKIE_NAME_RE = re.compile(r"^[A-Za-z0-9_\-]+$")
_HDCN_TIMESTAMP_SUFFIX_RE = re.compile(r"-\d{10,}$")


def parse_cookie_string(cookie_text: str) -> dict[str, str]:
    """Parse a browser cookie header into a name -> value mapping.

    Lines are accepted as well as the usual ``a=1; b=2`` format.  Values are
    URL-decoded when possible.
    """

    cookies: dict[str, str] = {}
    if not cookie_text:
        return cookies
    for line in cookie_text.replace("\r", "\n").replace(";", "\n").split("\n"):
        line = line.strip()
        if not line or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if not _COOKIE_NAME_RE.match(name):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        try:
            value = unquote(value)
        except Exception:
            pass
        cookies[name] = value
    return cookies


def _ticket_from_hdcn(value: str) -> str:
    """The web login cookie stores ``ticket-timestamp`` in HDCN."""

    if not value:
        return ""
    return _HDCN_TIMESTAMP_SUFFIX_RE.sub("", value)


def extract_login_state(
    cookie_text: str = "",
    ticket_field: str = "",
    uuid_field: str = "",
) -> tuple[str, str, dict[str, str]]:
    """Return ``(ticket, uuid, extra_cookies)`` from pasted browser values."""

    cookies = parse_cookie_string(cookie_text)
    ticket = (ticket_field or "").strip()
    user_uuid = (uuid_field or "").strip()

    if not ticket:
        ticket = (
            cookies.get("ticket")
            or cookies.get("HDCN")
            or cookies.get("xmmini_ticket")
            or ""
        )
        if ticket and cookies.get("HDCN") == ticket:
            ticket = _ticket_from_hdcn(ticket)
    if not user_uuid:
        user_uuid = cookies.get("uuid") or cookies.get("xmmini_uuid") or ""

    extra = {
        name: value
        for name, value in cookies.items()
        if name not in {"ticket", "HDCN", "uuid", "xmmini_ticket", "xmmini_uuid"}
    }
    return ticket.strip(), user_uuid.strip(), extra


LOGIN_SCHEMA = "xiaomang-ticket/login"
LOGIN_WARNING = (
    "此文件包含可用于登录你小芒账号的 ticket/uuid，等同于账号密码："
    "请勿分享、上传或提交到任何在线服务，用完建议删除。"
)


def build_login_export(credentials: Credentials) -> dict[str, Any]:
    """Build an exportable login-state payload (ticket/uuid/cookies)."""

    if not credentials.is_logged_in:
        raise ValueError("当前未登录，无法导出登录态")
    return {
        "schema": LOGIN_SCHEMA,
        "version": 1,
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "warning": LOGIN_WARNING,
        "login": {
            "ticket": credentials.ticket,
            "uuid": credentials.uuid,
            "phone": credentials.phone,
            "area_code": credentials.area_code or "86",
            "nickname": credentials.nickname,
            "session_id": credentials.session_id,
            "cookies": dict(credentials.cookies or {}),
        },
    }


def dump_login_export(path: str | Path, payload: dict[str, Any]) -> Path:
    """Write a login-state file with owner-only permissions on POSIX."""

    target = Path(path)
    _atomic_write_json(target, payload, private=True)
    return target


def load_login_export(path: str | Path) -> dict[str, Any]:
    """Read and validate a login-state file; returns the ``login`` mapping."""

    target = Path(path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"无法读取登录态文件：{exc}") from exc
    except ValueError as exc:
        raise ValueError("登录态文件不是合法的 JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("登录态文件不是 JSON 对象")
    if data.get("schema") != LOGIN_SCHEMA:
        raise ValueError("不是小芒抢票助手的登录态文件（schema 不匹配）")
    login = data.get("login")
    if not isinstance(login, dict):
        raise ValueError("登录态文件缺少 login 字段")
    ticket = str(login.get("ticket") or "").strip()
    user_uuid = str(login.get("uuid") or "").strip()
    if not ticket or not user_uuid:
        raise ValueError("登录态文件缺少 ticket 或 uuid")
    cookies = login.get("cookies")
    return {
        "ticket": ticket,
        "uuid": user_uuid,
        "phone": str(login.get("phone") or ""),
        "area_code": str(login.get("area_code") or "86") or "86",
        "nickname": str(login.get("nickname") or ""),
        "session_id": str(login.get("session_id") or ""),
        "cookies": {str(k): str(v) for k, v in cookies.items()}
        if isinstance(cookies, dict)
        else {},
    }


__all__ = [
    "CredentialStore",
    "DATA_DIR_ENV",
    "LOGIN_SCHEMA",
    "LOGIN_WARNING",
    "build_login_export",
    "data_dir",
    "dump_login_export",
    "extract_login_state",
    "load_login_export",
    "parse_cookie_string",
]
