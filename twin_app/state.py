"""按节点关联的数据索引。候选快照复制字典，复用不可变记录。"""

from dataclasses import dataclass, field

from .alerts import AlarmRule
from .core import Conflict, TwinCore, TwinNode
from .ontology import Name, Record, Scalar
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
    property_values: dict[str, dict[str, Scalar]] = field(default_factory=dict)

    def candidate(self, core: TwinCore) -> "State":
        """为新拓扑复制各索引和内部集合，候选状态的修改不会影响当前状态。"""
        return State(core, self.signals.copy(), self.connections.copy(),
                     self.bindings.copy(), self.missing.copy(), self.rules.copy(),
                     {k: ids.copy() for k, ids in self.rules_by_node.items()},
                     self.property_values.copy())

    def provision(
        self, key: str, signal: SignalConfig | None = None,
        connection: ConnectionState | None = None,
    ):
        """新增能力补齐默认值，已有配置在改名或修改模板时保持不变。"""
        node = self.core.get(key)
        caps = self.core.schema.level(node.type_id).capabilities
        if signal is not None or caps.timeseries_signal == "required":
            if caps.timeseries_signal == "disabled":
                raise ValueError("该类型没有时序数据能力")
            old = self.signals.get(key)
            if signal and old and old.value_type != signal.value_type:
                raise Conflict("已有测点不能更改数据类型")
            self.signals[key] = signal or old or SignalConfig()
        if connection is not None or caps.connection_status == "required":
            if caps.connection_status == "disabled":
                raise ValueError("该类型没有连接状态能力")
            self.connections[key] = connection or self.connections.get(key) or ConnectionState()

    def set_values(self, key, values):
        """整体替换该实例的静态属性，不修改与旧状态共享的字典。"""
        self.core.schema.level(self.core.get(key).type_id).check_values(values)
        if values:
            self.property_values[key] = values.copy()
        else:
            self.property_values.pop(key, None)

    def with_schema(self, schema):
        """准备模板迁移并列出删除范围。预览、正式写入共用此路径。"""
        core = TwinCore(schema, self.core.nodes, self.core.relations)
        result = self.candidate(core)
        changed, removed = [], []
        for old in self.core.schema.levels:
            new = next((t for t in schema.levels if t.type_id == old.type_id), None)
            if old == new:
                continue
            keys = [k for k, n in core.nodes.items() if n.type_id == old.type_id]
            definitions = {p.property_id: p for p in new.properties} if new else {}
            for prop in old.properties:
                pid = prop.property_id
                current = definitions.get(pid)
                affected = [k for k in keys if pid in self.property_values.get(k, {})]
                if current is None and keys:
                    removed.append(dict(type_id=old.type_id, type_name=old.name, property_id=pid,
                                        name=prop.name, instances=len(keys), ids=affected))
                    for k in affected:
                        values = result.property_values[k].copy()
                        del values[pid]
                        if values:
                            result.property_values[k] = values
                        else:
                            del result.property_values[k]
                elif current and affected and (prop.unit != current.unit or prop.value_type != current.value_type):
                    raise Conflict(f"{old.name} 的 {prop.name} 已有值，不能直接修改单位或数据类型")
            for k in keys:
                result.provision(k)
                if (self.signals.get(k) != result.signals.get(k)
                        or self.connections.get(k) != result.connections.get(k)
                        or self.property_values.get(k) != result.property_values.get(k)):
                    changed.append(k)
        result.validate()
        return result, changed, removed

    def validate(self):
        """校验所有能力和属性。切换到禁用时不静默删除已配置能力。"""
        keys = self.core.nodes.keys()
        if not self.missing <= self.bindings.keys() or not self.property_values.keys() <= keys:
            raise ValueError("属性或目录缺失标记无效")
        if any(b.source == "manual" for b in self.bindings.values()):
            raise ValueError("外部绑定不能使用人工来源")
        kinds = {t.type_id: t for t in self.core.schema.levels}
        indices = (("timeseries_signal", self.signals, "时序数据"),
                   ("connection_status", self.connections, "连接状态"),
                   ("external_binding", self.bindings, "外部绑定"))
        if any(not index.keys() <= keys for _, index, _ in indices):
            raise ValueError("能力引用了不存在的节点")
        for key, node in self.core.nodes.items():
            kind = kinds[node.type_id]
            kind.check_values(self.property_values.get(key, {}))
            for cap, index, label in indices:
                policy = getattr(kind.capabilities, cap)
                if policy == "required" and key not in index:
                    raise ValueError(f"{node.name} 缺少必需的{label}能力")
                if policy == "disabled" and key in index:
                    raise ValueError(f"{node.name} 已有{label}，不能禁用")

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
        for index in (self.signals, self.connections, self.bindings, self.property_values):
            index.pop(key, None)
        self.missing.discard(key)
        for rule_id in self.rules_by_node.pop(key, ()):
            del self.rules[rule_id]
