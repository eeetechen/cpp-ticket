from __future__ import annotations

from cpp_ticket.models import OrderReceipt, RunResult, TicketType


def test_ui_module_imports_and_renders_idle_status():
    from app_cmd import ticker

    assert "尚未开始" in ticker._status_html("idle", None)
    assert "下单成功" in ticker._status_html(
        "success", RunResult(success=True, state="success", message="ok")
    )
    assert "不会自动破解" in ticker._result_html(
        RunResult(success=False, state="blocked", message="请完成人机校验")
    )


def test_ui_result_contains_order_and_qr_hint():
    from app_cmd import ticker

    result = RunResult(
        success=True,
        state="success",
        message="下单成功",
        order=OrderReceipt(channel="wechat", order_id=123, order_code="weixin://x"),
    )
    html = ticker._result_html(result)
    assert "123" in html
    assert "微信" in html
    assert "我的票单" in html


def test_ticket_note_contains_realname_hint():
    from app_cmd import ticker

    ticket = TicketType.from_api(
        {
            "id": 1,
            "ticketName": "DAY1 普通票",
            "ticketPrice": 10800,
            "remainderNum": 4,
            "purchaseNum": 4,
            "realnameAuth": True,
        }
    )
    note = ticker._ticket_note(ticker._ticket_state(ticket))
    assert "DAY1 普通票" in note
    assert "需要实名购票人" in note
    assert "18.00" in note or "108.00" in note


def test_export_config_callback_writes_json(tmp_path, monkeypatch):
    from app_cmd import ticker
    from cpp_ticket.store import CredentialStore

    monkeypatch.setattr(ticker, "STORE", CredentialStore(tmp_path))
    state = {
        "6525": {
            "id": 6525,
            "name": "DAY1 普通票",
            "square": "DAY1",
            "price": 10800,
            "realname_auth": True,
        },
        "__event__": {
            "id": 7454,
            "name": "COMICUP 33",
            "date": "2026-12-26 ~ 2026-12-27",
            "place": "上海 · 青浦 · 国家会展中心",
        },
    }
    update, feedback = ticker._export_config(
        "7454",
        "6525",
        1,
        ["11"],
        "2026-12-23 18:00:00",
        800,
        20,
        "wechat",
        True,
        state,
    )
    assert "已导出" in feedback
    assert "不包含 Cookie/token" in feedback
    files = list((tmp_path / "exports").glob("cpp-config-7454-6525-*.json"))
    assert len(files) == 1
    assert update["value"] == str(files[0])
