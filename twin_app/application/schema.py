"""模板预览与提交共用领域迁移算法，确认值绑定当前结构和受影响的原值。"""

import hashlib

from ..domain.core import Conflict
from ..domain.ontology import TwinSchema
from ..domain.state import State


def _token(state: State, schema: TwinSchema, revision: int, removed: list, model_id: str) -> str:
    values = [(k, state.property_values[k][item["property_id"]])
              for item in removed for k in item["ids"]]
    data = (model_id, revision, schema.model_dump_json(), removed, values)
    return hashlib.sha256(repr(data).encode()).hexdigest()


def preview(state: State, schema: TwinSchema, revision: int, *, model_id: str = "") -> dict:
    try:
        _, _, removed = state.with_schema(schema)
    except ValueError as exc:
        return dict(conflicts=[str(exc)], removed=[])
    return dict(conflicts=[], removed=removed, confirmation=_token(state, schema, revision, removed, model_id))


def prepare(state: State, schema: TwinSchema, revision: int, confirmation: str | None,
            *, model_id: str = "") -> tuple[State, list[str]]:
    try:
        candidate, changed, removed = state.with_schema(schema)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    if (removed or confirmation is not None) and confirmation != _token(state, schema, revision, removed, model_id):
        raise Conflict("请重新预览并确认属性删除范围")
    return candidate, changed
