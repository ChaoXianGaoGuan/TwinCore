"""测点配置和观测值分别以节点标识索引，未采集时没有观测记录。"""

from math import prod
from sys import float_info
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .ontology import Key, Name, Record


DType = Literal["uint8", "uint16", "int32", "float32", "float64", "bool", "string"]
Origin = Literal["instrument", "readback", "statistic", "calibration", "estimate", "truth", "manual"]
ARRAY_LIMIT = 16 * 1024 * 1024
Shape = Annotated[tuple[Annotated[int, Field(strict=True, gt=0)], ...], Field(max_length=8)]
UTCSeconds = Annotated[float, Field(strict=True, ge=-62135596800, lt=253402300800)]
ArchiveId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}$")]


def default_origin(source_id: str) -> Origin:
    """旧配置、旧观测没有产生方式字段，按各自当时的来源补全。"""
    return {"manual": "manual", "pipeline": "estimate"}.get(source_id, "instrument")


def array_size(dtype: DType, shape: tuple[int, ...]) -> int:
    """数组仅接受定长数值或布尔元素，按单次观测而非时间窗口计算大小。"""
    if not shape or dtype == "string":
        raise ValueError("数组需要非空形状和定长数值或布尔元素")
    widths = {"uint8": 1, "uint16": 2, "int32": 4, "float32": 4, "float64": 8, "bool": 1}
    size = prod(shape) * widths[dtype]
    if size > ARRAY_LIMIT:
        raise ValueError("单个数组不能超过 16 MiB")
    return size


class DataSpec(Record):
    """单次观测或计算端口的值定义。坐标和标定版本由实验上下文保存。"""

    dtype: DType
    shape: Shape = ()
    unit: str = ""
    semantic: Name | None = None
    dimensions: tuple[Name, ...] = ()

    @model_validator(mode="after")
    def validate_shape(self) -> Self:
        if self.shape:
            array_size(self.dtype, self.shape)
        if self.dimensions and (len(self.dimensions) != len(self.shape)
                                or len(set(self.dimensions)) != len(self.dimensions)):
            raise ValueError("维度名称应与形状逐轴对应且不重复")
        return self

    @property
    def value_type(self) -> str:
        if self.shape:
            return "array"
        return {"bool": "boolean", "string": "string"}.get(self.dtype, "number")

    def check_scalar(self, value: object):
        # bool 是 int 的子类，不能按数值接收。明确的整数类型不接受小数。
        if self.dtype in ("uint8", "uint16", "int32"):
            bounds = {"uint8": (0, 255), "uint16": (0, 65535), "int32": (-2**31, 2**31 - 1)}
            low, high = bounds[self.dtype]
            if type(value) != int or not low <= value <= high:
                raise ValueError(f"需要 {self.dtype} 范围内的整数")
            return
        types = {"number": (float, int), "boolean": (bool,), "string": (str,)}
        if type(value) not in types.get(self.value_type, ()):
            raise ValueError(f"需要 {self.value_type} 类型的数据")
        if self.dtype in ("float32", "float64"):
            # 先按范围比较。超大 JSON 整数强制转 float 会抛溢出异常。
            limit = 3.4028234663852886e38 if self.dtype == "float32" else float_info.max
            if not -limit <= value <= limit:
                raise ValueError(f"数值超出 {self.dtype} 范围")


class ResourceRef(Record):
    """仅由服务为已校验的二进制内容生成。快照与推送不携带原图。"""

    resource_id: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    dtype: DType
    shape: Shape
    nbytes: int = Field(strict=True)

    @model_validator(mode="after")
    def check_size(self) -> Self:
        if self.nbytes != array_size(self.dtype, self.shape):
            raise ValueError("数组字节数不符合元素类型和形状")
        return self


class ObservationFields(Record):
    source_id: Key = "manual"
    quality: Literal["good", "bad", "stale", "unavailable"] = "good"
    # API 只接收 UTC Unix 秒。上游格式与时间可信度由连接器负责。
    source_at: UTCSeconds | None = None
    collected_at: UTCSeconds
    observation_id: Name | None = None


class LatestValue(ObservationFields):
    value: float | int | bool | str | ResourceRef | None
    capture_id: ArchiveId | None = None
    origin: Origin = "manual"

    @model_validator(mode="after")
    def infer_legacy_origin(self) -> Self:
        if "origin" not in self.model_fields_set:
            object.__setattr__(self, "origin", default_origin(self.source_id))
        return self

    def repeats(self, previous: "LatestValue") -> bool:
        """连续相同异常属于同一段。正常值仅按来源明确提供的观测标识判重。"""
        return (self.source_id == previous.source_id and self.quality == previous.quality
                and (self.quality != "good" or
                     (self.observation_id is not None and self.observation_id == previous.observation_id)))

    def same_measurement(self, previous: "LatestValue") -> bool:
        """同一正常观测可反复轮询。采集时间可变，读数和源测量时间必须稳定。"""
        return (self.source_at == previous.source_at and self.value == previous.value
                and isinstance(self.value, bool) == isinstance(previous.value, bool))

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
    value_type: Literal["number", "boolean", "string", "waveform", "array"] = "number"
    data_spec: DataSpec | None = None
    origin: Origin | None = None

    @model_validator(mode="after")
    def normalize(self) -> Self:
        # 旧库只声明 value_type / unit。保留兼容投影，冲突时拒绝两份定义。
        spec = self.data_spec
        if spec:
            if spec.value_type != self.value_type or (self.unit and spec.unit and self.unit != spec.unit):
                raise ValueError("value_type 或 unit 与 data_spec 不一致")
            if not spec.unit and self.unit:
                spec = spec.model_copy(update={"unit": self.unit})
            object.__setattr__(self, "unit", spec.unit)
        elif self.value_type == "array":
            raise ValueError("数组测点必须声明 data_spec 和形状")
        elif self.value_type != "waveform":
            dtype = {"number": "float64", "boolean": "bool", "string": "string"}[self.value_type]
            spec = DataSpec(dtype=dtype, unit=self.unit)
        object.__setattr__(self, "data_spec", spec)
        if self.origin is None:
            object.__setattr__(self, "origin", default_origin(self.source_id))
        if self.source_id == "pipeline" and self.origin in ("instrument", "readback", "manual"):
            raise ValueError("计算测点不能标记为仪器、设备回读或人工输入")
        if self.display is not None and self.value_type != "number":
            raise ValueError("仅数值测点可设置显示精度")
        return self

    @property
    def spec(self) -> DataSpec:
        if self.data_spec is None:
            raise ValueError("波形目录不接受观测，请使用有明确形状的数组测点")
        return self.data_spec

    def check(self, value: object):
        """验证观测值或告警阈值。数组没有隐式标量比较语义。"""
        if self.value_type == "array":
            if not isinstance(value, ResourceRef) or (value.dtype, value.shape) != (self.spec.dtype, self.spec.shape):
                raise ValueError("数组类型或形状不匹配，数组测点不接受标量阈值")
            return
        self.spec.check_scalar(value)

    def check_sample(self, sample: LatestValue):
        """仅当质量异常时允许空读数，其余读数均须符合测点类型。"""
        if sample.value is None and sample.quality != "good":
            return
        self.check(sample.value)


def is_late(sample: LatestValue, previous: LatestValue | None) -> bool:
    """同一来源在时间轴上向前推进，切换来源后重新建立基准。"""
    return (previous is not None and sample.source_id == previous.source_id
            and sample.timeline_at < previous.timeline_at)
