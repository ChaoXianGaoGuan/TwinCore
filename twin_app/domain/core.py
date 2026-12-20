"""只管理实体身份、归属树和关系图。候选拓扑整批校验，允许子先于父出现。"""

from dataclasses import dataclass, field
from typing import Literal

from .ontology import Key, Name, Record, TwinSchema


class Conflict(ValueError):
    """请求与现有实例冲突，需要用户检查当前结构。"""


class Missing(LookupError):
    pass


class TwinNode(Record):
    node_id: Name
    type_id: Key
    name: Name
    parent_id: Name | None = None


class Relation(Record):
    relation_id: Key
    relation_type_id: Key
    source_id: Name
    target_id: Name
    evidence: str = ""
    verification: Literal["unverified", "observed", "confirmed"] = "unverified"


@dataclass(frozen=True)
class TwinCore:
    schema: TwinSchema
    nodes: dict[str, TwinNode] = field(default_factory=dict)
    relations: dict[str, Relation] = field(default_factory=dict)
    _children: dict = field(init=False, default_factory=dict, repr=False)
    incoming: dict = field(init=False, default_factory=dict, repr=False)
    outgoing: dict = field(init=False, default_factory=dict, repr=False)

    def __post_init__(self):
        """重建派生索引。只有归属树禁止环，关系图允许反馈回路。"""
        types = {t.type_id: t for t in self.schema.entity_types}
        for key, node in self.nodes.items():
            if node.type_id not in types:
                raise Conflict(f"{node.type_id} 仍有实例或类型未定义")
            if node.parent_id is not None:
                parent = self.get(node.parent_id)
                if parent.type_id not in types:
                    raise Conflict(f"{parent.type_id} 仍有实例")
                allowed = types[parent.type_id].allowed_children
                if allowed is not None and node.type_id not in allowed:
                    raise ValueError(f"{parent.name} 不允许包含 {node.name}")
            self._children.setdefault(node.parent_id, []).append(key)
        # 每个节点最多一个父节点，从所有根不能到达的部分必定含环。
        reached = list(self.roots())
        for key in reached:
            reached.extend(self._children.get(key, ()))
        if len(reached) != len(self.nodes):
            raise ValueError("父子归属不能成环")

        kinds = {r.relation_type_id: r for r in self.schema.relation_types}
        seen = set()
        for rid, relation in self.relations.items():
            kind = kinds.get(relation.relation_type_id)
            if rid != relation.relation_id or not kind:
                raise ValueError(f"关系 {rid} 的标识或关系类型无效")
            a, b = relation.source_id, relation.target_id
            if not kind.accepts(self.get(a).type_id, self.get(b).type_id):
                raise ValueError(f"{kind.name} 不允许这两个端点 {a}、{b}")
            edge = (kind.relation_type_id, (a, b) if kind.directed else tuple(sorted((a, b))))
            if edge in seen:
                raise Conflict("相同关系已经存在")
            seen.add(edge)
            self.outgoing.setdefault(a, set()).add(rid)
            self.incoming.setdefault(b, set()).add(rid)
            if not kind.directed:
                self.outgoing.setdefault(b, set()).add(rid)
                self.incoming.setdefault(a, set()).add(rid)

    def get(self, key: str) -> TwinNode:
        """找不到引用时拒绝整个候选拓扑。"""
        if key not in self.nodes:
            raise Missing(f"节点不存在：{key}")
        return self.nodes[key]

    def changed(self, batch: list[TwinNode]) -> "TwinCore":
        """只允许移动和改名，改类型可能错误地解释已有属性、能力和历史。"""
        updates = {n.node_id: n for n in batch}
        if len(updates) != len(batch):
            raise Conflict("批次内节点标识重复")
        for key, node in updates.items():
            old = self.nodes.get(key)
            if old and old.type_id != node.type_id:
                raise Conflict(f"不能覆盖已有节点类型：{key}")
        return TwinCore(self.schema, self.nodes | updates, self.relations)

    def parent(self, key):
        """返回父节点标识，根节点返回 None。"""
        return self.get(key).parent_id

    def roots(self):
        """列出所有根节点标识。"""
        return tuple(self._children.get(None, ()))

    def children(self, key):
        """返回直接子节点的标识副本。"""
        self.get(key)
        return tuple(self._children.get(key, ()))

    def ancestors(self, key):
        """由近至远沿归属树向上查询。"""
        while (key := self.parent(key)) is not None:
            yield key

    def subtree(self, key: str) -> list[str]:
        """只沿包含关系删除，不跨越物理连接。"""
        ids = [key]
        for current in ids:
            ids.extend(self.children(current))
        return ids

    def descendants(self, key):
        """列出后代，不包括起点。"""
        return self.subtree(key)[1:]

    def incident(self, keys):
        """汇总关联边，供子树删除预览和清理共用。"""
        ids = set()
        for key in keys:
            ids.update(self.incoming.get(key, ()))
            ids.update(self.outgoing.get(key, ()))
        return sorted(ids)
