"""Shared test helpers."""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests
from requests.cookies import RequestsCookieJar


def make_response(
    payload: Any = None,
    *,
    status: int = 200,
    text: str | None = None,
    content_type: str = "application/json;charset=UTF-8",
    url: str = "https://www.allcpp.cn/test",
    cookies: dict[str, str] | None = None,
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    if text is None:
        text = json.dumps(payload, ensure_ascii=False)
    response._content = text.encode("utf-8")
    response.headers["content-type"] = content_type
    response.url = url
    response.encoding = "utf-8"
    for name, value in (cookies or {}).items():
        response.cookies.set(name, value, domain=".allcpp.cn", path="/")
    return response


class FakeSession:
    def __init__(self, responses: list[requests.Response]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.cookies = RequestsCookieJar()
        self.closed = False

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        self.calls.append({"method": method, "url": url, **kwargs})
        if not self._responses:
            raise AssertionError(f"unexpected request: {method} {url}")
        return self._responses.pop(0)

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def fake_session_factory(monkeypatch):
    """Replace ``requests.Session`` inside the client module with a fake."""

    import cpp_ticket.client as client_module

    created: list[FakeSession] = []

    def factory(*_args, **_kwargs):
        session = FakeSession([])
        created.append(session)
        return session

    monkeypatch.setattr(client_module, "Session", factory)
    return created


def ticket_payload() -> dict[str, Any]:
    return {
        "ticketMain": {
            "id": 2033,
            "name": "COMICUP 33 游客票",
            "eventName": "COMICUP 33",
            "eventMainId": 7454,
            "type": 0,
        },
        "ticketTypeList": [
            {
                "id": 6525,
                "ticketName": "DAY1 普通票",
                "ticketPrice": 10800,
                "remainderNum": 4,
                "purchaseNum": 4,
                "lockNum": 0,
                "sellStartTime": 1798020000000,
                "realnameAuth": True,
                "square": "DAY1",
            },
            {
                "id": 6521,
                "ticketName": "DAY1 VIP票",
                "ticketPrice": 18800,
                "remainderNum": 2,
                "purchaseNum": 2,
                "lockNum": 0,
                "sellStartTime": 1798020000000,
                "realnameAuth": True,
                "square": "DAY1",
            },
        ],
    }
