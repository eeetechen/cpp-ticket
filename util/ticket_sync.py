"""跨任务抢票结果同步（独立小模块,仅用标准库）。

多个抢票任务进程通过共享文件 `btb_wins.json` 同步「今天已抢到几张」
以及「同场次(冲突组)是否已有人抢到」,用于实现:
  - 全局抢票总数上限
  - 同场次互斥(同场次任一档位抢到后,其他档位任务自动退出)

文件按天过滤:只统计「今天」的记录,跨天自动归零,无需手动清理。
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

# 状态文件放在项目根目录(btb_logs 同级)
_STATE_PATH = Path(__file__).resolve().parents[1] / "btb_wins.json"


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def load_wins_today() -> list[dict]:
    """读取今天已抢到的记录列表(其他日期的自动忽略)。"""
    try:
        data = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    wins = data.get("wins", []) if isinstance(data, dict) else []
    return [w for w in wins if isinstance(w, dict) and w.get("won_date") == _today()]


def record_win(record: dict) -> dict:
    """追加一条今天的抢到记录(原子写入,减少并发损坏风险)。"""
    entry = dict(record)
    entry["won_date"] = _today()
    entry["won_at"] = datetime.now().strftime("%H:%M:%S")
    try:
        data = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    wins = data.get("wins", [])
    wins.append(entry)
    data["wins"] = wins
    fd, tmp_path = tempfile.mkstemp(dir=str(_STATE_PATH.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(tmp_path, _STATE_PATH)
    return entry


def conflict_group_key(project_id, sale_start: str | None) -> str:
    """冲突组 = 同项目 + 同一场次(开售时间的日期+时间都相同)。

    例:同项目下「11-27 18:00」与「11-27 14:00」是两个不同场次,互不冲突;
    而同一场次的内场/看台/普通/快速票共享一个组,任一抢到即整组锁定。
    """
    session_key = (sale_start or "").strip()[:16] or "unknown"
    return f"{project_id}:{session_key}"
