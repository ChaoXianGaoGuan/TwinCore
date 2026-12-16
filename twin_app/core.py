"""纯领域逻辑。结构写入返回候选状态，原树在整批校验、落盘成功前保持不变。

节点不可变，结构变更只复制索引。采用平铺存储和迭代遍历，避免深树递归。
"""

from dataclasses import dataclass, field

from .ontology import EntityType, Name, Record, TwinSchema


class Conflict(ValueError):
    """请求与现有实例冲突，需要用户检查当前结构。"""


class Missing(LookupError):
    pass


class TwinNode(Record):
    node_id: Name
    type_id: str
    name: Name
    parent_id: str | None = None


@dataclass(frozen=True)
class TwinCore:
    schema: TwinSchema
    nodes: dict[str, TwinNode] = field(default_factory=dict)

    def get(self, key: str) -> TwinNode:
        """按标识查找节点，找不到时抛出 Missing。"""
        if key not in self.nodes:
            raise Missing(f"节点不存在：{key}")
        return self.nodes[key]

    def check(self, node: TwinNode) -> EntityType:
        """校验父节点是否位于相邻上层，返回当前层级定义。逐层向上可排除环。"""
        expected = self.schema.parent(node.type_id)
        parent = (
            self.get(node.parent_id).type_id if node.parent_id is not None else None
        )
        if expected != parent:
            raise ValueError(f"{node.name} 所属层级要求父层级为 {expected or '无'}")
        return self.schema.level(node.type_id)

    def changed(self, batch: list[TwinNode]) -> "TwinCore":
        """合并整批节点并校验，返回新拓扑。先建索引，允许子节点先于父节点出现。"""
        updates = {n.node_id: n for n in batch}
        if len(updates) != len(batch):
            raise Conflict("批次内节点标识重复")
        for key, node in updates.items():
            old = self.nodes.get(key)
            if old and old.type_id != node.type_id:
                raise Conflict(f"不能覆盖已有节点的层级：{key}")
        candidate = TwinCore(self.schema, self.nodes | updates)
        for node in batch:
            candidate.check(node)
        return candidate

    def conflicts(self, schema: TwinSchema) -> list[str]:
        """已使用的层级允许改名、增加能力，禁止删除、换父层或移除能力。"""
        issues = []
        for key in sorted({node.type_id for node in self.nodes.values()}):
            try:
                new = schema.level(key)
            except ValueError:
                issues.append(f"{key} 仍有实例，不能删除或修改标识")
                continue
            if schema.parent(key) != self.schema.parent(key):
                issues.append(f"{key} 仍有实例，不能改变父层级")
            if set(self.schema.level(key).capabilities) - set(new.capabilities):
                issues.append(f"{key} 仍有实例，不能移除能力")
        return issues

    def subtree(self, key: str) -> list[str]:
        """按广度优先顺序返回指定节点及其全部后代的标识，供删除预览和执行共用。"""
        self.get(key)
        children: dict[str | None, list[str]] = {}
        for node in self.nodes.values():
            children.setdefault(node.parent_id, []).append(node.node_id)
        ids = [key]
        for current in ids:
            ids.extend(children.get(current, ()))
        return ids
