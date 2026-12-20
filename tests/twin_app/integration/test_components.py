import sqlite3

import pytest

from twin_app.domain.alerts import AlarmRule
from twin_app.domain.ontology import TwinSchema
from twin_app.bootstrap import build_service
from twin_app.domain.signals import LatestValue
from twin_app.persistence.store import TwinStore


def schema(*caps):
    return TwinSchema(name="实验室", entity_types=[
        dict(type_id="x", name="仪表", capabilities={k: "required" for k in caps})
    ])


def test_provision_existing_nodes_and_rollback(service):
    service.update_schema(schema())
    with pytest.raises(ValueError):
        service.create_node(type_id="x", name="仪表", unit="℃")
    for key in "ab":
        service.create_node(type_id="x", node_id=key, name=key)
    before = service.snapshot()
    assert not before["signals"] and not before["connections"]
    assert set(before["nodes"][0].model_dump()) == {"node_id", "type_id", "parent_id", "name"}
    db = service.store.db
    db.execute("""CREATE TRIGGER fail BEFORE INSERT ON connection_states WHEN new.id='b'
                  BEGIN SELECT RAISE(ABORT,'failed'); END""")
    template = schema("timeseries_signal", "connection_status")
    with pytest.raises(sqlite3.Error):
        service.update_schema(template)
    assert service.snapshot() == before
    assert service.store.restore(TwinSchema(name="测试")).core.schema == schema()
    db.execute("DROP TRIGGER fail")
    service.update_schema(template)
    state = service.store.restore(TwinSchema(name="测试"))
    assert state.signals.keys() == state.connections.keys() == {"a", "b"}
    assert state.connections["a"].online is None
    assert state.signals["b"].value_type == "number"
    assert not service.snapshot()["latest"]


def test_rule_api_and_incident_snapshot(client):
    client.put("/api/schema", json=schema("timeseries_signal").model_dump())
    client.post("/api/nodes", json=dict(node_id="p", type_id="x", name="温度", unit="℃"))
    rule = dict(rule_id="high", node_id="p", name="过热", operator="gt", threshold=60)
    url = "/api/rules/high"
    assert client.put(url, json={**rule, "threshold": False}).status_code == 422
    assert client.put(url, json=rule).is_success
    assert client.put("/api/rules/max", json={**rule, "rule_id": "max", "threshold": 80}).is_success

    def write(value, quality="good"):
        assert client.post("/api/nodes/p/property", json=dict(value=value, quality=quality)).is_success

    write(90)
    write(90)
    assert len(client.get("/api/alerts").json()) == 2
    write(0, "bad")
    assert sum(i["active"] for i in client.get("/api/alerts").json()) == 3
    write(70)
    assert sum(i["active"] for i in client.get("/api/alerts").json()) == 1
    assert client.put(url, json={**rule, "enabled": False, "threshold": 50}).is_success
    write(70)
    assert not any(i["active"] for i in client.get("/api/alerts").json())
    assert client.delete(url).is_success
    assert client.delete(url).status_code == 404
    assert set(client.get("/api/rules").json()) == {"max"}
    tree = client.get("/api/tree").json()
    assert tree["signals"]["p"]["unit"] == "℃"
    assert client.delete("/api/nodes/p", params={"revision": tree["structure_revision"]}).is_success
    assert not client.get("/api/rules").json()
    archived = [i["rule"] for i in client.get("/api/alerts").json() if i["rule"]]
    assert {r["threshold"] for r in archived} == {60, 80}
    assert not client.app.state.service.store.restore(TwinSchema(name="测试")).signals


def test_rule_index_restart_and_isolated_alert_rollback(tmp_path):
    path = str(tmp_path / "state.db")
    store = TwinStore(path)
    svc = build_service(store, schema("timeseries_signal"))
    svc.create_node(node_id="s", type_id="x", name="开关", value_type="boolean")
    rule = AlarmRule(rule_id="r", node_id="s", name="断开", operator="eq", threshold=False)
    with pytest.raises(ValueError):
        svc.put_rule(rule.model_copy(update={"operator": "gt"}))
    svc.put_rule(rule)
    store.close()
    store = TwinStore(path)
    try:
        svc = build_service(store, TwinSchema(name="测试"))
        assert svc.rules() == {"r": rule}
        store.db.execute("""CREATE TRIGGER fail BEFORE INSERT ON incident_rules
                             BEGIN SELECT RAISE(ABORT,'failed'); END""")
        sample = {"s": LatestValue(value=False, collected_at=1)}
        svc.ingest("manual", sample)
        assert not svc.incidents()
        assert svc.history("s", 1) == [sample["s"]]
        assert svc.snapshot()["latest"] == sample
        assert svc.status()["subscribers"]["alerts"]["failed_samples"] == 1
        store.db.execute("DROP TRIGGER fail")
        svc.ingest("manual", sample)
        assert svc.incidents()[0]["topic"] == "rule/r"
    finally:
        store.close()
