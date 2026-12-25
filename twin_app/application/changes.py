"""在服务锁内从已校验的候选状态生成结构变更计划，不写库、不发布事件。"""

from collections.abc import Iterable

from ..domain.alerts import connection_issue
from ..domain.changes import ChangeSet, IncidentUpdate, NodeChange, RuleChange
from ..domain.state import State


def _node_change(old: State, new: State, key: str) -> NodeChange:
    node = new.core.nodes.get(key)
    connection = new.connections.get(key)
    values = new.property_values.get(key)
    properties = None
    if values or key in old.property_values:
        properties = tuple(values.items()) if values else ()

    # 节点删除时质量告警先于连接告警关闭，节点删除优先于单独移除连接能力。
    incidents = []
    if node is None:
        incidents.append(IncidentUpdate("value/" + key, None, "node_deleted"))
        reason = "node_deleted"
    elif connection is None:
        reason = "connection_removed"
    else:
        reason = "recovered"
    incidents.append(IncidentUpdate("connection/" + key, connection_issue(new, key), reason))
    return NodeChange(key, node, new.signals.get(key), connection, properties,
                      retire=node is None, incidents=tuple(incidents))


def _rule_changes(old: State, new: State) -> Iterable[RuleChange]:
    for key in old.rules.keys() | new.rules.keys():
        rule = new.rules.get(key)
        if old.rules.get(key) == rule:
            continue
        if rule is None:
            reason = "rule_deleted" if old.rules[key].node_id in new.core.nodes else "node_deleted"
        else:
            reason = "rule_changed" if rule.enabled else "rule_disabled"
        yield RuleChange(key, rule, IncidentUpdate("rule/" + key, None, reason))


def plan_changes(old: State, new: State, keys: Iterable[str], *, schema: bool,
                 structure_revision: int | None = None) -> ChangeSet:
    """仅处理调用方给出的节点范围，沿用原有关系和规则的差异遍历顺序。"""
    keys = tuple(keys)
    before, after = old.core.relations, new.core.relations
    relations = ()
    if before is not after:
        relations = tuple((key, after.get(key)) for key in before.keys() | after.keys()
                          if before.get(key) != after.get(key))
    return ChangeSet(
        structure_revision=structure_revision,
        schema=new.core.schema if schema else None,
        relations=relations,
        groups=tuple((k, new.core.groups.get(k)) for k in old.core.groups.keys() | new.core.groups.keys()
                     if old.core.groups.get(k) != new.core.groups.get(k)),
        moves=tuple(n for k, n in new.core.nodes.items() if k in old.core.nodes
                    and n.group_id != old.core.nodes[k].group_id and k not in keys),
        nodes=tuple(_node_change(old, new, key) for key in keys),
        rules=tuple(_rule_changes(old, new)),
    )
