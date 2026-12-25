"""流程定义与运行请求。保存草稿允许缺少输入，执行前另行编译并校验端口。"""

import json
import re
from typing import Annotated, Any, Literal, Self

from pydantic import Field, ValidationInfo, field_validator, model_validator

from .ontology import Key, Name, Record, Scalar
from .signals import DataSpec

Version = Annotated[str, Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,47}$")]
Seconds = Annotated[float, Field(ge=0.000001, le=31_536_000)]
PORT_PATH = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})(/[a-zA-Z0-9_/-]+)")


class Algorithm(Record):
    id: Key
    version: Version
    name: Name
    description: str = Field("", max_length=2000)
    endpoint: str = Field(max_length=512)
    inputs: dict[Key, DataSpec] = Field(min_length=1, max_length=128)
    outputs: dict[Key, DataSpec] = Field(min_length=1, max_length=128)
    timeout_s: float = Field(5, ge=0.1, le=30)

    def check_endpoint(self, ports):
        # 注册和每次调用都核对。换库或运维撤销许可后不能继续访问旧端口。
        match = PORT_PATH.fullmatch(self.endpoint)
        if not match or int(match[1]) not in ports:
            raise ValueError("算法地址须为已允许的 http://127.0.0.1:端口/路径，请检查 TWIN_ALGORITHM_PORTS")


class Link(Record):
    node: Key
    port: Key = "value"


class Derive(Record):
    """按列名从训练快照中提取特征。端口未显式映射时优先使用同名列。"""

    model_id: Key
    version: Version
    mapping: dict[Key, Key] = Field(default_factory=dict, max_length=128)
    constants: dict[Key, Scalar] = Field(default_factory=dict, max_length=128)


class Step(Record):
    id: Key
    op: Literal["signal", "property", "constant", "convert", "filter", "formula", "stats",
                "index", "window", "model", "write", "dataset", "action", "preview"]
    name: str = Field("", max_length=120)
    params: dict[str, Any] = Field(default_factory=dict, max_length=32)
    inputs: dict[Key, Link] = Field(default_factory=dict, max_length=256)
    x: float = Field(0, ge=-1000000, le=1000000)
    y: float = Field(0, ge=-1000000, le=1000000)

    @field_validator("params")
    @classmethod
    def canonical_ids(cls, params: dict, info: ValidationInfo):
        # 草稿允许未填完。已提供的标识须与编译、显示和跨图依赖使用同一写法。
        if info.data.get("op") in {"signal", "property", "write"} and isinstance(params.get("node_id"), str):
            return {**params, "node_id": params["node_id"].strip()}
        return params

    @model_validator(mode="after")
    def safe_params(self) -> Self:
        # 未完成连线的草稿也可以保存，禁止将非有限数静默序列化为 null。
        try:
            raw = json.dumps(self.params, ensure_ascii=False, allow_nan=False)
        except (ValueError, TypeError, RecursionError):
            raise ValueError("节点参数应为有限的 JSON 数据") from None
        if len(raw) > 65_536:
            raise ValueError("节点参数过长，数组请通过测点接入")
        return self


class Trigger(Record):
    kind: Literal["manual", "interval", "capture"] = "manual"
    seconds: float | None = Field(None, ge=1, le=86400)
    source_id: Key | None = None
    capture_kind: Name | None = None


class Pipeline(Record):
    id: Key
    version: int = Field(0, ge=0)
    name: Name
    description: str = Field("", max_length=2000)
    nodes: tuple[Step, ...] = Field(default=(), max_length=256)
    trigger: Trigger = Trigger()

    @model_validator(mode="before")
    @classmethod
    def definition_only(cls, value):
        # 列表返回值可以作为下一次保存的请求。发布指针和启停状态始终由服务端控制。
        if isinstance(value, dict):
            meta = {"published_version", "published_trigger", "enabled", "updated_at", "archived"}
            return {k: v for k, v in value.items() if k not in meta}
        return value

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({node.id for node in self.nodes}) != len(self.nodes):
            raise ValueError("流程节点 ID 重复")
        return self


class Options(Record):
    mode: Literal["live", "history", "replay"] = "live"
    version: int | None = Field(None, gt=0)
    session_id: Name | None = None
    capture_id: Name | None = None
    start: float | None = Field(None, ge=-62135596800, lt=253402300800)
    end: float | None = Field(None, ge=-62135596800, lt=253402300800)
    step_s: Seconds | None = None
    anchor: Key | None = None
    fill: Literal["none", "forward"] = "none"
    max_age_s: Seconds | None = None
    missing: Literal["keep", "drop", "fail"] = "keep"

    @model_validator(mode="after")
    def valid_range(self) -> Self:
        if self.mode == "live":
            if self.start is not None or self.end is not None or self.step_s or self.anchor or self.fill != "none":
                raise ValueError("实时运行不接受历史时间范围、重采样或填充")
        else:
            if self.anchor and self.step_s:
                raise ValueError("对齐到指定测点和固定时间网格不能同时使用")
            if self.capture_id:
                raise ValueError("指定单个批次请使用实时模式")
            if self.start is None and self.end is None:
                if not self.session_id:
                    raise ValueError("历史运行请选择时间范围或实验会话")
            elif self.start is None or self.end is None or self.start >= self.end:
                raise ValueError("请指定起止时间，结束时间应晚于开始时间")
            if self.fill == "forward" and self.max_age_s is None:
                raise ValueError("前向填充必须指定最大有效秒数")
        return self


class Source(Record):
    node_id: Name
    aggregation: Literal["last", "mean", "min", "max"] = "last"
    max_age_s: Seconds | None = None
    role: Literal["feature", "label"] = "feature"
    capture_kind: Name | None = None
    independent: bool = False
    same_capture: bool = False

    @model_validator(mode="after")
    def acquisition(self) -> Self:
        if self.same_capture and (self.independent or not self.capture_kind or self.aggregation != "last"):
            raise ValueError("同批对齐需要指定采集类别、取末值，且不能是独立观测")
        if self.independent and (self.capture_kind or self.max_age_s is None):
            raise ValueError("独立观测需要指定最大有效秒数，不可同时指定批次类型")
        return self


class Property(Record):
    node_id: Name
    property_id: Key


class Constant(Record):
    value: bool | float | int | str
    unit: str = Field("", max_length=80)
    data_spec: DataSpec | None = None


class Convert(Record):
    unit: Name


class Filter(Record):
    min: float | None = None
    max: float | None = None


class Formula(Record):
    expression: str = Field(min_length=1, max_length=512)
    unit: str = Field("", max_length=80)


class Stats(Record):
    method: Literal["mean", "min", "max", "sum", "std"]


class Index(Record):
    indices: tuple[Annotated[int, Field(ge=0, strict=True)], ...] = Field(min_length=1, max_length=16)


class Window(Record):
    size: int = Field(ge=1, le=10000, strict=True)
    method: Literal["mean", "min", "max", "sum", "std", "stack"]


class Model(Record):
    model_id: Key
    version: Version


class Write(Record):
    node_id: Name


class Dataset(Record):
    name: Name
    columns: tuple[Key, ...] | None = None


class Action(Record):
    operation: Key
    mode: Literal["review", "automatic"] = "review"


PARAMETERS = {
    "signal": Source, "constant": Constant, "property": Property,
    "convert": Convert, "filter": Filter, "formula": Formula, "stats": Stats,
    "index": Index, "window": Window, "model": Model, "write": Write, "dataset": Dataset,
    "action": Action, "preview": Record,
}
