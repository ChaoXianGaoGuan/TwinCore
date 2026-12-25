"""结构版本、实例身份和停用信号的跨事务约束。"""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from twin_app.bootstrap import build_service
from twin_app.config import Settings
from twin_app.domain.alerts import AlarmRule
from twin_app.domain.core import Conflict, Relation
from twin_app.domain.ontology import TwinSchema
from twin_app.domain.signals import LatestValue
from twin_app.persistence.store import TwinStore
from twin_app.server import create_app


SCHEMA = TwinSchema(
    name="结构测试", entity_types=[dict(
        type_id="meter", name="仪表",
        capabilities=dict(timeseries_signal="optional", connection_status="optional"),
        properties=[dict(property_id="size", name="直径", value_type="number")],
    )], relation_types=[dict(relation_type_id="link", name="关联")],
)
NODE = dict(node_id="a", type_id="meter", name="电流/电压", value_type="number")


def test_delete_preview_survives_only_unchanged_restarts(tmp_path):
    path = str(tmp_path / "preview.db")
    with closing(TwinStore(path)) as store:
        service = build_service(store, SCHEMA)
        service.create_node(**NODE, connection=True)
        service.create_node(node_id="b", type_id="meter", name="表二")
        ready = service.preview("a")["structure_revision"]
        model = store.model_id
    with closing(TwinStore(path)) as store:
        service = build_service(store, SCHEMA)
        assert store.model_id == model and service.change.revision == 0
        service.ingest("manual", {"a": LatestValue(value=2, collected_at=5)})
        service.update_connections("manual", {"a": True})
        assert service.preview("a")["structure_revision"] == ready
        service.change_relation("r", Relation(relation_id="r", relation_type_id="link",
                                             source_id="a", target_id="b"))
    with closing(TwinStore(path)) as store:
        service = build_service(store, SCHEMA)
        assert service.preview("a")["structure_revision"] == ready + 1
        with pytest.raises(Conflict):
            service.delete("a", ready)
        rule = AlarmRule(node_id="a", rule_id="high", name="过高", operator="gt", threshold=10)
        for update in [rule, rule.model_copy(update={"enabled": False}), None]:
            revision = service.preview("a")["structure_revision"]
            if update:
                service.put_rule(update)
            else:
                service.delete_rule("high")
            assert store.structure_revision == revision + 1
            with pytest.raises(Conflict):
                service.delete("a", revision)
        assert service.preview("a")["relations"] == ["r"]


def test_legacy_revision_upgrade_keeps_model_and_rejects_old_previews(tmp_path):
    path = str(tmp_path / "legacy.db")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE model(id INTEGER PRIMARY KEY, uid TEXT NOT NULL)")
        db.execute("INSERT INTO model VALUES(1,'retained')")
    with closing(TwinStore(path)) as store:
        service = build_service(store, SCHEMA)
        assert store.model_id == "retained"
        for old in (0, 1, 100):
            with pytest.raises(Conflict):
                service.add_batch(store.model_id, old, [], [], [])
        service.create_node(**NODE)
        version = store.structure_revision
        assert 100 < version < 2**53
    with closing(TwinStore(path)) as store:
        assert store.structure_revision == version and store.model_id == "retained"


def test_confirmation_bound_to_model_and_revision():
    draft = TwinSchema(name="结构测试", entity_types=[dict(type_id="meter", name="仪表")])
    with closing(TwinStore(":memory:")) as left, closing(TwinStore(":memory:")) as right:
        a, b = [build_service(store, SCHEMA) for store in (left, right)]
        for service in (a, b):
            service.create_node(node_id="a", name="表", type_id="meter", properties={"size": 2})
        token = a.preview_schema(draft)["confirmation"]
        with pytest.raises(Conflict):
            b.update_schema(draft, token)
        a.update_schema(draft, token)


def test_delete_preview_cannot_be_reused_for_another_model_at_same_revision(client):
    path = "/api/nodes/a"
    with TestClient(create_app(Settings(db=":memory:"))) as other:
        for http in (client, other):
            service = http.app.state.service
            service.update_schema(SCHEMA)
            service.create_node(**NODE)
        client.app.state.service.edit_node("a", name="改名")
        other.app.state.service.put_rule(AlarmRule(node_id="a", rule_id="high", name="高", operator="gt", threshold=10))
        first, second = (http.get(path + "/delete-preview").raise_for_status().json() for http in (client, other))
        assert first["model_id"] != second["model_id"]
        assert first["structure_revision"] == second["structure_revision"]
        params = dict(model_id=first["model_id"], revision=first["structure_revision"])
        assert other.delete(path, params=params).status_code == 409
        assert "high" in other.app.state.service.rules()
        assert client.delete(path, params=params).raise_for_status().json() == ["a"]


def test_conditional_patch_keeps_concurrent_values_and_legacy_clients(client):
    service = client.app.state.service
    service.update_schema(SCHEMA)
    service.create_node(**NODE, properties={"size": 25.4})
    snap = service.snapshot()
    guard = dict(model_id=snap["model_id"], revision=snap["structure_revision"])
    path = "/api/nodes/a"
    for bad in (dict(model_id=guard["model_id"]), dict(revision=1), dict(model_id=None, revision=None),
                dict(guard, revision=True), dict(node_id="renamed")):
        assert client.patch(path, json=bad).status_code == 422
    assert client.patch(path, json=dict(guard, model_id="other", name="错误")).status_code == 409
    client.post(path + "/property", json={"value": 1}).raise_for_status()
    client.patch(path, json=dict(guard, properties={"size": 111})).raise_for_status()
    assert client.patch(path, json=dict(guard, name="旧草稿", properties={"size": 25.4})).status_code == 409
    client.patch(path, json={"name": "兼容改名"}).raise_for_status()
    assert service.snapshot()["property_values"]["a"]["size"] == 111
    before = service.snapshot()
    for fields in ({"node_id": "b"}, {"type_id": "x"}):
        with pytest.raises(Conflict):
            service.edit_node("a", **fields)
    assert service.snapshot() == before


def test_conditional_relation_rule_group_and_creation_cannot_apply_to_another_snapshot(client):
    service = client.app.state.service
    service.update_schema(SCHEMA)

    def guard():
        tree = client.get("/api/tree").raise_for_status().json()
        return dict(model_id=tree["model_id"], revision=tree["structure_revision"])

    base = guard()
    client.post("/api/nodes", params=base, json=NODE).raise_for_status()
    node = dict(NODE, node_id="b", name="电流")
    assert client.post("/api/nodes", params=base, json=node).status_code == 409
    client.post("/api/nodes", json=node).raise_for_status()
    group = dict(guard(), model_id="other", action="create", name="临时分组", members=["a"])
    assert client.post("/api/groups", json=group).status_code == 409
    paths = {
        "/api/relations/link1": dict(relation_id="link1", relation_type_id="link", source_id="a", target_id="b"),
        "/api/rules/high": dict(node_id="a", rule_id="high", name="高", operator="gt", threshold=10),
    }
    for path, body in paths.items():
        snapshot = guard()
        for k, value in snapshot.items():
            assert client.put(path, params={k: value}, json=body).status_code == 422
        assert client.put(path, params=dict(snapshot, model_id="other"), json=body).status_code == 409
        client.put(path, params=snapshot, json=body).raise_for_status()
        current = service.snapshot()
        assert client.put(path, params=snapshot, json=body).status_code == 409
        assert client.delete(path, params=snapshot).status_code == 409
        assert service.snapshot() == current
        client.delete(path, params=guard()).raise_for_status()
        client.put(path, json=body).raise_for_status()
        client.delete(path).raise_for_status()


def test_concurrent_writers_cannot_both_use_one_revision(service):
    service.create_node(node_id="a", type_id="system", name="原名")
    guard = dict(model_id=service.store.model_id, revision=service.store.structure_revision)
    barrier = Barrier(2)

    def edit(name):
        barrier.wait(timeout=5)
        try:
            return service.edit_node("a", name=name, **guard).name
        except Conflict:
            return None

    with ThreadPoolExecutor(2) as pool:
        winners = [name for name in pool.map(edit, ["甲", "乙"]) if name]
    assert winners == [service.snapshot()["nodes"][0].name]
    assert service.store.structure_revision == guard["revision"] + 1


def test_disabled_history_does_not_orphan_quality_alarm(tmp_path):
    path = str(tmp_path / "disabled.db")
    with closing(TwinStore(path)) as store:
        service = build_service(store, SCHEMA)
        service.create_node(**NODE, history={"mode": "disabled"})
        service.ingest("manual", {"a": LatestValue(value=None, quality="bad", collected_at=1)})
    with closing(TwinStore(path)) as store:
        service = build_service(store, SCHEMA)
        assert not service.snapshot()["latest"] and not service.history("a", 1)
        with pytest.raises(Conflict, match="质量告警"):
            service.edit_node("a", signal=False)
        assert service.incidents()[0]["active"] and "a" in service.snapshot()["signals"]
        service.ingest("manual", {"a": LatestValue(value=2, collected_at=2)})
        assert service.incidents()[0]["close_reason"] == "recovered"
    with closing(TwinStore(path)) as store:
        service = build_service(store, SCHEMA)
        service.edit_node("a", signal=False)
        assert not service.snapshot()["signals"]


def test_reject_unroutable_ids_for_new_nodes_only(client):
    service = client.app.state.service
    service.update_schema(SCHEMA)
    before = service.snapshot()
    for key in ("demo/device", ".", "..", "a\\b", "a#b", "a%b", "a?b", "a\nb"):
        assert client.post("/api/nodes", json=dict(NODE, node_id=key)).status_code == 422
        batch = dict(model_id=before["model_id"], revision=before["structure_revision"], entries=[
            dict(node=dict(node_id=k, name="同名/允许", type_id="meter")) for k in ("other", key)
        ])
        assert client.post("/api/model/batch", json=batch).status_code == 422
        with pytest.raises(ValueError, match="标识"):
            service.create_node(**dict(NODE, node_id=key))
    assert service.snapshot() == before
    node = client.post("/api/nodes", json=dict(NODE, node_id="2.温度")).raise_for_status().json()
    assert node["name"] == NODE["name"]
    client.patch("/api/nodes/2.温度", json={"name": "已改名"}).raise_for_status()


@pytest.mark.parametrize("key", ["demo/device", ".", ".."])
def test_query_routes_keep_legacy_node_and_history_keys(tmp_path, key):
    path = str(tmp_path / "route.db")
    with closing(TwinStore(path)) as store:
        service = build_service(store, SCHEMA)
        service.create_node(**NODE)
        with store.db:
            store.db.execute("UPDATE instances SET id=?,body=json_set(body,'$.node_id',?)", (key, key))
            store.db.execute("UPDATE signal_configs SET id=?", (key,))
    params = {"key": key}
    with TestClient(create_app(Settings(db=path))) as http:
        http.patch("/api/nodes", params=params, json={"name": "存量测点"}).raise_for_status()
        assert http.get("/api/nodes/relations", params=params).json() == []
        sample = http.post("/api/nodes/property", params=params, json={"value": 7}).raise_for_status().json()
        query = dict(params, start=0, end=sample["collected_at"] + 1)
        assert http.get("/api/signals/history/range", params=query).json()["items"][0]["value"] == 7
        preview = http.get("/api/nodes/delete-preview", params=params).raise_for_status().json()
        assert preview["ids"] == [key]
        deleted = http.delete("/api/nodes", params=dict(params, revision=preview["structure_revision"]))
        assert deleted.json() == [key]
        assert http.get("/api/signals/history", params=params).json()[0]["value"] == 7
        assert http.app.state.service.store.retired(key)
