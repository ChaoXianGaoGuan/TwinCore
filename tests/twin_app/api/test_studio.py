"""两个工作台共用同一 API，图和实例表都根据结构事件重读快照。"""

from fastapi.testclient import TestClient

from scripts.studio_demo import populate
from twin_app.config import Settings
from twin_app.server import create_app


def test_studio_relation_round_trip(tmp_path):
    db = str(tmp_path / "studio.db")
    populate(db)
    settings = Settings(db=db)
    with TestClient(create_app(settings)) as client, client.websocket_connect("/ws/live") as ws:
        assert client.get("/").is_success
        assert ws.receive_json()["kind"] == "resync"
        initial = client.get("/api/tree").json()
        edge = dict(initial["relations"]["mount1"], target_id="h2")
        assert client.put("/api/relations/mount1", json=edge).is_success
        change = ws.receive_json()
        assert change["events"] == [{"type": "relations_changed", "keys": ["mount1"]}]
        snapshot = client.get("/api/tree").json()
        assert snapshot["revision"] == change["revision"]
        assert snapshot["nodes"] == initial["nodes"]
        assert snapshot["relations"]["mount1"] == edge

        pair = dict(relation_id="pair1", relation_type_id="pair", source_id="m1", target_id="m2")
        assert client.put("/api/relations/pair1", json=pair).is_success
        assert ws.receive_json()["kind"] == "relations"
        reverse = dict(pair, relation_id="pair2", source_id="m2", target_id="m1")
        assert client.put("/api/relations/pair2", json=reverse).status_code == 409
        assert client.delete("/api/relations/pair1").is_success
        assert ws.receive_json()["events"][0]["keys"] == ["pair1"]

    with TestClient(create_app(settings)) as client:
        restored = client.get("/api/tree").json()
        assert restored["relations"]["mount1"] == edge
        assert "pair1" not in restored["relations"]
        assert "pair2" not in restored["relations"]


def test_studio_empty_model_to_subtree_preview(tmp_path):
    settings = Settings(db=str(tmp_path / "empty.db"))
    with TestClient(create_app(settings)) as client:
        schema = client.get("/api/tree").json()["template"]
        device = dict(type_id="device", name="设备", capabilities={"timeseries_signal": "optional"},
                      properties=[dict(property_id="slot", name="位置", value_type="text")])
        schema["entity_types"].append(device)
        schema["relation_types"].append(dict(relation_type_id="mount", name="安装于", directed=True,
                                             inverse_name="承载", source_types=["device"], target_types=["device"]))
        preview = client.post("/api/schema/validate", json=schema).json()
        assert not preview["conflicts"]
        assert client.put("/api/schema", params={"confirmation": preview["confirmation"]}, json=schema).is_success
        root = client.post("/api/nodes", json=dict(type_id="device", name="平台")).json()["node_id"]
        child = client.post("/api/nodes", json=dict(
            type_id="device", name="功率计", parent_id=root, value_type="number", unit="mW",
            history={"mode": "on_change"}, properties={"slot": "A"})).json()["node_id"]
        path = f"/api/nodes/{child}"
        assert client.post(path + "/property", json=dict(value=65.2, quality="good")).is_success
        edge = dict(relation_id="m", relation_type_id="mount", source_id=child, target_id=root,
                    evidence="装配记录", verification="confirmed")
        assert client.put("/api/relations/m", json=edge).is_success
        assert client.patch(path, json=dict(parent_id=None, properties={"slot": "B"})).is_success
        device["properties"] = []
        removal = client.post("/api/schema/validate", json=schema).json()["removed"][0]
        assert removal["ids"] == [child] and removal["name"] == "位置"

    with TestClient(create_app(settings)) as client:
        tree = client.get("/api/tree").json()
        assert tree["property_values"][child]["slot"] == "B"
        assert tree["relations"]["m"] == edge
        assert tree["signals"][child]["history"]["mode"] == "on_change"
        assert next(n for n in tree["nodes"] if n["node_id"] == child)["parent_id"] is None
        preview = client.get(path + "/delete-preview").json()
        assert preview["ids"] == [child] and preview["relations"] == ["m"]
        assert client.delete(path, params={"revision": preview["structure_revision"]}).is_success
        remaining = client.get("/api/tree").json()
        assert [n["node_id"] for n in remaining["nodes"]] == [root]
        assert not remaining["relations"]
