"""独立规则只判断有效观测值，质量、连接与采集故障单独记录。"""

import operator
from typing import Literal

from .ontology import Key, Name, Record
from .signals import SignalConfig


class AlarmRule(Record):
    rule_id: Key
    node_id: Name
    name: Name
    operator: Literal["gt", "gte", "lt", "lte", "eq", "ne"]
    threshold: float | int | bool | str
    enabled: bool = True

    def check(self, config: SignalConfig):
        config.check(self.threshold)
        if config.value_type != "number" and self.operator not in ("eq", "ne"):
            raise ValueError("布尔和文本测点仅支持等于、不等于")

    def matches(self, value):
        compare = {
            "gt": operator.gt, "gte": operator.ge, "lt": operator.lt,
            "lte": operator.le, "eq": operator.eq, "ne": operator.ne,
        }
        return self.enabled and compare[self.operator](value, self.threshold)
