"""告警订阅者。将同一批次的条件交给一次保存，成功后才发布派生事件。"""

from collections.abc import Callable

from ..domain.alerts import AlarmRule, Condition, sample_conditions, storage_condition, upstream_condition
from ..events.bus import EventBus
from ..events.contracts import AlarmChanged, SamplesUpdated, StorageStatusUpdated, UpstreamStatusChanged


class AlertEngine:
    def __init__(
        self,
        context: Callable[[str], tuple[str, tuple[AlarmRule, ...]]],
        save: Callable[[list[Condition]], list[AlarmChanged]],
        bus: EventBus,
    ):
        self._context = context
        self._save = save
        self._bus = bus

    def _apply(self, conditions: list[Condition]):
        if conditions:
            changes = self._save(conditions)
            self._bus.publish(*changes)

    def handle_storage(self, event: StorageStatusUpdated):
        self._apply([storage_condition(event.status["level"])])

    def handle_upstream(self, event: UpstreamStatusChanged):
        self._apply([upstream_condition(event.source_id, event.error)])

    def handle_samples(self, event: SamplesUpdated):
        conditions = []
        for key, sample in event.samples.items():
            if key in event.late:
                continue
            name, rules = self._context(key)
            conditions.extend(sample_conditions(key, name, sample, rules))
        if not conditions:
            return False  # 纯迟到批次没有执行判定。
        self._apply(conditions)
