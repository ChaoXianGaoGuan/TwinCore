import time

from fastapi.testclient import TestClient

from twin_app.config import Settings
from twin_app.server import create_app
from twin_app.domain.signals import LatestValue


def test_capture_range_and_active_alerts(client, example):
    assert client.put("/api/schema", json=example.model_dump()).is_success
    assert client.post("/api/nodes", json=dict(type_id="signal", node_id="p", name="功率")).is_success
    service = client.app.state.service
    # 在测试专用库预置按秒采样，用真实 API 检查早于旧接口窗口的数据。
    store = service.store
    with store.db:
        store.db.executemany("INSERT INTO samples(node,body) VALUES('p',?)",
                             [(LatestValue(value=i, collected_at=i).model_dump_json(),) for i in range(3600)])
    url = "/api/signals/p/history/range"
    rows = client.get(url, params=dict(start=600, end=1200)).json()
    assert not rows["truncated"] and [r["value"] for r in rows["items"]] == list(range(600, 1200))
    assert client.get(url, params=dict(start=0, end=3, limit=2)).json()["truncated"]
    assert client.get(url, params=dict(start=10, end=10)).status_code == 422
    assert client.get(url, params=dict(start=10, end=11, limit=10001)).status_code == 422
    assert client.get("/api/signals/p/history?limit=1").json()[0]["value"] == 3599
    start = time.time()
    rule = dict(rule_id="high", node_id="p", name="过高", operator="gt", threshold=5)
    assert client.put("/api/rules/high", json=rule).is_success
    assert client.post("/api/nodes/p/property", json={"value": 9}).is_success
    with store.db:
        store.db.executemany("INSERT INTO incidents(topic,message,created,active) VALUES('old','old',?,0)",
                             [(time.time(),)] * 120)
    alarm = client.get("/api/alerts/active").json()["items"][0]
    assert alarm["node_id"] == "p" and alarm["rule_id"] == "high"
    assert client.post(f"/api/alerts/{alarm['id']}/ack").is_success
    assert client.get("/api/alerts/active").json()["items"][0]["acknowledged"]
    assert client.post("/api/nodes/p/property", json={"value": 0}).is_success
    assert client.get("/api/alerts/active").json()["total"] == 0
    marks = client.get("/api/alerts/range", params=dict(start=start, end=time.time()+1)).json()
    assert any(m["id"] == alarm["id"] for m in marks["items"])


def test_range_memory_late_and_duplicate_times(example):
    with TestClient(create_app(Settings(db=":memory:"))) as c:
        c.put("/api/schema", json=example.model_dump()).raise_for_status()
        c.post("/api/nodes", json=dict(type_id="signal", node_id="p", name="功率")).raise_for_status()
        for v, at in [(1, 2), (2, 1), (3, 2)]:
            c.post("/api/samples/batch", json=dict(
                source_id="manual", samples={"p": dict(value=v, collected_at=at)})).raise_for_status()
        rows = c.get("/api/signals/p/history/range?start=1&end=3").json()["items"]
        assert [(r["value"], r["late"]) for r in rows] == [(2, True), (1, False), (3, False)]
        assert c.get("/api/signals/p/history/range?start=3&end=4").json()["items"] == []
