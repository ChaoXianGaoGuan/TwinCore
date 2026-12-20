"""独立规则只判断有效观测值，质量、连接与采集故障单独记录。"""

import operator
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from ..events.bus import EventBus, SamplesUpdated, StorageStatusUpdated, UpstreamStatusChanged
from .ontology import Key, Name, Record
from .signals import LatestValue, SignalConfig

if TYPE_CHECKING:
    from .state import State


class AlarmRule(Record):
    rule_id: Key
    node_id: Name
    name: Name
    operator: Literal["gt", "gte", "lt", "lte", "eq", "ne"]
    threshold: float | int | bool | str
    enabled: bool = True

    def check(self, config: SignalConfig):
        """检查阈值类型和比较方式是否适用于目标测点。"""
        config.check(self.threshold)
        if config.value_type != "number" and self.operator not in ("eq", "ne"):
            raise ValueError("布尔和文本测点仅支持等于、不等于")

    def matches(self, value):
        """用已校验的读数判断规则是否命中，停用的规则始终返回 False。"""
        compare = {
            "gt": operator.gt, "gte": operator.ge, "lt": operator.lt,
            "lte": operator.le, "eq": operator.eq, "ne": operator.ne,
        }
        return self.enabled and compare[self.operator](value, self.threshold)


@dataclass(frozen=True)
class Condition:
    topic: str
    message: str | None
    rule: AlarmRule | None = None
    sample: LatestValue | None = None


def connection_issue(state: "State", key: str) -> str | None:
    """连接状态与结构一起提交，删除时关闭已有事件。"""
    node = state.core.nodes.get(key)
    if node and key in state.connections and state.connections[key].online is False:
        return f"{node.name} 离线"
    return None


class AlertEngine:
    def __init__(self, context: Callable, save: Callable, bus: EventBus):
        """接收当前状态的读取函数和告警保存函数，避免引擎依赖具体数据库。"""
        self._context = context
        self._save = save
        self._bus = bus

    def _apply(self, conditions: list[Condition]):
        """事务成功后才发布真实告警变化，持续命中不会重复产生新告警。"""
        if conditions:
            self._bus.publish(*self._save(conditions))

    def handle_storage(self, event: StorageStatusUpdated):
        """将空间分级和探测故障合并到一个可恢复的系统告警。"""
        message = {
            "notice": "磁盘剩余空间偏低", "warning": "磁盘空间不足",
            "critical": "磁盘空间严重不足", "unknown": "无法检查磁盘空间",
        }.get(event.status["level"])
        self._apply([Condition("system/storage", message)])

    def handle_upstream(self, event: UpstreamStatusChanged):
        """上游恢复时关闭原故障，连接失败时只维持一条活动记录。"""
        message = f"{event.source_id} · {event.error}" if event.error else None
        self._apply([Condition("source/" + event.source_id, message)])

    def handle_samples(self, event: SamplesUpdated):
        """评估整批读数的质量和阈值条件，再一次性保存告警变化。"""
        conditions = []
        for key, sample in event.samples.items():
            if key in event.late:
                continue
            name, rules = self._context(key)
            good = sample.quality == "good"
            message = None if good else f"{name} 数据异常 · {sample.quality}"
            conditions.append(Condition("value/" + key, message, sample=sample))
            if not good:
                # 异常质量不能证明原有越限已恢复。
                continue
            for rule in rules:
                rid = rule.rule_id
                hit = rule.matches(sample.value)
                message = f"{name} {rule.name}" if hit else None
                conditions.append(Condition("rule/" + rid, message, rule if hit else None, sample))
        self._apply(conditions)
