"""Local login/settings persistence and cookie import helpers."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from util.paths import project_root

from .app_protocol import AppDeviceProfile
from .constants import APP_DEVICE_PROFILE_FILE, APP_NOTIFICATION_FILE
from .models import Credentials
from .notify import NotificationConfig

DATA_DIR_ENV = "CPP_TICKET_DATA_DIR"
_COOKIE_NAME_RE = re.compile(r"^[A-Za-z0-9_\-]+$")


def data_dir() -> Path:
    raw = os.environ.get(DATA_DIR_ENV)
    if raw:
        return Path(raw).expanduser().resolve()
    candidates = [
        Path.home() / ".cpp-ticket",
        project_root() / "cpp_data",
        Path(sys.executable).resolve().parent / "cpp_data",
        Path(tempfile.gettempdir()) / "cpp-ticket",
    ]
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
            resolved.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        if os.access(resolved, os.W_OK):
            return resolved
    return (Path.home() / ".cpp-ticket").resolve()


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


def write_private_json(path: str | Path, payload: dict[str, Any]) -> Path:
    """Atomically write an owner-only JSON file for local private state."""

    target = Path(path).expanduser()
    _atomic_write_json(target, payload, private=True)
    return target


class CredentialStore:
    """Store login state and last-used UI settings in the user's data dir."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root).expanduser().resolve() if root else data_dir()
        self.credentials_path = self.root / "credentials.json"
        self.settings_path = self.root / "settings.json"
        self.app_profile_path = self.root / APP_DEVICE_PROFILE_FILE
        self.notification_config_path = self.root / APP_NOTIFICATION_FILE
        self.pay_dir = self.root / "pay"

    def ensure_dir(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    def load(self) -> Credentials:
        return Credentials.from_dict(_load_json(self.credentials_path))

    def save(self, credentials: Credentials) -> None:
        self.ensure_dir()
        _atomic_write_json(
            self.credentials_path,
            credentials.to_dict(),
            private=True,
        )

    def clear(self) -> Credentials:
        empty = Credentials(updated_at=0.0)
        self.save(empty)
        return empty

    def load_settings(self) -> dict[str, Any]:
        return _load_json(self.settings_path)

    def save_settings(self, settings: dict[str, Any]) -> None:
        self.ensure_dir()
        _atomic_write_json(self.settings_path, settings, private=False)

    def load_app_profile(self) -> AppDeviceProfile:
        """Load the captured native App device profile, or use safe defaults."""

        if not self.app_profile_path.is_file():
            return AppDeviceProfile()
        return AppDeviceProfile.from_mapping(_load_json(self.app_profile_path))

    def save_app_profile(self, profile: AppDeviceProfile) -> None:
        self.ensure_dir()
        write_private_json(self.app_profile_path, profile.to_dict())

    def load_notification_config(self) -> NotificationConfig:
        """Load notification preferences and provider tokens (private file)."""

        if not self.notification_config_path.is_file():
            return NotificationConfig().normalized()
        return NotificationConfig.from_mapping(_load_json(self.notification_config_path))

    def save_notification_config(self, config: NotificationConfig) -> None:
        self.ensure_dir()
        write_private_json(self.notification_config_path, config.normalized().to_dict())


def _cookie_items_from_json(data: Any) -> dict[str, str]:
    if isinstance(data, dict):
        if isinstance(data.get("cookies"), list | dict):
            return _cookie_items_from_json(data["cookies"])
        if "name" in data and "value" in data:
            name = str(data.get("name") or "")
            if _COOKIE_NAME_RE.match(name):
                return {name: str(data.get("value") or "")}
            return {}
        if all(isinstance(value, (str, int, float)) for value in data.values()):
            return {
                str(name): str(value)
                for name, value in data.items()
                if _COOKIE_NAME_RE.match(str(name))
            }
        return {}
    if isinstance(data, list):
        cookies: dict[str, str] = {}
        for item in data:
            if isinstance(item, dict):
                cookies.update(_cookie_items_from_json(item))
            elif isinstance(item, str) and "=" in item:
                cookies.update(parse_cookie_string(item))
        return cookies
    return {}


def parse_cookie_string(cookie_text: str) -> dict[str, str]:
    """Parse browser cookie text, Cookie-Editor JSON, or a Netscape file.

    Values are kept verbatim: AllCPP cookies can contain percent-encoded
    characters, and decoding them would break the signed session.
    """

    cookies: dict[str, str] = {}
    raw = str(cookie_text or "").strip()
    if not raw:
        return cookies
    if raw[:1] in {"{", "["}:
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if parsed is not None:
            return _cookie_items_from_json(parsed)

    if raw.lower().startswith("cookie:"):
        raw = raw.split(":", 1)[1]
    for line in raw.replace("\r", "\n").split("\n"):
        line = line.strip()
        if not line:
            continue
        if line.startswith("#") or line.startswith("Cookie:"):
            continue
        # Netscape cookie.txt: domain, flag, path, secure, expiry, name, value
        if "\t" in line:
            fields = line.split("\t")
            if len(fields) >= 7:
                name, value = fields[5].strip(), fields[6].strip()
                if _COOKIE_NAME_RE.match(name):
                    cookies[name] = value
            continue
        # Header format: name=value; name=value
        for chunk in line.split(";"):
            if "=" not in chunk:
                continue
            name, value = chunk.split("=", 1)
            name = name.strip()
            if not _COOKIE_NAME_RE.match(name):
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = value[1:-1]
            cookies[name] = value
    return cookies


def extract_login_state(cookie_text: str = "") -> dict[str, str]:
    """Return normalized cookies from imported browser login text."""

    cookies = parse_cookie_string(cookie_text)
    if cookies.get("token"):
        cookies["token"] = cookies["token"].strip()
    return cookies


__all__ = [
    "CredentialStore",
    "DATA_DIR_ENV",
    "data_dir",
    "extract_login_state",
    "parse_cookie_string",
    "write_private_json",
]
