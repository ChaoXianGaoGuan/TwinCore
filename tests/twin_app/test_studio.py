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
