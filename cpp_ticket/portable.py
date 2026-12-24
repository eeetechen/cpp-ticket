"""Export/import helpers for a selected event, ticket and run configuration.

The exported JSON intentionally contains no login cookies or tokens.  It does
contain the selected purchaser IDs, so the file is still personal data and is
written with owner-only permissions on POSIX.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .constants import (
    DEFAULT_DURATION_MINUTES,
    DEFAULT_INTERVAL_MS,
    MAX_DURATION_MINUTES,
    MAX_INTERVAL_MS,
    MIN_INTERVAL_MS,
    TICKET_DETAIL_URL,
)

SCHEMA = "cpp-ticket/config"
VERSION = 1
CN_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
NOTICE = "此配置不包含登录 Cookie/token，但包含购票人 ID；请仅保存在自己的可信设备上。"


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def _clean_ids(values: Any) -> list[int]:
    if not isinstance(values, (list, tuple, set)):
        return []
    result: list[int] = []
    for value in values:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in result:
            result.append(number)
    return result


def build_config(
    *,
    event: dict[str, Any],
    ticket: dict[str, Any],
    quantity: int,
    purchaser_ids: list[Any] | None,
    run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a portable configuration payload from the current UI state."""

    event_id = _int(event.get("id"))
    ticket_id = _int(ticket.get("id"))
    if event_id <= 0:
        raise ValueError("活动信息不完整，无法导出配置")
    if ticket_id <= 0:
        raise ValueError("请先选择票档再导出配置")

    run_data = dict(run or {})
    channel = str(run_data.get("payment_channel") or "wechat")
    if channel not in {"wechat", "alipay"}:
        channel = "wechat"
    interval = max(
        MIN_INTERVAL_MS,
        min(MAX_INTERVAL_MS, _int(run_data.get("interval_ms"), DEFAULT_INTERVAL_MS)),
    )
    duration = max(
        1,
        min(
            MAX_DURATION_MINUTES,
            _int(run_data.get("duration_minutes"), DEFAULT_DURATION_MINUTES),
        ),
    )
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "exported_at": datetime.now(CN_TZ).isoformat(timespec="seconds"),
        "notice": NOTICE,
        "event": {
            "id": event_id,
            "name": str(event.get("name") or ""),
            "date": str(event.get("date") or ""),
            "place": str(event.get("place") or ""),
            "url": TICKET_DETAIL_URL.format(event_id=event_id),
        },
        "selection": {
            "ticket_type_id": ticket_id,
            "ticket_name": str(ticket.get("name") or ""),
            "square": str(ticket.get("square") or ""),
            "price": _int(ticket.get("price")),
            "quantity": max(1, _int(quantity, 1)),
            "realname_auth": _bool(ticket.get("realname_auth")),
            "purchaser_ids": _clean_ids(purchaser_ids),
        },
        "run": {
            "start_time": str(run_data.get("start_time") or "").strip(),
            "interval_ms": interval,
            "duration_minutes": duration,
            "payment_channel": channel,
            "submit_at_start": _bool(run_data.get("submit_at_start", True)),
            "fast_phase_minutes": max(
                0.0,
                min(
                    60.0,
                    float(
                        run_data.get("fast_phase_minutes")
                        if run_data.get("fast_phase_minutes") is not None
                        else 3.0
                    ),
                ),
            ),
            "camping_interval_ms": max(
                500, min(10000, _int(run_data.get("camping_interval_ms"), 1000))
            ),
            "auto_switch_to_camping": _bool(run_data.get("auto_switch_to_camping", True)),
            "jitter_ratio": max(
                0.0,
                min(
                    1.0,
                    float(
                        run_data.get("jitter_ratio")
                        if run_data.get("jitter_ratio") is not None
                        else 0.25
                    ),
                ),
            ),
            "max_tickets": max(0, min(100, _int(run_data.get("max_tickets")))),
            "auto_open_payment": _bool(run_data.get("auto_open_payment", False)),
        },
    }


def validate_config(data: Any) -> dict[str, Any]:
    """Validate an exported payload (also useful for a future import UI)."""

    if not isinstance(data, dict):
        raise ValueError("配置文件不是 JSON 对象")
    if data.get("schema") != SCHEMA:
        raise ValueError("不是 CPP抢票助手的配置文件（schema 不匹配）")
    event = data.get("event")
    selection = data.get("selection")
    if not isinstance(event, dict) or _int(event.get("id")) <= 0:
        raise ValueError("配置缺少有效的活动 ID")
    if not isinstance(selection, dict) or _int(selection.get("ticket_type_id")) <= 0:
        raise ValueError("配置缺少有效的票档 ID")
    run = data.get("run")
    data["run"] = dict(run) if isinstance(run, dict) else {}
    return data


def dump_config(path: str | Path, payload: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    try:
        target.chmod(0o600)
    except OSError:
        pass
    return target


def load_config(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"无法读取配置文件：{exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ValueError("配置文件不是合法的 JSON") from exc
    return validate_config(data)


__all__ = [
    "CN_TZ",
    "NOTICE",
    "SCHEMA",
    "VERSION",
    "build_config",
    "dump_config",
    "load_config",
    "validate_config",
]
