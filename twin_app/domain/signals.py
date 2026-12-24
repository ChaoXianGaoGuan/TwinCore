"""测点配置和观测值分别以节点标识索引，未采集时没有观测记录。"""

from typing import Literal, Self

from pydantic import Field, model_validator

from .ontology import Key, Name, Record


class LatestValue(Record):
    source_id: Key = "manual"
    value: float | int | bool | str | None
    quality: Literal["good", "bad", "stale", "unavailable"] = "good"
    # API 只接收 UTC Unix 秒。上游格式与时间可信度由连接器负责。
    source_at: float | None = Field(None, strict=True, ge=-62135596800, lt=253402300800)
    collected_at: float = Field(strict=True, ge=-62135596800, lt=253402300800)
    observation_id: Name | None = None

    def repeats(self, previous: "LatestValue") -> bool:
        """连续相同异常属于同一段。正常值仅按来源明确提供的观测标识判重。"""
        return (self.source_id == previous.source_id and self.quality == previous.quality
                and (self.quality != "good" or
                     (self.observation_id is not None and self.observation_id == previous.observation_id)))

    @property
    def observed_at(self) -> float:
        """缺少测量时间才退回采集时间，Unix 零点也是合法值。"""
        return self.source_at if self.source_at is not None else self.collected_at

    @property
    def timeline_at(self) -> float:
        """质量异常是采集时发现的状态，缓存值的旧时间不能把断点移回过去。"""
        return self.observed_at if self.quality == "good" else self.collected_at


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


def is_late(sample: LatestValue, previous: LatestValue | None) -> bool:
    """同一来源在时间轴上向前推进，切换来源后重新建立基准。"""
    return (previous is not None and sample.source_id == previous.source_id
            and sample.timeline_at < previous.timeline_at)
