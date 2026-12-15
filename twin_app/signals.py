"""测点配置和观测值分别以节点标识索引，未采集时没有观测记录。"""

from typing import Literal

from .ontology import Record


class LatestValue(Record):
    value: float | int | bool | str | None
    quality: Literal["good", "bad", "stale", "unavailable"] = "good"
    source_at: str | None = None
    collected_at: float


class SignalConfig(Record):
    unit: str = ""
    value_type: Literal["number", "boolean", "string", "waveform"] = "number"

    def check(self, value: object):
        types = {"number": (float, int), "boolean": (bool,), "string": (str,)}
        # bool 是 int 的子类，不能按数值接收。
        if type(value) not in types.get(self.value_type, ()):
            raise ValueError(f"需要 {self.value_type} 类型的数据")

    def check_sample(self, sample: LatestValue):
        if sample.value is None and sample.quality != "good":
            return
        self.check(sample.value)
