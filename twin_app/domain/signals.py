"""测点配置和观测值分别以节点标识索引，未采集时没有观测记录。"""

from datetime import datetime
from typing import Literal, Self

from pydantic import Field, model_validator

from .ontology import Key, Record


class LatestValue(Record):
    source_id: Key = "manual"
    value: float | int | bool | str | None
    quality: Literal["good", "bad", "stale", "unavailable"] = "good"
    source_at: str | None = None
    collected_at: float


class HistoryPolicy(Record):
    mode: Literal["disabled", "all", "interval", "on_change"] = "all"
    interval_seconds: float | None = Field(default=None, gt=0, strict=True)

    @model_validator(mode="after")
    def check_interval(self) -> Self:
        """只有间隔保存需要正数秒，其他模式不接受残留参数。"""
        if (self.mode == "interval") != (self.interval_seconds is not None):
            raise ValueError("仅间隔保存模式必须指定最小保存间隔")
        return self


class NumberDisplay(Record):
    """仅控制读数展示，科学计数法的位数包含首位有效数字。"""

    mode: Literal["auto", "fixed", "significant", "scientific"] = "auto"
    digits: int | None = Field(default=None, ge=0, le=15, strict=True)

    @model_validator(mode="after")
    def check_digits(self) -> Self:
        if self.mode == "auto":
            if self.digits is not None:
                raise ValueError("自动显示无需指定精度")
        elif self.digits is None or (self.mode != "fixed" and self.digits == 0):
            raise ValueError("固定小数位需指定 0 至 15 位，有效数字需指定 1 至 15 位")
        return self


class SignalConfig(Record):
    display: NumberDisplay | None = None
    history: HistoryPolicy = HistoryPolicy()
    source_id: Key = "manual"
    unit: str = ""
    value_type: Literal["number", "boolean", "string", "waveform"] = "number"

    @model_validator(mode="after")
    def check_display(self) -> Self:
        if self.display is not None and self.value_type != "number":
            raise ValueError("仅数值测点可设置显示精度")
        return self

    def check(self, value: object):
        """验证观测值或告警阈值的类型，波形目录不接受标量输入。"""
        types = {"number": (float, int), "boolean": (bool,), "string": (str,)}
        # bool 是 int 的子类，不能按数值接收。
        if type(value) not in types.get(self.value_type, ()):
            raise ValueError(f"需要 {self.value_type} 类型的数据")

    def check_sample(self, sample: LatestValue):
        """仅当质量异常时允许空读数，其余读数均须符合测点类型。"""
        if sample.value is None and sample.quality != "good":
            return
        self.check(sample.value)


def source_seconds(raw: str | None) -> float | None:
    """只解析有时区的 ISO 时间和十位秒、十三位毫秒，避免猜测本地时区。"""
    if not raw:
        return None
    try:
        if raw.isascii() and raw.isdigit() and len(raw) in (10, 13):
            return int(raw) / (1000 if len(raw) == 13 else 1)
        stamp = datetime.fromisoformat(raw)
        return stamp.timestamp() if stamp.tzinfo else None
    except (ValueError, OverflowError, OSError):
        return None


def is_late(sample: LatestValue, previous: LatestValue | None) -> bool:
    """仅比较同一时间基准。源时间缺失时退回采集时间，相等时按接收顺序。"""
    if previous is None:
        return False
    current = source_seconds(sample.source_at)
    last = source_seconds(previous.source_at)
    if current is not None and last is not None:
        return current < last
    return sample.collected_at < previous.collected_at
