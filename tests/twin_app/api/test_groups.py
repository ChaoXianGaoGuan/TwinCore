"""独立组合、监测关系和事务边界的接口回归。"""

from fastapi.testclient import TestClient

from twin_app.config import Settings
from twin_app.server import create_app


def snapshot(client):
    return client.get("/api/tree").json()


def setup_model(client):
    schema = snapshot(client)["template"]
    schema["entity_types"].append(dict(type_id="x", name="器件", capabilities={"timeseries_signal": "optional"}))
    assert client.put("/api/schema", json=schema).is_success
    for key in ("a", "b"):
        assert client.post("/api/nodes", json=dict(node_id=key, name="同名", type_id="x")).is_success
    return schema


def organize(client, action, **fields):
    revision = snapshot(client)["structure_revision"]
    return client.post("/api/groups", json=dict(action=action, revision=revision, **fields))


def test_group_lifecycle_and_rollback(tmp_path):
    settings = Settings(db=str(tmp_path / "groups.sqlite3"))
    with TestClient(create_app(settings)) as client:
        setup_model(client)
        root = organize(client, "create", name="光路", members=["a", "b"]).json()["group_id"]
        nested = organize(client, "create", name="光路", parent_group_id=root, members=["b"]).json()["group_id"]
        sub = organize(client, "create", name="空组", parent_group_id=nested).json()["group_id"]
        before = snapshot(client)
        assert organize(client, "move", members=["a", root], parent_group_id=sub).status_code == 422
        assert organize(client, "create", name="失败", members=["a", "missing"]).status_code == 404
        assert snapshot(client)["structure_revision"] == before["structure_revision"]
        assert snapshot(client)["nodes"] == before["nodes"]
        assert organize(client, "dissolve", group_id=nested).is_success
        stale = dict(action="dissolve", group_id=root, revision=before["structure_revision"])
        assert client.post("/api/groups", json=stale).status_code == 409
        assert organize(client, "edit", group_id=root, name="光功率", description="光路").is_success
    with TestClient(create_app(settings)) as client:
        tree = snapshot(client)
        groups = {g["group_id"]: g for g in tree["groups"]}
        assert groups[sub]["parent_group_id"] == root and groups[root]["name"] == "光功率"
        assert {n["group_id"] for n in tree["nodes"]} == {root}
        assert organize(client, "dissolve", group_id=root).is_success
        assert all(n["group_id"] is None for n in snapshot(client)["nodes"])


def test_shared_measurement_and_deletion(client):
    schema = setup_model(client)
    point = dict(node_id="p", type_id="x", name="功率", target_id="a", value_type="number")
    assert client.post("/api/nodes", json=point).is_success
    assert client.patch("/api/nodes/p", json={"signal": False}).status_code == 422
    edge = dict(relation_id="e", source_id="p", target_id="b", relation_type_id="measurement")
    for source in ("b", "a"):
        assert client.put("/api/relations/e", json=dict(edge, source_id=source)).status_code == 422
    assert client.put("/api/relations/e", json=edge).is_success
    schema["relation_types"][0]["name"] = "自定义"
    assert client.put("/api/schema", json=schema).is_success
    assert client.post("/api/nodes/p/property", json={"value": 15}).is_success
    assert organize(client, "create", name="跨组", members=["p"]).is_success
    assert snapshot(client)["latest"]["p"]["value"] == 15
    preview = client.get("/api/nodes/a/delete-preview").json()
    assert preview["ids"] == ["a"] and preview["shared"] == ["p"]
    revision = preview["structure_revision"]
    assert client.delete(f"/api/nodes/a?revision={revision}&points=b").status_code == 409
    assert client.delete(f"/api/nodes/a?revision={revision}").json() == ["a"]
    preview = client.get("/api/nodes/b/delete-preview?points=p").json()
    assert preview["shared"] == [] and preview["relations"] == ["e"]
    assert client.delete("/api/nodes/b", params=dict(revision=preview["structure_revision"], points="p")).json() == ["b", "p"]
    assert not snapshot(client)["nodes"]
    assert client.post("/api/nodes", json=dict(node_id="p", type_id="x", name="旧标识")).status_code == 409
    assert client.app.state.service.store.history("p", 1)


def test_semantic_preview_and_atomic_creation(client):
    schema = setup_model(client)
    kind = dict(relation_type_id="extra", name="额外")
    schema["relation_types"].append(kind)
    assert client.put("/api/schema", json=schema).is_success
    edge = dict(relation_id="e", relation_type_id="extra", source_id="a", target_id="b")
    assert client.put("/api/relations/e", json=edge).is_success
    kind["semantic"] = "measurement"
    assert client.post("/api/schema/validate", json=schema).json()["conflicts"]
    assert client.delete("/api/relations/e").is_success
    assert client.put("/api/schema", json=schema).is_success
    point = dict(node_id="p", type_id="x", name="功率", target_id="a", value_type="number")
    assert client.post("/api/nodes", json=point).status_code == 409
    assert len(snapshot(client)["nodes"]) == 2
    assert client.post("/api/nodes", json=dict(point, measurement_type="extra")).is_success
    kind["directed"] = False
    assert client.put("/api/schema", json=schema).status_code == 422


def test_default_type_stays_deleted(tmp_path):
    settings = Settings(db=str(tmp_path / "empty.sqlite3"))
    with TestClient(create_app(settings)) as client:
        assert client.put("/api/schema", json={"name": "空白"}).is_success
    with TestClient(create_app(settings)) as client:
        assert snapshot(client)["template"]["relation_types"] == []
