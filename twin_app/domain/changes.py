"""结构写入的值对象。只携带本次操作的数据，不持有状态索引或数据库连接。"""

from dataclasses import dataclass

from .alerts import AlarmRule
from .core import Group, Relation, TwinNode
from .ontology import Scalar, TwinSchema
from .signals import SignalConfig
from .state import ConnectionState


@dataclass(frozen=True)
class IncidentUpdate:
    topic: str
    message: str | None
    close_reason: str


@dataclass(frozen=True)
class NodeChange:
    key: str
    node: TwinNode | None
    signal: SignalConfig | None
    connection: ConnectionState | None
    # None 表示无需写入属性，空元组表示删除原属性行。
    properties: tuple[tuple[str, Scalar], ...] | None
    retire: bool
    incidents: tuple[IncidentUpdate, ...]


@dataclass(frozen=True)
class RuleChange:
    key: str
    rule: AlarmRule | None
    incident: IncidentUpdate


@dataclass(frozen=True)
class ChangeSet:
    schema: TwinSchema | None = None
    relations: tuple[tuple[str, Relation | None], ...] = ()
    nodes: tuple[NodeChange, ...] = ()
    rules: tuple[RuleChange, ...] = ()
    groups: tuple[tuple[str, Group | None], ...] = ()
    moves: tuple[TwinNode, ...] = ()
    # 初始化模板及在线状态更新不改变结构版本。
    structure_revision: int | None = None
