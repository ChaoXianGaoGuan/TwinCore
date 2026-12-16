"""按节点关联的数据索引。候选快照复制字典，复用不可变记录。"""

from dataclasses import dataclass, field

from .alerts import AlarmRule
from .core import Conflict, TwinCore, TwinNode
from .ontology import Name, Record
from .signals import SignalConfig


class ExternalBinding(Record):
    source: Name
    external_id: Name


class ConnectionState(Record):
    online: bool | None = None


@dataclass(frozen=True)
class Discovery:
    """一次目录发现的输入，转换为独立索引后不再保留在领域模型中。"""

    node: TwinNode
    binding: ExternalBinding
    signal: SignalConfig | None = None
    connection: ConnectionState | None = None
    initial_rules: tuple[AlarmRule, ...] = ()


@dataclass
class State:
    core: TwinCore
    signals: dict[str, SignalConfig] = field(default_factory=dict)
    connections: dict[str, ConnectionState] = field(default_factory=dict)
    bindings: dict[str, ExternalBinding] = field(default_factory=dict)
    missing: set[str] = field(default_factory=set)
    rules: dict[str, AlarmRule] = field(default_factory=dict)
    rules_by_node: dict[str, set[str]] = field(default_factory=dict)

    def candidate(self, core: TwinCore) -> "State":
        """为新拓扑复制各索引和内部集合，候选状态的修改不会影响当前状态。"""
        return State(core, self.signals.copy(), self.connections.copy(),
                     self.bindings.copy(), self.missing.copy(), self.rules.copy(),
                     {k: ids.copy() for k, ids in self.rules_by_node.items()})

    def provision(
        self, key: str, signal: SignalConfig | None = None,
        connection: ConnectionState | None = None,
    ):
        """新增能力补齐默认值，已有配置在改名或修改模板时保持不变。"""
        node = self.core.get(key)
        caps = self.core.schema.level(node.type_id).capabilities
        if "timeseries_signal" in caps:
            old = self.signals.get(key)
            if signal and old and old.value_type != signal.value_type:
                raise Conflict("已有测点不能更改数据类型")
            self.signals[key] = signal or old or SignalConfig()
        elif signal is not None:
            raise ValueError("该层级没有时序数据能力")
        if "connection_status" in caps:
            self.connections[key] = connection or self.connections.get(key) or ConnectionState()
        elif connection is not None:
            raise ValueError("该层级没有连接状态能力")

    def validate(self):
        """核对外部绑定、目录缺失标记和能力索引是否与节点及模板一致。"""
        keys = self.core.nodes.keys()
        if not self.bindings.keys() <= keys or not self.missing <= self.bindings.keys():
            raise ValueError("外部绑定或目录缺失标记无效")
        if any(b.source == "manual" for b in self.bindings.values()):
            raise ValueError("外部绑定不能使用人工来源")
        for cap, index in (("timeseries_signal", self.signals),
                           ("connection_status", self.connections)):
            expected = {k for k, n in self.core.nodes.items()
                        if cap in self.core.schema.level(n.type_id).capabilities}
            if expected != index.keys():
                raise ValueError(f"{cap} 索引与模板不一致")

    def put_rule(self, rule: AlarmRule):
        """校验规则所属测点和阈值，更新规则表及测点到规则的反向索引。"""
        self.core.get(rule.node_id)
        if rule.node_id not in self.signals:
            raise ValueError("仅时序测点可配置观测规则")
        rule.check(self.signals[rule.node_id])
        old = self.rules.get(rule.rule_id)
        if old and old.node_id != rule.node_id:
            raise Conflict("规则不能转移到其他节点")
        self.rules[rule.rule_id] = rule
        self.rules_by_node.setdefault(rule.node_id, set()).add(rule.rule_id)

    def drop_rule(self, rule_id: str):
        """删除规则，并在测点不再有规则时清除其反向索引。"""
        rule = self.rules.pop(rule_id)
        ids = self.rules_by_node[rule.node_id]
        ids.remove(rule_id)
        if not ids:
            del self.rules_by_node[rule.node_id]

    def remove(self, key: str):
        """清理已从拓扑移除的节点所关联的配置、状态、绑定和规则。"""
        for index in (self.signals, self.connections, self.bindings):
            index.pop(key, None)
        self.missing.discard(key)
        for rule_id in self.rules_by_node.pop(key, ()):
            del self.rules[rule_id]
