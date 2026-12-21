"""独立规则只判断有效观测值，质量、连接与采集故障单独记录。"""

import operator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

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


def storage_condition(level: str) -> Condition:
    """空间分级和探测故障共用一个可恢复的系统告警。"""
    message = {
        "notice": "磁盘剩余空间偏低", "warning": "磁盘空间不足",
        "critical": "磁盘空间严重不足", "unknown": "无法检查磁盘空间",
    }.get(level)
    return Condition("system/storage", message)


def upstream_condition(source_id: str, error: str | None) -> Condition:
    message = f"{source_id} · {error}" if error else None
    return Condition("source/" + source_id, message)


def sample_conditions(key: str, name: str, sample: LatestValue, rules: tuple[AlarmRule, ...]) -> list[Condition]:
    """质量异常时只更新质量告警，不能据此解除已有的越限告警。"""
    good = sample.quality == "good"
    message = None if good else f"{name} 数据异常 · {sample.quality}"
    conditions = [Condition("value/" + key, message, sample=sample)]
    if good:
        for rule in rules:
            hit = rule.matches(sample.value)
            message = f"{name} {rule.name}" if hit else None
            conditions.append(Condition("rule/" + rule.rule_id, message, rule if hit else None, sample))
    return conditions
