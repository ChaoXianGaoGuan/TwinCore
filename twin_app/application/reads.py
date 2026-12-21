"""HTTP 持久化查询所需的只读接口，具体连接和锁由装配入口选择。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


class MonitorReader(Protocol):
    def history(self, key: str, start: float, end: float, limit: int) -> dict: ...

    def alerts(self, start: float | None = None, end: float | None = None) -> dict: ...


class HistoryReader(Protocol):
    def trends(self, node_ids: list[str], start: float, end: float) -> dict: ...

    def records(self, node_id: str, start: float, end: float, limit: int, cursor: str | None) -> dict: ...


class AlarmReader(Protocol):
    def detail(self, alert_id: int) -> dict | None: ...

    def page(self, start: float | None, end: float | None, active: bool | None,
             acknowledged: bool | None, node_id: str | None, rule_id: str | None,
             limit: int, cursor: str | None) -> dict: ...


@dataclass(frozen=True)
class ReadQueries:
    history: HistoryReader
    monitor: MonitorReader
    alarms: AlarmReader
    recent_history: Callable[[str, int], list]
    recent_incidents: Callable[[], list]
