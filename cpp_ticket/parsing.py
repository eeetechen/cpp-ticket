"""Parsing helpers for AllCPP links and IDs."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

_EVENT_QUERY_KEYS = ("event", "eventmainid", "eventid", "event_id", "id")
_ID_RE = re.compile(r"^\d{1,12}$")


def parse_event_id(value: str) -> int:
    """Extract an AllCPP event-main ID from an ID or web link.

    Supported examples::

        7454
        https://cp.allcpp.cn/#/ticket/detail?event=7454
        https://www.allcpp.cn/allcpp/event/eventMain.do?eventMainId=7454
        https://www.allcpp.cn/m/event/eventMain.do?eventMainId=7454
    """

    text = str(value or "").strip()
    if not text:
        raise ValueError("请输入 CPP 活动链接或活动 ID")
    if _ID_RE.match(text):
        event_id = int(text)
        if event_id <= 0:
            raise ValueError("活动 ID 无效")
        return event_id

    parsed = urlparse(text)
    candidates: list[str] = []
    if parsed.query:
        candidates.append(parsed.query)
    if parsed.fragment and "?" in parsed.fragment:
        candidates.append(parsed.fragment.split("?", 1)[1])
    for query in candidates:
        params = parse_qs(query)
        lowered = {key.lower(): values for key, values in params.items()}
        for key in _EVENT_QUERY_KEYS:
            values = lowered.get(key)
            if values:
                candidate = values[0].strip()
                if _ID_RE.match(candidate):
                    event_id = int(candidate)
                    if event_id > 0:
                        return event_id

    # Last-resort support for URLs copied from the mobile app where the event
    # id is the final path segment (for example /ticket/7454).
    match = re.search(r"(?:/|^)(\d{2,12})(?:[/?.&#]|$)", text)
    if match and ("allcpp" in parsed.netloc.lower() or parsed.scheme):
        event_id = int(match.group(1))
        if event_id > 0:
            return event_id
    raise ValueError("没能从输入中识别活动 ID；请粘贴带有 event=... 的 CPP 活动链接或直接填数字")


__all__ = ["parse_event_id"]
