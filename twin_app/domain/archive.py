"""采集接口的领域输入。外部只能提交值，不得伪造已落盘资源或归档身份。"""

import base64
import binascii
import json
import math
import struct
from hashlib import sha256
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from .core import NodeMap
from .ontology import Key, Name, Record
from .signals import (
    ARRAY_LIMIT, ArchiveId, DType, ObservationFields, ResourceRef, Shape, UTCSeconds, array_size,
)


class ArrayInput(Record):
    """线上的数组为 C 顺序、小端原始字节。不解析任意容器格式或对象。"""

    dtype: DType
    shape: Shape
    data_b64: str = Field(max_length=((ARRAY_LIMIT + 2) // 3) * 4)

    def materialize(self) -> tuple[ResourceRef, bytes]:
        size = array_size(self.dtype, self.shape)
        if len(self.data_b64) != ((size + 2) // 3) * 4:
            raise ValueError("数组字节数不符合元素类型和形状")
        try:
            raw = base64.b64decode(self.data_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("数组需要合法的 Base64 数据") from exc
        if len(raw) != size:
            raise ValueError("数组字节数不符合元素类型和形状")
        if self.dtype == "bool" and any(v > 1 for v in raw):
            raise ValueError("布尔数组仅接受 0 或 1")
        if self.dtype in ("float32", "float64"):
            fmt = "<f" if self.dtype == "float32" else "<d"
            if any(not math.isfinite(v) for v, in struct.iter_unpack(fmt, raw)):
                raise ValueError("数组含非有限数值")
        ref = ResourceRef(resource_id=sha256(raw).hexdigest(), dtype=self.dtype,
                          shape=self.shape, nbytes=size)
        return ref, raw


class SampleInput(ObservationFields):
    value: float | int | bool | str | ArrayInput | None


class ArchiveInput(Record):
    source_id: Key
    started_at: UTCSeconds
    context: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_context(self) -> Self:
        # 上下文仅存标定、时钟等元信息。图像或大数组必须走测点归档。
        raw = json.dumps(self.context, ensure_ascii=False, allow_nan=False)
        if len(raw.encode("utf-8")) > 256 * 1024:
            raise ValueError("会话或采集上下文不能超过 256 KiB")
        return self


class SessionInput(ArchiveInput):
    session_id: ArchiveId
    name: Name
    subject_id: Name | None = None
    description: str = Field(default="", max_length=2000)


class CloseSession(Record):
    ended_at: UTCSeconds
    status: Literal["completed", "interrupted"] = "completed"


class CaptureInput(ArchiveInput):
    """单次提交确认一个完整采集活动，传输请求内的成员仍各有时间、质量与身份。"""

    capture_id: ArchiveId
    session_id: ArchiveId | None = None
    kind: Name
    ended_at: UTCSeconds
    expected: tuple[Name, ...] | None = None
    samples: NodeMap[SampleInput] = Field(min_length=1, max_length=4096)

    @model_validator(mode="after")
    def check_members(self) -> Self:
        if self.ended_at < self.started_at:
            raise ValueError("批次结束时间不能早于开始时间")
        if self.expected is not None and (len(self.expected) != len(self.samples)
                                          or set(self.expected) != self.samples.keys()):
            raise ValueError("提交测点与预期批次成员不一致")
        return self
