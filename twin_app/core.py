"""纯领域逻辑。结构写入返回候选状态，原树在整批校验、落盘成功前保持不变。

节点不可变，结构变更只复制索引。采用平铺存储和迭代遍历，避免深树递归。
"""

from dataclasses import dataclass, field
from typing import Literal

from .ontology import EntityType, Name, Record, TwinSchema


class Conflict(ValueError):
    """请求与现有实例冲突，需要用户检查当前结构。"""


class Missing(LookupError):
    pass


class LatestValue(Record):
    value: float | int | bool | str | None
    quality: Literal["good", "bad", "stale", "unavailable"] = "good"
    source_at: str | None = None
    collected_at: float


class TwinNode(Record):
    node_id: Name
    type_id: str
    name: Name
    parent_id: str | None = None
    source: str = "manual"
    unit: str = ""
    value_type: Literal["number", "boolean", "string", "waveform"] = "number"
    online: bool | None = None
    missing: bool = False
    external_id: str | None = None
    alarm_when_false: bool = False


@dataclass(frozen=True)
class TwinCore:
    schema: TwinSchema
    nodes: dict[str, TwinNode] = field(default_factory=dict)

    def get(self, key: str) -> TwinNode:
        if key not in self.nodes:
            raise Missing(f"节点不存在：{key}")
        return self.nodes[key]

    def check(self, node: TwinNode) -> EntityType:
        """每条边必须恰好跨一层。此条件同时排除了实例环。"""
        expected = self.schema.parent(node.type_id)
        parent = (
            self.get(node.parent_id).type_id if node.parent_id is not None else None
        )
        if expected != parent:
            raise ValueError(f"{node.name} 所属层级要求父层级为 {expected or '无'}")
        return self.schema.level(node.type_id)

    def changed(self, batch: list[TwinNode]) -> "TwinCore":
        """先建立完整索引，再校验，允许外部目录或数据库按任意顺序返回。"""
        updates = {n.node_id: n for n in batch}
        if len(updates) != len(batch):
            raise Conflict("批次内节点标识重复")
        for key, node in updates.items():
            old = self.nodes.get(key)
            if old and (old.source, old.type_id, old.value_type) != (
                node.source,
                node.type_id,
                node.value_type,
            ):
                raise Conflict(f"不能覆盖已有节点的来源、层级或数据类型：{key}")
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
        self.get(key)
        children: dict[str | None, list[str]] = {}
        for node in self.nodes.values():
            children.setdefault(node.parent_id, []).append(node.node_id)
        ids = [key]
        for current in ids:
            ids.extend(children.get(current, ()))
        return ids

    def check_value(self, key: str, sample: LatestValue) -> None:
        node = self.get(key)
        if "timeseries_signal" not in self.schema.level(node.type_id).capabilities:
            raise ValueError("该层级没有时序数据能力")
        if sample.value is None and sample.quality != "good":
            return
        types = {"number": (float, int), "boolean": (bool,), "string": (str,)}
        if type(sample.value) not in types.get(node.value_type, ()):
            raise ValueError(f"{node.name} 需要 {node.value_type} 类型的数据")
