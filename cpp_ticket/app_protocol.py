"""Native mobile App header/device profile helpers.

The defaults mirror the iOS 3.27.8 requests in the supplied Stream capture.
Importing a HAR via :mod:`cpp_ticket.har_import` can override the profile with
the exact non-secret device headers of the captured device.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .constants import (
    APP_DEVICE_SPEC,
    APP_DEVICE_VERSION,
    APP_EQUIPMENT_TYPE,
    APP_HEADER_VALUE,
    APP_MOBILE_SOURCE,
    APP_USER_AGENT,
    APP_VERSION,
)


def _clean(value: Any, fallback: str) -> str:
    text = str(value if value is not None else "").strip()
    if not text or any(ch in text for ch in "\r\n\x00"):
        return fallback
    return text


@dataclass(frozen=True, slots=True)
class AppDeviceProfile:
    """Non-secret headers identifying the native App build and device."""

    app_version: str = APP_VERSION
    device_version: str = APP_DEVICE_VERSION
    device_spec: str = APP_DEVICE_SPEC
    mobile_source: str = APP_MOBILE_SOURCE
    equipment_type: str = APP_EQUIPMENT_TYPE
    app_header: str = APP_HEADER_VALUE
    user_agent: str = APP_USER_AGENT

    @classmethod
    def from_mapping(cls, data: Any) -> AppDeviceProfile:
        if not isinstance(data, dict):
            return cls()
        lowered = {
            str(key).replace("_", "").replace("-", "").lower(): value for key, value in data.items()
        }

        def pick(camel: str, fallback: str) -> str:
            return _clean(lowered.get(camel.lower()), fallback)

        app_version = pick("appVersion", APP_VERSION)
        device_version = pick("deviceVersion", APP_DEVICE_VERSION)
        user_agent = pick(
            "userAgent", f"CPP/{app_version} (iPhone; iOS {device_version}; Scale/3.00)"
        )
        return cls(
            app_version=app_version,
            device_version=device_version,
            device_spec=pick("deviceSpec", APP_DEVICE_SPEC),
            mobile_source=pick("mobileSource", APP_MOBILE_SOURCE),
            equipment_type=pick("equipmentType", APP_EQUIPMENT_TYPE),
            app_header=pick("appHeader", APP_HEADER_VALUE),
            user_agent=user_agent,
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "appVersion": self.app_version,
            "deviceVersion": self.device_version,
            "deviceSpec": self.device_spec,
            "mobileSource": self.mobile_source,
            "equipmentType": self.equipment_type,
            "appHeader": self.app_header,
            "userAgent": self.user_agent,
        }

    def headers(self) -> dict[str, str]:
        """Return the non-secret headers seen on captured iOS API calls."""

        return {
            "Accept": "*/*",
            "Accept-Language": "zh-Hans-CN;q=1",
            "Accept-Encoding": "gzip, deflate, br",
            "Connection": "keep-alive",
            "appVersion": self.app_version,
            "deviceVersion": self.device_version,
            "deviceSpec": self.device_spec,
            "mobileSource": self.mobile_source,
            "equipmentType": self.equipment_type,
            "appHeader": self.app_header,
            "User-Agent": self.user_agent,
        }


DEFAULT_APP_DEVICE = AppDeviceProfile()


__all__ = ["AppDeviceProfile", "DEFAULT_APP_DEVICE"]
