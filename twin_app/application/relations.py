"""关系编辑只替换关系索引，节点归属不变。"""

from ..domain.core import Missing, Relation, TwinCore
from ..domain.state import State


def change(state: State, rid: str, relation: Relation | None) -> State:
    core = state.core
    edges = core.relations.copy()
    if relation is None:
        if rid not in edges:
            raise Missing("关系不存在")
        del edges[rid]
    else:
        edges[rid] = relation
    return state.candidate(TwinCore(core.schema, core.nodes, edges, core.groups))
