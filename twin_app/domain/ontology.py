"""实体类型、局部属性和关系定义。类型顺序只用于展示。"""

from datetime import date
from math import isfinite
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Key = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")]
Policy = Literal["disabled", "optional", "required"]
Scalar = str | int | float | bool


class Record(BaseModel):
    """拒绝未知字段，配置以不可变记录在候选状态之间共享。"""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class Policies(Record):
    timeseries_signal: Policy = "disabled"
    connection_status: Policy = "disabled"


class PropertyDefinition(Record):
    property_id: Key
    name: Name
    value_type: Literal["text", "number", "boolean", "date", "enum"]
    unit: str = ""
    required: bool = False
    choices: tuple[Name, ...] = ()

    @model_validator(mode="after")
    def check_definition(self) -> Self:
        """枚举必须提供独立选项，物理单位只用于数值。"""
        if self.unit and self.value_type != "number":
            raise ValueError("仅数值属性支持单位")
        if bool(self.choices) != (self.value_type == "enum") or len(set(self.choices)) != len(self.choices):
            raise ValueError("仅枚举需要选项，选项不能为空或重复")
        return self

    def check(self, value):
        """未填用缺少键表示；零和假是有效值，布尔量不当作数值。"""
        if value is None and not self.required:
            return
        match self.value_type:
            case "number":
                valid = type(value) is int or (type(value) is float and isfinite(value))
            case "boolean":
                valid = type(value) is bool
            case "enum":
                valid = value in self.choices
            case "date":
                try:
                    valid = isinstance(value, str) and date.fromisoformat(value).isoformat() == value
                except ValueError:
                    valid = False
            case _:
                valid = isinstance(value, str) and bool(value.strip())
        if not valid:
            raise ValueError(f"请填写有效的属性「{self.name}」")


class EntityType(Record):
    type_id: Key
    name: Name
    description: str = ""
    properties: tuple[PropertyDefinition, ...] = ()
    capabilities: Policies = Policies()

    @model_validator(mode="after")
    def distinct_properties(self) -> Self:
        """属性 ID 和名称只需在所属类型内唯一。"""
        for field in ("property_id", "name"):
            if len({getattr(p, field) for p in self.properties}) != len(self.properties):
                raise ValueError(f"{self.name} 的属性标识或名称重复")
        return self

    def check_values(self, values):
        """拒绝未声明属性，缺省值也要经过必填检查。"""
        unknown = values.keys() - {p.property_id for p in self.properties}
        if unknown:
            raise ValueError(f"未知属性 {sorted(unknown)}")
        for prop in self.properties:
            prop.check(values.get(prop.property_id))


class RelationType(Record):
    relation_type_id: Key
    name: Name
    inverse_name: str = ""
    semantic: Literal["generic", "measurement"] = "generic"
    directed: bool = True
    source_types: tuple[Key, ...] = ()
    target_types: tuple[Key, ...] = ()

    @model_validator(mode="after")
    def check_direction(self) -> Self:
        if self.semantic == "measurement" and not self.directed:
            raise ValueError("监测关系必须有方向")
        return self

    def accepts(self, source, target):
        """空列表表示不限类型，双向关系可交换两端匹配。"""
        def fits(a, b):
            return (not self.source_types or a in self.source_types) and (
                not self.target_types or b in self.target_types)
        return fits(source, target) or (not self.directed and fits(target, source))


class TwinSchema(Record):
    name: Name
    entity_types: tuple[EntityType, ...] = ()
    relation_types: tuple[RelationType, ...] = ()

    @model_validator(mode="after")
    def validate_types(self) -> Self:
        """模板不能引用已删除的类型，不能静默把限制放宽成不限。"""
        ids = {t.type_id for t in self.entity_types}
        if len(ids) != len(self.entity_types):
            raise ValueError("实体类型标识重复")
        if len({r.relation_type_id for r in self.relation_types}) != len(self.relation_types):
            raise ValueError("关系类型标识重复")
        for allowed in [
            end for r in self.relation_types for end in (r.source_types, r.target_types)
        ]:
            if allowed and (set(allowed) - ids or len(set(allowed)) != len(allowed)):
                raise ValueError("类型限制中存在重复或已删除的类型")
        return self

    def get_type(self, key: str) -> EntityType:
        """按稳定标识查找类型，实例深度不参与选择。"""
        for item in self.entity_types:
            if item.type_id == key:
                return item
        raise ValueError(f"未知实体类型 {key}")
