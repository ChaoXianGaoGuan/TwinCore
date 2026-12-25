"""单进程应用的装配入口。业务服务无需了解具体有哪些消费者。"""

import threading
from dataclasses import dataclass
from functools import partial

from .application.reads import ReadQueries
from .queries.alarms import AlarmQueries
from .queries.archive import ArchiveQueries
from .queries.flow import FlowQueries
from .queries.history import HistoryQueries
from .queries.monitor import MonitorQueries
from .runtime.alerts import AlertEngine
from .events.bus import EventBus
from .events.contracts import (
    Change, ModelChanged, SamplesUpdated, StorageStatusUpdated, UpstreamStatusChanged,
)
from .runtime.history import HistoryRecorder
from .domain.ontology import TwinSchema
from .application.service import TwinService
from .persistence.store import TwinStore


@dataclass(frozen=True)
class Runtime:
    service: TwinService
    reads: ReadQueries


def build_runtime(store: TwinStore, default: TwinSchema, gateway=None, *, diagnostics=None, operations=None) -> Runtime:
    """为每次启动创建独立总线，按序注册本地消费者和可选的界面网关。"""
    bus = EventBus(diagnostics)
    lock = threading.RLock()
    service = TwinService(store, default, bus, lock=lock, operations=operations)
    reads = ReadQueries(
        flow=FlowQueries(store.path, store.db, lock),
        archive=ArchiveQueries(store.path, store.db, lock, store.archive.root),
        history=HistoryQueries(store.path, store.db, lock),
        monitor=MonitorQueries(store.path, store.db, lock),
        alarms=AlarmQueries(store.path, store.db, lock),
        # 旧接口依赖写连接和服务锁，不能用按采集时间排序的区间查询代替。
        recent_history=partial(service.history, include_late=True),
        recent_incidents=service.incidents,
    )
    engine = AlertEngine(service.observation_context, store.save_conditions, bus)
    recorder = HistoryRecorder(service.history_policy, store.latest, store.save_samples, store.has_observation,
                               store.sample_snapshot)
    bus.subscribe(SamplesUpdated, "history", recorder.handle_samples)
    bus.subscribe(ModelChanged, "history_cache", recorder.handle_model)

    def evaluated(event: SamplesUpdated, success: bool):
        # 质量异常只能判定质量条件，原越限规则仍需下一条有效读数。
        return (key for key, sample in event.samples.items()
                if key not in event.late and (not success or sample.quality == "good"))

    bus.subscribe(SamplesUpdated, "alerts", engine.handle_samples, affected=evaluated)
    bus.subscribe(StorageStatusUpdated, "disk_alerts", engine.handle_storage)
    bus.subscribe(UpstreamStatusChanged, "upstream_alerts", engine.handle_upstream,
                  affected=lambda event, success: (event.source_id,))
    if gateway:
        bus.subscribe(Change, "websocket", lambda event: gateway.enqueue(event, bus.health()))
    return Runtime(service, reads)


def build_service(store: TwinStore, default: TwinSchema, gateway=None) -> TwinService:
    """保留脚本和测试使用的服务工厂。"""
    return build_runtime(store, default, gateway).service
