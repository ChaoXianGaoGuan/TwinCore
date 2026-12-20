from fastapi.testclient import TestClient
from twin_app.config import Settings
from twin_app.server import create_app


def test_offline_restart(tmp_path):
    path = tmp_path / "offline.db"
    app = create_app(Settings(db=str(path)))
    assert not path.exists()
    entity_types = [
        dict(type_id=f"L{i}", name=name)
        for i, name in enumerate(["园区", "楼栋", "楼层", "房间", "温度"])
    ]
    entity_types[-1]["capabilities"] = {"timeseries_signal": "required"}
    with TestClient(app) as client:
        assert client.put(
            "/api/schema", json=dict(name="建筑", entity_types=entity_types)
        ).is_success
        parent = None
        for level in entity_types:
            node = client.post(
                "/api/nodes",
                json=dict(
                    type_id=level["type_id"], name=level["name"], parent_id=parent
                ),
            ).json()
            parent = node["node_id"]
        url = f"/api/nodes/{parent}/property"
        assert client.post(url, json={"value": True}).status_code == 422
        assert client.post(url, json={"value": 23.5}).is_success
    with TestClient(app) as client:
        tree = client.get("/api/tree").json()
        assert tree["template"]["name"] == "建筑"
        assert len(tree["nodes"]) == 5
        assert tree["latest"][parent]["value"] == 23.5
        assert client.get(f"/api/signals/{parent}/history").json()[0]["value"] == 23.5
