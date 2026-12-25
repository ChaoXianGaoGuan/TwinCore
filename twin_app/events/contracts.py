"""跨模块共享的事件数据。事件定义不依赖总线、存储或订阅者实现。"""

from collections.abc import Mapping
from dataclasses import dataclass

from ..domain.signals import LatestValue


@dataclass(frozen=True)
class Change:
    revision: int
    kind: str
    events: tuple = ()


@dataclass(frozen=True)
class ModelChanged:
    """低频配置变更，keys 表示受影响的节点或规则标识。"""

    kind: str
    keys: tuple[str, ...]


@dataclass(frozen=True)
class CaptureArchived:
    """仅唤醒调度器。批次的顺序与可见范围仍以提交后的数据库为准。"""

    capture_id: str


@dataclass(frozen=True)
class SamplesUpdated:
    source: str
    samples: Mapping[str, LatestValue]
    late: frozenset[str] = frozenset()
    linked: tuple[tuple[str, LatestValue], ...] = ()


@dataclass(frozen=True)
class StorageStatusUpdated:
    status: Mapping


@dataclass(frozen=True)
class SourceReported:
    """每轮报告更新面板时间，只有状态变化才触发来源告警。"""

    source_id: str
    last_report_at: float
    last_success_at: float | None
    timeout_seconds: float | None
    error: str | None
    timed_out: bool = False


@dataclass(frozen=True)
class UpstreamStatusChanged:
    source_id: str
    error: str | None


@dataclass(frozen=True)
class AlarmChanged:
    kind: str
    alarm_id: int
    topic: str
    message: str


@dataclass(frozen=True)
class SubscriberChanged:
    name: str
    healthy: bool
