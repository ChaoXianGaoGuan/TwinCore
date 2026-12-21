import sqlite3

import pytest
from fastapi.testclient import TestClient

from twin_app.config import Settings
from twin_app.server import create_app


URL = "/api/alerts/history"


def prepare(c, example):
    c.put("/api/schema", json=example.model_dump()).raise_for_status()
    c.post("/api/nodes", json=dict(node_id="p", type_id="signal", name="温度")).raise_for_status()
    rule = dict(rule_id="high", name="高温", node_id="p", operator="gt", threshold=60)
    c.put("/api/rules/high", json=rule).raise_for_status()
    c.post("/api/nodes/p/property", json={"value": 65}).raise_for_status()
    return rule


def test_ack_recover_restart(tmp_path, example):
    config = Settings(db=str(tmp_path / "alarm.db"))
    with TestClient(create_app(config)) as c:
        prepare(c, example)
        event = c.get(URL).json()["items"][0]
        ack = f"/api/alerts/{event['id']}/ack"
        c.post(ack).raise_for_status()
        a = c.get(URL, params=dict(active=True, acknowledged=True)).json()["items"][0]
        assert a["acknowledged_at"] >= a["created"] and a["recovered_at"] is None
        c.post("/api/nodes/p/property", json={"value": 50}).raise_for_status()
        c.post(ack).raise_for_status()
    with TestClient(create_app(config)) as c:
        b = c.get(URL, params=dict(node_id="p", rule_id="high", active=False)).json()["items"][0]
        assert b["acknowledged_at"] == a["acknowledged_at"] <= b["recovered_at"]
        assert b["close_reason"] == "recovered" and b["sample"]["value"] == 65
        assert not c.get(URL, params=dict(acknowledged=False)).json()["items"]


@pytest.mark.parametrize("reason", ["rule_changed", "rule_disabled", "rule_deleted", "node_deleted"])
def test_closed_snapshot_and_late_ack(client, example, reason):
    rule = prepare(client, example)
    if reason == "rule_deleted":
        client.delete("/api/rules/high").raise_for_status()
    elif reason == "node_deleted":
        preview = client.get("/api/nodes/p/delete-preview").json()
        client.delete("/api/nodes/p", params={"revision": preview["structure_revision"]}).raise_for_status()
    else:
        change = {"enabled": False} if reason == "rule_disabled" else {"threshold": 70}
        client.put("/api/rules/high", json=rule | change).raise_for_status()
    params = dict(node_id="p", rule_id="high", active=False)
    event, = client.get(URL, params=params).json()["items"]
    assert client.get(f"/api/alerts/{event['id']}").json() == event
    assert client.get("/api/alerts/9999").status_code == 404
    assert event["close_reason"] == reason and event["acknowledged_at"] is None
    assert event["sample"]["value"] == 65 and event["rule"]["threshold"] == 60
    client.post(f"/api/alerts/{event['id']}/ack").raise_for_status()
    updated, = client.get(URL, params=params).json()["items"]
    assert updated["acknowledged_at"] >= updated["recovered_at"] == event["recovered_at"]


def test_old_db_cursor_and_filters(tmp_path):
    path = str(tmp_path / "legacy.db")
    db = sqlite3.connect(path)
    with db:
        db.execute("CREATE TABLE incidents(id INTEGER PRIMARY KEY,topic TEXT,message TEXT,created REAL,"
                   "active INTEGER DEFAULT 1,acknowledged INTEGER DEFAULT 0)")
        db.executemany("INSERT INTO incidents VALUES(?, 'value/p', '旧事件', ?,0,1)",
                       [(i, i // 2) for i in range(1, 150)])
    db.close()
    with TestClient(create_app(Settings(db=path))) as c:
        params = dict(start=2, end=70, node_id="p", acknowledged=True, active=False, limit=13)
        page = c.get(URL, params=params).json()
        assert page["items"][0]["recovered_at"] is page["items"][0]["acknowledged_at"] is None
        db = c.app.state.service.store.db
        with db:
            db.execute("INSERT INTO incidents(topic,message,created,active,acknowledged) VALUES('value/p','新',5,0,1)")
        assert c.get(URL, params=params | dict(cursor=page["next_cursor"], node_id="q")).status_code == 422
        ids = []
        while True:
            ids.extend(a["id"] for a in page["items"])
            if not page["next_cursor"]:
                break
            page = c.get(URL, params=params | dict(cursor=page["next_cursor"])).json()
        assert ids == list(range(139, 3, -1))
        assert c.get(URL, params=dict(cursor="bad")).status_code == 422
        assert c.get(URL, params=dict(start=3, end=3)).status_code == 422
        assert len(c.get("/api/alerts").json()) == 100
