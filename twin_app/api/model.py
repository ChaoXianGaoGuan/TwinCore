from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import Field

from ..domain.alerts import AlarmRule
from ..domain.core import Group, Relation
from ..domain.ontology import RelationType, EntityType, Key, Name, Record, Scalar, TwinSchema
from ..domain.signals import DataSpec, HistoryPolicy, NumberDisplay, Origin
from ..domain.state import NewNode
from ..application.service import TwinService
from .conditions import ExpectedModel


class ManualSignal(Record):
    unit: str = ""
    value_type: Literal["number", "boolean", "string", "array"] = "number"
    data_spec: DataSpec | None = None
    origin: Origin | None = None


class Edit(Record):
    model_id: Name | None = None
    revision: int | None = Field(default=None, strict=True, ge=0)
    display: NumberDisplay | None = None
    history: HistoryPolicy | None = None
    source_id: Key | None = None
    name: Name | None = None
    group_id: Name | None = None
    properties: dict[Key, Scalar] | None = None
    signal: ManualSignal | Literal[False] | None = None
    connection: bool | None = None


class Create(Record):
    target_id: Name | None = None
    measurement_type: Key | None = None
    display: NumberDisplay | None = None
    history: HistoryPolicy | None = None
    source_id: Key = "manual"
    name: Name
    properties: dict[Key, Scalar] | None = None
    connection: bool = False
    node_id: Name | None = None
    type_id: Key
    group_id: Name | None = None
    unit: str = ""
    value_type: Literal["number", "boolean", "string", "array"] | None = None
    data_spec: DataSpec | None = None
    origin: Origin | None = None


class Organization(Record):
    action: Literal["create", "edit", "dissolve", "move"]
    model_id: Name | None = None
    revision: int
    name: Name | None = None
    description: str = ""
    group_id: Name | None = None
    parent_group_id: Name | None = None
    members: list[Name] = Field(default_factory=list)


class ModelBatch(Record):
    groups: list[Group] = Field(default_factory=list)
    relation_types: list[RelationType] = Field(default_factory=list)
    relations: list[Relation] = Field(default_factory=list)
    model_id: Name
    revision: int
    entity_types: list[EntityType] = Field(default_factory=list)
    entries: list[NewNode] = Field(default_factory=list)
    rules: list[AlarmRule] = Field(default_factory=list)


def build_router(service: Callable[[], TwinService]) -> APIRouter:
    router = APIRouter()

    @router.post("/api/groups")
    def organize(command: Organization):
        return service().organize(**command.model_dump())

    # 读取当前生效的实体和关系类型模板。
    @router.get("/api/schema")
    def schema():
        return service().template()

    # 预检模板与现有实例之间的冲突，不保存草稿。
    @router.post("/api/schema/validate")
    def validate(template: TwinSchema):
        return service().preview_schema(template)

    # 提交模板及受影响的能力配置，成功后返回新模板。
    @router.put("/api/schema")
    def save(template: TwinSchema, confirmation: str | None = None):
        service().update_schema(template, confirmation)
        return template

    # 一次返回实例拓扑、各类索引、最新值和版本信息。
    @router.get("/api/tree")
    def tree():
        return service().snapshot(include_status=True)

    # 所有来源共用追加接口，整批成功后才对外可见。
    @router.post("/api/model/batch")
    def add_batch(batch: ModelBatch):
        return service().add_batch(batch.model_id, batch.revision, batch.entity_types,
                                   batch.entries, batch.rules, batch.groups, batch.relations, batch.relation_types)

    # 按请求创建人工实例，成功后返回节点及其最终标识。
    @router.post("/api/nodes", status_code=201)
    def create(node: Create, expected: ExpectedModel):
        return service().create_node(**node.model_dump(), expected=expected)

    # 仅提交待改字段，显式 group_id=null 表示移动到根。
    # 查询参数别名保留含斜杠或点段等旧标识，避免路由器把它们当作路径解析。
    @router.patch("/api/nodes")
    @router.patch("/api/nodes/{key}")
    def edit(key: str, payload: Edit):
        return service().edit_node(key, **payload.model_dump(exclude_unset=True))

    # 关系和归属独立，端点引用的完整性由候选拓扑检查。
    @router.get("/api/nodes/relations")
    @router.get("/api/nodes/{key}/relations")
    def related(key: str, direction: Literal["in", "out", "both"] = "both"):
        return service().related(key, direction)

    @router.put("/api/relations/{rid}")
    def put_relation(rid: Key, relation: Relation, expected: ExpectedModel):
        return service().change_relation(rid, relation, expected=expected)

    @router.delete("/api/relations/{rid}")
    def delete_relation(rid: Key, expected: ExpectedModel):
        service().change_relation(rid, None, expected=expected)
        return {"ok": True}

    # 列出待删除实例并提供确认删除所需的结构版本号。
    @router.get("/api/nodes/delete-preview")
    @router.get("/api/nodes/{key}/delete-preview")
    def preview(key: str, points: list[str] = Query(default=[])):
        return service().preview(key, points)

    # 校验预览版本后删除实例，返回已删除的节点标识。
    @router.delete("/api/nodes")
    @router.delete("/api/nodes/{key}")
    def delete(key: str, revision: int, points: list[str] = Query(default=[]), model_id: str | None = None):
        return service().delete(key, revision, points, model_id=model_id)

    return router
