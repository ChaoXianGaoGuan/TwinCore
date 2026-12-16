"""层级模板。元组顺序是层级关系的唯一来源，标识用于关联实例，名称可修改。"""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Key = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")]
Capability = Literal["timeseries_signal", "connection_status", "run_operation"]


class Record(BaseModel):
    """公共边界拒绝未知字段，防止来源等内部字段被普通请求覆盖。"""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class EntityType(Record):
    type_id: Key
    name: Name
    capabilities: tuple[Capability, ...] = ()


class TwinSchema(Record):
    name: Name
    levels: tuple[EntityType, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_linear_schema(self) -> Self:
        """拒绝重复的层级标识和同一层级内重复声明的能力。"""
        if len({level.type_id for level in self.levels}) != len(self.levels):
            raise ValueError("层级标识不能重复")
        for level in self.levels:
            if len(set(level.capabilities)) != len(level.capabilities):
                raise ValueError("同一层级的能力不能重复")
        return self

    def level(self, key: str) -> EntityType:
        """按层级标识查找定义，未知标识会导致校验失败。"""
        for level in self.levels:
            if level.type_id == key:
                return level
        raise ValueError(f"未知层级 {key}")

    def parent(self, key: str) -> str | None:
        """返回模板中上一层的类型标识，根层级返回 None。"""
        index = self.levels.index(self.level(key))
        return self.levels[index - 1].type_id if index else None
