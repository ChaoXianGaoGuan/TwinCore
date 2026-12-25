"""调度器只负责触发和游标。运行的实际写入权由服务按发布版本与调度代次核验。"""

import logging
import threading
import time
from dataclasses import dataclass

from ..domain.core import Missing
from ..domain.pipeline import Options
from ..events.contracts import CaptureArchived

log = logging.getLogger(__name__)


@dataclass
class _Schedule:
    version: int
    epoch: int
    cursor: int
    due: float


class Scheduler:
    def __init__(self, service, reads, guard, ready, submit):
        self.service, self.reads = service, reads
        self.guard, self.ready, self.submit = guard, ready, submit
        self._entries = {}
        self._stop = threading.Event()
        self._wake = threading.Event()
        # 同步订阅期间已持有服务锁，不能反向获取执行器锁。通知可合并，批次不可丢。
        service.subscribe(CaptureArchived, "flow-scheduler", lambda event: self.wake())
        self._clock = threading.Thread(target=self._schedule, name="flow-scheduler", daemon=True)
        self._clock.start()

    def wake(self):
        self._wake.set()

    def backlog(self):
        """按需查询游标之后尚未入队的批次。统计期间不阻塞任务完成与下一轮提交。"""
        with self.guard:
            cursors = [(flow, self._entries[flow.id].cursor) for flow in self.service.enabled_flows()
                       if flow.trigger.kind == "capture" and flow.id in self._entries]
        result = []
        for flow, cursor in cursors:
            trigger = flow.trigger
            count, more, first = self.reads.capture_backlog(cursor, trigger.source_id, trigger.capture_kind)
            result.append(dict(pipeline_id=flow.id, name=flow.name, version=flow.version, pending=count,
                               more=more, oldest_s=max(0, time.time() - first) if first is not None else None))
        return result

    def close(self):
        self._stop.set()
        self.wake()
        self._clock.join()

    def enable(self, key, version, enabled):
        with self.guard:
            flow, cursor, epoch = self.service.enable_flow(key, version, enabled)
            previous = self._entries.get(key)
            if not enabled:
                self._entries.pop(key, None)
            elif not previous or previous.epoch != epoch:
                self._entries[key] = _Schedule(version, epoch, cursor, time.monotonic())
            self.wake()
            return flow

    def _schedule(self):
        while not self._stop.is_set():
            # 采集和任务完成时立即唤醒。定时检查也处理重新发布与空闲后的新周期。
            self._wake.wait(0.25)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                with self.guard:
                    if self._entries:
                        self._poll()
            except Exception:
                log.exception("检查流程调度失败")

    def _poll(self):
        active = {flow.id: flow for flow in self.service.enabled_flows()}
        for key in list(self._entries):
            entry, flow = self._entries[key], active.get(key)
            if not flow or flow.version != entry.version:
                del self._entries[key]
                continue
            if not self.ready(key):
                continue
            try:
                if self._tick(flow, entry):
                    # 提交者排到下轮末尾，避免队满时固定由首个流程占据空位。
                    self._entries[key] = self._entries.pop(key)
            except (ValueError, Missing):
                log.exception("流程依赖已改变，暂停 %s", key)
                self.service.enable_flow(key, flow.version, False)
                self._entries.pop(key, None)

    def _tick(self, flow, entry):
        trigger = flow.trigger
        if trigger.kind == "capture":
            event = self.reads.next_capture(entry.cursor, trigger.source_id, trigger.capture_kind)
            if event is None:
                return False
            cursor, ref = event
            self.submit(flow.id, Options(version=entry.version, capture_id=ref), trigger=trigger.kind)
            entry.cursor = cursor
        elif time.monotonic() >= entry.due:
            self.submit(flow.id, Options(version=entry.version), trigger=trigger.kind)
            entry.due = time.monotonic() + trigger.seconds
        else:
            return False
        return True
