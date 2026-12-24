"""只管理实体身份、归属树和关系图。候选拓扑整批校验，允许子组合先于上级出现。"""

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
    group_id: Name | None = None


class Group(Record):
    group_id: Name
    name: Name
    description: str = ""
    parent_group_id: Name | None = None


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
    groups: dict[str, Group] = field(default_factory=dict)
    group_members: dict = field(init=False, default_factory=dict, repr=False)
    measurements: dict = field(init=False, default_factory=dict, repr=False)
    group_children: dict = field(init=False, default_factory=dict, repr=False)
    incoming: dict = field(init=False, default_factory=dict, repr=False)
    outgoing: dict = field(init=False, default_factory=dict, repr=False)

    def __post_init__(self):
        """重建派生索引。只有归属树禁止环，关系图允许反馈回路。"""
        types = {t.type_id: t for t in self.schema.entity_types}
        for key, node in self.nodes.items():
            if node.type_id not in types:
                raise Conflict(f"{node.type_id} 仍有实例或类型未定义")
            if key != node.node_id or key in self.groups:
                raise Conflict("实例标识不一致或与组合重复")
            if node.group_id is not None and node.group_id not in self.groups:
                raise Missing("所属组合不存在")
            self.group_members.setdefault(node.group_id, []).append(key)
        for key, group in self.groups.items():
            if key != group.group_id:
                raise Conflict("组合标识不一致")
            if group.parent_group_id is not None and group.parent_group_id not in self.groups:
                raise Missing("上级组合不存在")
            self.group_children.setdefault(group.parent_group_id, []).append(key)
        # 每个组合最多有一个上级，从根部不可达意味着成环。
        reached = list(self.group_children.get(None, ()))
        for key in reached:
            reached.extend(self.group_children.get(key, ()))
        if len(reached) != len(self.groups):
            raise ValueError("组合不能成环")

        kinds = {r.relation_type_id: r for r in self.schema.relation_types}
        seen = set()
        for rid, relation in self.relations.items():
            kind = kinds.get(relation.relation_type_id)
            if rid != relation.relation_id or not kind:
                raise ValueError(f"关系 {rid} 的标识或关系类型无效")
            a, b = relation.source_id, relation.target_id
            if not kind.accepts(self.get(a).type_id, self.get(b).type_id):
                raise ValueError(f"{kind.name} 不允许这两个端点 {a}、{b}")
            if kind.semantic == "measurement":
                if a == b:
                    raise ValueError("不能监测自身")
                self.measurements.setdefault(b, set()).add(a)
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
        return TwinCore(self.schema, self.nodes | updates, self.relations, self.groups)

    def incident(self, keys):
        """汇总关联边，供实例删除预览和清理共用。"""
        ids = set()
        for key in keys:
            ids.update(self.incoming.get(key, ()))
            ids.update(self.outgoing.get(key, ()))
        return sorted(ids)
