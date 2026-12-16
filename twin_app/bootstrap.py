"""单进程应用的装配入口。业务服务无需了解具体有哪些消费者。"""

from .alerts import AlertEngine
from .events import Change, EventBus, SamplesUpdated, StorageStatusUpdated, UpstreamStatusChanged
from .ontology import TwinSchema
from .service import TwinService
from .store import TwinStore


def build_service(store: TwinStore, default: TwinSchema, gateway=None) -> TwinService:
    """为每次启动创建独立总线，按序注册本地消费者和可选的界面网关。"""
    bus = EventBus()
    service = TwinService(store, default, bus)
    engine = AlertEngine(service.observation_context, store.save_conditions, bus)
    bus.subscribe(SamplesUpdated, "history", store.save_samples)
    bus.subscribe(SamplesUpdated, "alerts", engine.handle_samples)
    bus.subscribe(StorageStatusUpdated, "disk_alerts", engine.handle_storage)
    bus.subscribe(UpstreamStatusChanged, "upstream_alerts", engine.handle_upstream)
    if gateway:
        bus.subscribe(Change, "websocket", lambda event: gateway.enqueue(event, bus.health()))
    return service
