"""进程内同步发布订阅。TwinService 持锁分发，处理器不得执行网络 I/O 或回写服务。"""

import logging
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import TypeVar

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
class SamplesUpdated:
    source: str
    samples: Mapping[str, LatestValue]
    late: frozenset[str] = frozenset()


@dataclass(frozen=True)
class StorageStatusUpdated:
    status: Mapping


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


@dataclass
class SubscriberStatus:
    healthy: bool | None = None
    last_success: float | None = None
    last_failure: float | None = None
    last_error: str | None = None
    failure_count: int = 0
    failed_samples: int = 0


Event = TypeVar("Event")


class EventBus:
    """按注册顺序逐个调用；每个订阅独立计数，后续成功不抹去失败记录。"""

    def __init__(self):
        """分别建立按事件类型分组的处理器列表和按订阅名称查询的健康记录。"""
        self._pending = deque()
        self._running = False
        self._handlers = {}
        self._status = {}

    def subscribe(self, event_type: type[Event], name: str, handler: Callable[[Event], None]):
        """为指定事件类型注册处理器，订阅名称在总线内必须唯一。"""
        if name in self._status:
            raise ValueError(f"订阅名称重复：{name}")
        self._handlers.setdefault(event_type, []).append((name, handler))
        self._status[name] = SubscriberStatus()

    def publish(self, *events) -> tuple:
        """派生事件排在当前批次之后。最外层调用返回本轮事件，供网关合并推送。"""
        self._pending.extend(events)
        if self._running:
            return ()
        self._running = True
        delivered = []
        try:
            while self._pending:
                event = self._pending.popleft()
                delivered.append(event)
                self._deliver(event)
            return tuple(delivered)
        finally:
            self._pending.clear()
            self._running = False

    def _deliver(self, event):
        """按注册顺序同步调用处理器并记录结果，单个失败不阻断后续订阅者。"""
        for name, handler in self._handlers.get(type(event), ()):
            status = self._status[name]
            previous = status.healthy
            try:
                handler(event)
            except Exception as exc:
                status.healthy = False
                status.failure_count += 1
                status.last_failure = time.time()
                # 对外只暴露异常类别和 SQLite 错误码，异常原文可能包含敏感信息。
                status.last_error = getattr(exc, "sqlite_errorname", None) or type(exc).__name__
                if isinstance(event, SamplesUpdated):
                    status.failed_samples += len(event.samples)
                logging.exception("订阅者 %s 处理 %s 失败", name, type(event).__name__)
            else:
                status.healthy = True
                status.last_success = time.time()

            # 诊断处理器自身失败只记账，防止健康事件无限递归。
            if not isinstance(event, SubscriberChanged) and (
                (previous is False) != (status.healthy is False)
            ):
                self._pending.append(SubscriberChanged(name, status.healthy))

    def health(self):
        """返回各订阅者的状态副本，累计失败次数仅覆盖本次运行。"""
        return {name: asdict(status) for name, status in self._status.items()}
