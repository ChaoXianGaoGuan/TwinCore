"""不装配服务、数据库或总线，直接验证候选状态与批次校验。"""

import pytest

from twin_app.application import ingestion, nodes, relations, rules, schema
from twin_app.domain.alerts import AlarmRule
from twin_app.domain.core import Conflict, Missing, Relation, TwinCore, TwinNode
from twin_app.domain.ontology import TwinSchema
from twin_app.domain.signals import LatestValue, SignalConfig
from twin_app.domain.state import ConnectionState, NewNode, State


@pytest.fixture
def state():
    template = TwinSchema(
        name="实验室",
        entity_types=[dict(type_id="x", name="仪器",
                           properties=[dict(property_id="pos", name="位置", value_type="number")],
                           capabilities={"timeseries_signal": "optional", "connection_status": "optional"})],
        relation_types=[dict(relation_type_id="link", name="连接")],
    )
    empty = State(TwinCore(template))
    entries = [
        NewNode(node=TwinNode(node_id="b", parent_id="a", type_id="x", name="子节点")),
        NewNode(node=TwinNode(node_id="a", type_id="x", name="根节点"), properties={"pos": 0},
                signal=SignalConfig(source_id="sensor"), connection=ConnectionState(source_id="sensor")),
    ]
    candidate, keys = nodes.append(empty, entries, (), (), retired=lambda _: False)
    assert keys == ["b", "a"] and not empty.core.nodes
    candidate.validate()
    return candidate


def test_schema_confirmation_requires_original_values_and_revision(state):
    data = state.core.schema.model_dump()
    data["entity_types"][0]["properties"] = ()
    template = TwinSchema.model_validate(data)
    token = schema.preview(state, template, 5)["confirmation"]
    candidate, changed = schema.prepare(state, template, 5, token)
    assert changed == ["a"] and candidate.property_values == {}
    assert state.property_values == {"a": {"pos": 0}}
    with pytest.raises(Conflict):
        schema.prepare(state, template, 6, token)
    state.set_values("a", {"pos": 1})
    with pytest.raises(Conflict):
        schema.prepare(state, template, 5, token)


def test_history_lookup_only_when_needed(state):
    fields = {"name": "修改后", "signal": False}
    latest = {"a": LatestValue(value=1, collected_at=1)}
    with pytest.raises(Conflict):
        nodes.edit(state, "a", fields, latest=latest, has_history=lambda: pytest.fail("不应查库"))
    with pytest.raises(Conflict):
        nodes.edit(state, "a", fields, latest={}, has_history=lambda: True)
    candidate, node = nodes.edit(state, "a", fields, latest={}, has_history=lambda: False)
    assert node.name == "修改后" and "a" not in candidate.signals
    assert "a" in state.signals and state.core.get("a").name == "根节点"
    assert fields == {"name": "修改后", "signal": False}


def test_relation_rule_and_subtree_isolation(state):
    edge = Relation(relation_id="e", relation_type_id="link", source_id="a", target_id="b")
    linked = relations.change(state, "e", edge)
    rule = AlarmRule(rule_id="high", node_id="a", name="高温", operator="gt", threshold=60)
    configured = rules.put(linked, rule)
    assert not state.core.relations and not linked.rules_by_node
    assert not rules.delete(configured, "high").rules_by_node
    with pytest.raises(Conflict):
        nodes.delete(configured, "a", 2, 1)
    candidate, ids = nodes.delete(configured, "a", 2, 2)
    assert set(ids) == {"a", "b"}
    assert not candidate.core.nodes and not candidate.core.relations and not candidate.rules
    assert configured.rules_by_node == {"a": {"high"}} and configured.core.relations == {"e": edge}


def test_ingestion_rejects_partial_updates(state):
    reading = LatestValue(value=1, collected_at=1)
    latest = {"a": LatestValue(value=2, collected_at=2, source_id="sensor")}
    with pytest.raises(ValueError, match="时序数据"):
        ingestion.samples(state, "sensor", {"a": reading, "b": reading}, latest)
    assert latest["a"].value == 2
    accepted, late = ingestion.samples(state, "sensor", {"a": reading, "gone": reading}, latest)
    assert list(accepted) == ["a"] and late == {"a"}
    assert accepted["a"].source_id == "sensor" and reading.source_id == "manual"
    with pytest.raises(Missing):
        ingestion.connections(state, "sensor", {"a": False, "gone": True})
    assert state.connections["a"].online is None
    updated, keys = ingestion.connections(state, "sensor", {"a": False})
    assert keys == ["a"] and ingestion.connections(updated, "sensor", {"a": False}) == (None, [])
