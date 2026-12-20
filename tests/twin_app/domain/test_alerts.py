def test_ack_and_recovery(client):
    client.put(
        "/api/schema",
        json={
            "name": "测试",
            "entity_types": [dict(type_id="x", name="X", capabilities={"timeseries_signal": "required"})],
        },
    )
    client.post("/api/nodes", json=dict(node_id="s", name="温度", type_id="x"))

    def write(q):
        assert client.post(
            "/api/nodes/s/property", json=dict(value=1, quality=q)
        ).is_success

    write("bad")
    write("bad")
    (alert,) = client.get("/api/alerts").json()
    assert client.post(f"/api/alerts/{alert['id']}/ack").is_success
    write("good")
    write("stale")
    new, old = client.get("/api/alerts").json()
    assert new["active"] and not old["active"] and old["acknowledged"]
