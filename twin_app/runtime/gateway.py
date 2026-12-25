"""把同一轮派生事件合并成一帧，浏览器只需按版本检测缺口。"""

import asyncio
from dataclasses import asdict

from ..events.contracts import (
    AlarmChanged, Change, ModelChanged, SamplesUpdated, StorageStatusUpdated,
    SourceReported, SubscriberChanged, UpstreamStatusChanged,
)


def encode_change(change: Change, subscribers: dict):
    """只发送本轮变化。低频的结构编辑由浏览器重新加载完整模型。"""
    messages = []
    for event in change.events:
        if isinstance(event, SamplesUpdated):
            samples = {k: v.model_dump() for k, v in event.samples.items() if k not in event.late}
            samples.update((k, v.model_dump()) for k, v in event.linked)
            messages.append(dict(type="samples_updated", source=event.source,
                                 samples=samples, late=sorted(event.late)))
        elif isinstance(event, StorageStatusUpdated):
            messages.append(dict(type="storage_status", storage=dict(event.status)))
        elif isinstance(event, SourceReported):
            messages.append(dict(type="source_report", source=asdict(event)))
        elif isinstance(event, UpstreamStatusChanged):
            messages.append(dict(type="upstream_status", source_id=event.source_id, error=event.error))
        elif isinstance(event, AlarmChanged):
            messages.append(dict(type=event.kind, alarm_id=event.alarm_id,
                                 topic=event.topic, message=event.message))
        elif isinstance(event, SubscriberChanged):
            messages.append(dict(type="subscriber_recovered" if event.healthy else "subscriber_failed",
                                 name=event.name))
        elif isinstance(event, ModelChanged):
            messages.append(dict(type=event.kind + "_changed", keys=event.keys))
    return dict(revision=change.revision, kind=change.kind, events=messages, subscribers=subscribers)


class LiveGateway:
    def __init__(self):
        """每个应用独享一组本地连接，队列只在事件循环线程操作。"""
        self.loop = asyncio.get_running_loop()
        self.listeners = set()

    def enqueue(self, change: Change, subscribers: dict):
        """从业务线程安排投递，序列化和网络等待均在服务锁外。"""
        self.loop.call_soon_threadsafe(self._deliver, change, subscribers)

    def _deliver(self, change, subscribers):
        """慢客户端积压时丢弃待发帧，明确要求重新同步快照。"""
        if not self.listeners:
            return
        frame = encode_change(change, subscribers)
        for queue in self.listeners:
            if queue.full():
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(dict(kind="resync", revision=change.revision))
            else:
                queue.put_nowait(frame)
