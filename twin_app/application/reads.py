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


class ArchiveReader(Protocol):
    def get_session(self, key: str) -> dict: ...

    def list_sessions(self, *, source_id=None, limit=50, offset=0) -> dict: ...

    def get_capture(self, key: str) -> dict: ...

    def capture_timing(self, keys: set[str]): ...

    def list_captures(self, *, session_id=None, source_id=None, kind=None, limit=50, offset=0) -> dict: ...

    def resource_bytes(self, uid: str) -> bytes: ...


class FlowReader(Protocol):
    def upper(self) -> tuple[int, int]: ...

    def next_capture(self, after, source, kind) -> tuple[int, str] | None: ...

    def capture_backlog(self, after, source, kind) -> tuple[int, bool, float | None]: ...

    def session_bounds(self, session_id, upper, *, replay): ...

    def derivation(self, node, run_id) -> dict | None: ...

    def series(self, node, start, end, upper, *, session_id=None, kind=None, replay=False,
               recent=None, independent=False, available_by=None, measured_from=None, derived=False,
               reverse=False, archive_only=False): ...


@dataclass(frozen=True)
class ReadQueries:
    flow: FlowReader
    archive: ArchiveReader
    history: HistoryReader
    monitor: MonitorReader
    alarms: AlarmReader
    recent_history: Callable[[str, int], list]
    recent_incidents: Callable[[], list]
