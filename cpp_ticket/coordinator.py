"""Shared coordination for multiple ticket tasks.

The coordinator tracks wins and stops other tasks that target the same
event/day (a conflict group) or when a global ticket cap is reached.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class WinRecord:
    group_key: str
    order_id: int
    count: int
    event_name: str = ""
    ticket_name: str = ""


@dataclass(slots=True)
class TaskCoordinator:
    max_tickets: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _wins: list[WinRecord] = field(default_factory=list)
    _groups: set[str] = field(default_factory=set)

    @property
    def total_tickets(self) -> int:
        with self._lock:
            return sum(win.count for win in self._wins)

    def wins(self) -> list[WinRecord]:
        with self._lock:
            return list(self._wins)

    def group_won(self, group_key: str) -> bool:
        with self._lock:
            return group_key in self._groups

    def stop_reason(self, group_key: str) -> str:
        with self._lock:
            if group_key in self._groups:
                return "同场次其他任务已成功，停止本任务"
            if self.max_tickets > 0 and sum(w.count for w in self._wins) >= self.max_tickets:
                return "已达到总票数上限，停止本任务"
        return ""

    def record_win(
        self,
        group_key: str,
        *,
        order_id: int,
        count: int,
        event_name: str = "",
        ticket_name: str = "",
    ) -> WinRecord:
        record = WinRecord(
            group_key=group_key,
            order_id=int(order_id),
            count=max(0, int(count)),
            event_name=event_name,
            ticket_name=ticket_name,
        )
        with self._lock:
            self._groups.add(group_key)
            self._wins.append(record)
        return record


__all__ = ["TaskCoordinator", "WinRecord"]
