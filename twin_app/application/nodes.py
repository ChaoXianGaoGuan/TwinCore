"""构建实例候选状态。仅通过调用方传入的只读函数查询封存和历史事实。"""

from collections.abc import Callable, Mapping, Sequence

from ..domain.alerts import AlarmRule
from ..domain.core import Conflict, TwinCore, TwinNode, check_new_node_id
from ..domain.ontology import EntityType, TwinSchema
from ..domain.signals import LatestValue, SignalConfig
from ..domain.state import ConnectionState, NewNode, State


def manual_entry(
    state: State, *, node_id: str, type_id: str, name: str, group_id: str | None,
    unit: str, value_type: str | None, connection: bool,
    properties, source_id: str, history, display=None, data_spec=None, origin=None,
) -> NewNode:
    node = TwinNode(node_id=node_id, type_id=type_id, name=name, group_id=group_id)
    config = None
    # 只有类型策略能隐式启用测点。附加配置不能替用户决定启用可选能力。
    if value_type is None and (unit or source_id != "manual" or history is not None or display is not None
                               or data_spec is not None or origin is not None):
        policy = state.core.schema.get_type(type_id).capabilities.timeseries_signal
        if policy == "optional":
            raise ValueError("配置可选时序数据时请显式指定 value_type（number、boolean、string 或 array）")
        if policy == "disabled":
            raise ValueError("该类型没有时序数据能力")
        value_type = "number"
    if value_type is not None:
        config = SignalConfig(display=display, unit=unit, value_type=value_type, source_id=source_id,
                              data_spec=data_spec, origin=origin,
                              history={} if history is None else history)
    return NewNode(node=node, signal=config, properties=properties or {},
                   connection=ConnectionState() if connection else None)


def append(
    state: State, entries: Sequence[NewNode], entity_types: Sequence[EntityType],
    rules: Sequence[AlarmRule], *, groups=(), relations=(), relation_types=(), retired: Callable[[str], bool],
) -> tuple[State, list[str]]:
    """先合并拓扑再校验属性，组合、实例和关系可以在同一批次互相引用。"""
    core = state.core
    if entity_types or relation_types:
        schema = TwinSchema(name=core.schema.name, relation_types=(*core.schema.relation_types, *relation_types),
                            entity_types=(*core.schema.entity_types, *entity_types))
    else:
        schema = core.schema
    combined = core.groups.copy()
    for group in groups:
        if group.group_id in combined or retired(group.group_id):
            raise Conflict("组合标识已使用或封存")
        combined[group.group_id] = group
    edges = core.relations.copy()
    for edge in relations:
        if edge.relation_id in edges:
            raise Conflict("关系标识已使用")
        edges[edge.relation_id] = edge
    keys = [e.node.node_id for e in entries]
    for key in keys:
        check_new_node_id(key)
        if key in core.nodes or retired(key):
            raise Conflict(f"标识已使用或已封存：{key}")
    if len(keys) != len(set(keys)):
        raise Conflict("批次内节点标识重复")
    candidate = state.candidate(TwinCore(schema, core.nodes | {e.node.node_id: e.node for e in entries},
                                         edges, combined))
    for e in entries:
        key = e.node.node_id
        candidate.provision(key, e.signal, e.connection)
        candidate.set_values(key, e.properties)
    for rule in rules:
        if rule.node_id not in keys or rule.rule_id in candidate.rules:
            raise Conflict("只能给新节点追加未使用的规则")
        candidate.put_rule(rule)
    return candidate, keys


def edit(
    old: State, key: str, fields: dict, *, latest: Mapping[str, LatestValue], has_history: Callable[[], bool],
) -> tuple[State, TwinNode]:
    """已有规则和实时值都能阻止关闭时序能力，最后才需要查历史。"""
    fields = fields.copy()
    node = old.core.get(key)
    if "node_id" in fields or "type_id" in fields:
        raise Conflict("不能编辑已有节点的标识或实体类型")
    properties = fields.pop("properties", None)
    updates = {}
    # 显式 null 清除自定义精度，省略字段时保留原配置。
    if "display" in fields:
        updates["display"] = fields.pop("display")
    for field in ("source_id", "history"):
        value = fields.pop(field, None)
        if value is not None:
            updates[field] = value
    signal = fields.pop("signal", None)
    connection = fields.pop("connection", None)
    node = TwinNode.model_validate({**node.model_dump(), **fields})
    candidate = old.candidate(old.core.changed([node]))
    if properties is not None:
        candidate.set_values(key, properties)
    if signal is not None:
        if signal is False:
            if old.core.schema.get_type(node.type_id).capabilities.timeseries_signal == "required":
                raise ValueError("不能关闭必需的时序数据能力")
            if key in old.rules_by_node or key in latest or has_history():
                raise Conflict("已有观测、告警规则或未恢复的质量告警，不能关闭时序数据")
            candidate.signals.pop(key, None)
        else:
            if key in old.signals:
                raise Conflict("已有测点不能重设时序配置")
            candidate.provision(key, SignalConfig.model_validate(signal))
    if connection is True:
        candidate.provision(key, connection=old.connections.get(key, ConnectionState()))
    elif connection is False:
        candidate.connections.pop(key, None)
    if updates:
        if key not in candidate.signals:
            raise ValueError("仅测点可以配置采样来源、历史策略和显示精度")
        config = candidate.signals[key]
        if "source_id" in updates and updates["source_id"] != config.source_id:
            # 专用来源切换时保留真值标识，避免重新绑定后被当作真实测量。
            if (config.origin in ("manual", "instrument")
                    or (updates["source_id"] == "pipeline" and config.origin == "readback")
                    or (config.source_id == "pipeline" and config.origin != "truth")):
                updates["origin"] = None
        candidate.signals[key] = SignalConfig.model_validate(
            config.model_dump() | updates
        )
    return candidate, node


def deletion_ids(state: State, key: str, points=()):
    """只能附带删除直接监测此实例的测点，默认全部保留。"""
    state.core.get(key)
    if not set(points) <= state.core.measurements.get(key, set()):
        raise Conflict("所选测点与实例没有监测关系")
    return [key, *dict.fromkeys(points)]


def delete(state: State, key: str, revision: int, expected: int, points=()) -> tuple[State, list[str]]:
    if expected != revision:
        raise Conflict("结构已变化，请重新预览")
    ids = deletion_ids(state, key, points)
    nodes = state.core.nodes.copy()
    for item in ids:
        del nodes[item]
    core = state.core
    edges = core.relations.copy()
    for rid in core.incident(ids):
        del edges[rid]
    candidate = state.candidate(TwinCore(core.schema, nodes, edges, core.groups))
    for item in ids:
        candidate.remove(item)
    return candidate, ids
