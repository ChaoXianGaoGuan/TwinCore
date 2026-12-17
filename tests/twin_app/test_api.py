def test_structure(client):
    root = dict(node_id="a", type_id="system", name="A")
    assert (
        client.post("/api/nodes", json={**root, "source": "kuyuan"}).status_code == 422
    )
    assert client.post("/api/nodes", json=root).status_code == 201
    assert client.post("/api/nodes", json=root).status_code == 409
    assert (
        client.post(
            "/api/nodes", json=dict(name="跨层", parent_id="a", type_id="device")
        ).status_code
        == 201
    )
    schema = client.get("/api/schema").json()
    schema["levels"][0]["name"] = "根"
    assert client.put("/api/schema", json=schema).is_success
    schema["levels"].pop(0)
    assert client.post("/api/schema/validate", json=schema).json()["conflicts"]
    assert client.put("/api/schema", json=schema).status_code == 409
    url = "/api/nodes/a"
    preview = client.get(url + "/delete-preview").json()
    assert client.post(
        "/api/nodes", json=dict(name="子", parent_id="a", type_id="module")
    ).is_success
    assert (
        client.delete(
            url, params={"revision": preview["structure_revision"]}
        ).status_code
        == 409
    )
    updated = client.get(url + "/delete-preview").json()
    assert (
        len(
            client.delete(
                url, params={"revision": updated["structure_revision"]}
            ).json()
        )
        == 3
    )
    assert client.post("/api/nodes", json=root).status_code == 409


def test_websocket(client):
    with client.websocket_connect("/ws/live") as ws:
        first = ws.receive_json()
        client.post("/api/nodes", json={"name": "A", "type_id": "system"})
        assert ws.receive_json()["revision"] > first["revision"]


def test_storage_error(client):
    client.app.state.service.store.db.execute("PRAGMA query_only=ON")
    assert (
        client.post("/api/nodes", json=dict(name="A", type_id="system")).status_code
        == 503
    )
    assert client.get("/api/tree").json()["nodes"] == []
