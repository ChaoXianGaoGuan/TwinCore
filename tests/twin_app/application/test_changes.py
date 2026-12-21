"""直接验证计划内容，并用真实写入验证多条关联告警的事务边界。"""

import sqlite3

import pytest

from twin_app.application.changes import plan_changes
from twin_app.domain.alerts import AlarmRule
from twin_app.domain.changes import ChangeSet, IncidentUpdate
from twin_app.domain.core import Relation, TwinCore, TwinNode
from twin_app.domain.ontology import TwinSchema
from twin_app.domain.signals import LatestValue
from twin_app.domain.state import ConnectionState, State
from twin_app.events.contracts import AlarmChanged, Change, ModelChanged


@pytest.fixture
def schema():
    return TwinSchema(
        name="变更计划",
        entity_types=[dict(type_id="point", name="测点",
                           capabilities={"timeseries_signal": "required", "connection_status": "optional"},
                           properties=[dict(property_id="pos", name="位置", value_type="number")])],
        relation_types=[dict(relation_type_id="link", name="连接")],
    )


def test_plan_scope_and_property_snapshot(schema):
    nodes = {key: TwinNode(node_id=key, type_id="point", name=key) for key in "abcd"}
    old = State(TwinCore(schema, nodes))
    for key in nodes:
        old.provision(key)
    old.set_values("a", {"pos": 2})
    new = old.candidate(old.core)
    new.set_values("a", {})
    new.set_values("b", {"pos": 0})
    new.validate()
    plan = plan_changes(old, new, ["b", "c", "a"], schema=False)
    new.property_values["b"]["pos"] = 7
    assert [n.key for n in plan.nodes] == ["b", "c", "a"]
    assert [n.properties for n in plan.nodes] == [(("pos", 0),), None, ()]
    assert all(not n.retire for n in plan.nodes)
    assert plan_changes(old, old, (), schema=True) == ChangeSet(schema=schema)


def test_relation_delta_and_connection_reason(schema):
    nodes = {key: TwinNode(node_id=key, type_id="point", name=key) for key in "abc"}
    edge = Relation(relation_id="r", relation_type_id="link", source_id="a", target_id="b")
    old = State(TwinCore(schema, nodes, {"r": edge}))
    for key in nodes:
        old.provision(key, connection=ConnectionState(online=False))
    extra = edge.model_copy(update={"relation_id": "s", "target_id": "c"})
    new = old.candidate(TwinCore(schema, nodes, {"r": edge, "s": extra}))
    new.connections.pop("a")
    new.connections["b"] = ConnectionState(online=True)
    new.validate()
    plan = plan_changes(old, new, ["a", "b", "c"], schema=False)
    assert plan.relations == (("s", extra),)
    assert plan_changes(new, old, (), schema=False).relations == (("s", None),)
    removed, recovered, offline = plan.nodes
    assert removed.incidents == (IncidentUpdate("connection/a", None, "connection_removed"),)
    assert recovered.incidents == (IncidentUpdate("connection/b", None, "recovered"),)
    assert offline.incidents[0].message == "c 离线"


def test_delete_rolls_back_earlier_closures_and_retries(service, schema):
    service.update_schema(schema)
    service.create_node(node_id="a", name="温度", type_id="point", connection=True, properties={"pos": 1})
    service.put_rule(AlarmRule(rule_id="high", node_id="a", name="高温", operator="gt", threshold=60))
    service.ingest("manual", {"a": LatestValue(value=65, collected_at=1)})
    service.ingest("manual", {"a": LatestValue(value=65, quality="bad", collected_at=2)})
    service.update_connections("manual", {"a": False})
    before = service.snapshot()
    events = service.incidents()
    assert len(events) == 3 and all(e["active"] for e in events)
    seen = []
    service.subscribe(Change, "capture", seen.append)
    db = service.store.db
    # 规则关闭排在质量、连接之后。故障必须撤销前面已写入的关闭时间和封存记录。
    db.execute("""CREATE TRIGGER fail AFTER UPDATE ON incidents WHEN new.topic='rule/high'
                  BEGIN SELECT RAISE(ABORT, 'last closure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="last closure"):
        service.delete("a", before["structure_revision"])
    assert not seen and not service.store.retired("a")
    assert service.snapshot() == before and service.incidents() == events
    assert service.store.restore(schema).rules == before["rules"]

    db.execute("DROP TRIGGER fail")
    service.delete("a", before["structure_revision"])
    change, = seen
    model, *closed = change.events
    assert model == ModelChanged("nodes", ("a",))
    assert all(isinstance(e, AlarmChanged) and e.kind == "alarm_recovered" for e in closed)
    assert [e.topic for e in closed] == ["value/a", "connection/a", "rule/high"]
    assert service.store.retired("a") and not service.snapshot()["latest"]
    assert all(e["close_reason"] == "node_deleted" for e in service.incidents())
