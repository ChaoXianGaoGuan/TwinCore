"""验证连接器、模型、历史查询和告警标记在两个时间基准下的一致性。"""

import json
import sqlite3
from types import SimpleNamespace

import pytest

from connectors.kuyuan.collect import read_samples, source_seconds
from twin_app.bootstrap import build_service
from twin_app.domain.signals import LatestValue
from twin_app.persistence.store import TwinStore


def test_connector_clock_contract():
    assert source_seconds("2026-12-16T12:00:03+08:00") == source_seconds("2026-12-16T04:00:03Z")
    for raw in ("1700000001000", 1700000001000, "1700000001", 1700000001):
        assert source_seconds(raw) == 1700000001
    for raw in ("2026-12-16T04:00:03", "", "unknown", None, float("inf"), True):
        assert source_seconds(raw) is None
    row = dict(signalId="a", ok=True, value=4, at="2026-12-16T04:00:03Z")
    upstream = SimpleNamespace(get_signals=lambda _: [row])
    def read(**options):
        return read_samples(upstream, {"a": "p"}, set(), **options)["p"]
    assert read()["observation_id"] is None
    assert read(unique_source_time=True)["observation_id"].startswith("time:")
    row.update(sampleId=0, stale=True)
    assert read()["observation_id"] == "id:0" and read()["quality"] == "stale"


def test_delay_alignment_and_alarm_mark(client, example):
    service = client.app.state.service
    service.update_schema(example)
    for key in ("p", "q"):
        service.create_node(node_id=key, name=key, type_id="signal")
    client.put("/api/rules/high", json=dict(rule_id="high", name="高", node_id="p",
                                            operator="gt", threshold=5)).raise_for_status()
    def send(samples):
        return client.post("/api/samples/batch", json=dict(source_id="manual", samples=samples))
    def row(source, value):
        return dict(value=value, collected_at=200, source_at=source)
    assert send({"p": row("123", 4)}).status_code == 422
    send({"p": row(10, 7), "q": row(12, 1)}).raise_for_status()
    send({"p": row(8, 2)}).raise_for_status()
    assert service.snapshot()["latest"]["p"].value == 7
    query = dict(node_ids=["p", "q"], start=8, end=13)
    series = client.post("/api/history/trends", json=query).json()
    assert [(r["timeline_at"], r["late"]) for r in series["p"]["items"]] == [(8, True), (10, False)]
    assert series["q"]["items"][0]["timeline_at"] == 12
    assert series["p"]["stats"]["max"] == {"value": 7, "at": 10}
    assert not client.get("/api/signals/p/history/range?start=199&end=201").json()["items"]
    marks = client.get("/api/alerts/range?start=8&end=13").json()["items"]
    assert len(marks) == 1 and marks[0]["mark_at"] == 10 and marks[0]["created"] > 200
    assert client.get("/api/alerts/active").json()["total"] == 1
    page = dict(node_id="p", start=8, end=13, limit=1)
    first = client.post("/api/history/records", json=page).json()
    assert first["items"][0]["timeline_at"] == 10
    second = client.post("/api/history/records", json=dict(page, cursor=first["next_cursor"])).json()
    assert second["items"][0]["timeline_at"] == 8


@pytest.mark.parametrize("mode", ["all", "interval", "on_change", "disabled"])
def test_quality_transition(service, mode):
    policy = dict(mode=mode)
    if mode == "interval":
        policy["interval_seconds"] = 100
    service.create_node(node_id="p", name="功率", type_id="signal", history=policy)
    for at, capture, quality in [(1, 2, "good"), (1, 3, "stale"), (1, 4, "stale"), (5, 6, "good")]:
        service.ingest("manual", {"p": LatestValue(source_at=at, collected_at=capture, value=3, quality=quality)})
    samples = service.history("p", 10)
    assert [s.timeline_at for s in samples] == ([] if mode == "disabled" else [1, 3, 5])
    assert not service.incidents()[0]["active"]
    assert service.incidents()[0]["sample"]["source_at"] == 1


def test_identity_retry_restart_and_independent_equal_values(service, example):
    service.create_node(node_id="p", name="P", type_id="signal")
    def send(at, collected, identity):
        service.ingest("manual", {"p": LatestValue(source_at=at, collected_at=collected,
                                                   value=2, observation_id=identity)})
    send(0, 1, "a")
    send(0, 2, "a")
    assert service.snapshot()["latest"]["p"].collected_at == 2
    send(0, 3, "b")
    send(1, 4, None)
    send(1, 5, None)
    service = build_service(service.store, example)
    send(0, 6, "a")
    assert [r.collected_at for r in service.history("p", 10)] == [1, 3, 4, 5]
    service.edit_node("p", history={"mode":"interval", "interval_seconds":10})
    send(2, 50, "c")
    send(11, 51, "d")
    assert service.history("p", 1)[0].source_at == 11
    assert len(service.history("p", 10)) == 5


def test_legacy_clock_upgrade(tmp_path):
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.executescript("""CREATE TABLE samples(seq INTEGER PRIMARY KEY,node TEXT,body TEXT,late INTEGER);
                        CREATE TABLE incident_samples(id INTEGER PRIMARY KEY,body TEXT);""")
    value = json.dumps(dict(source_at="1970-01-01T00:00:00Z", collected_at=10, value=0, quality="good"))
    db.execute("INSERT INTO samples VALUES(1,'p',?,0)", (value,))
    db.execute("INSERT INTO incident_samples VALUES(1,?)", (value,))
    db.commit()
    db.close()
    for _ in range(2):
        store = TwinStore(path)
        try:
            assert store.latest("p").observed_at == 0
            assert store.db.execute("SELECT timeline_at FROM incident_samples").fetchone()[0] == 0
            assert store.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            store.close()


def test_repeated_stale_does_not_hide_delayed_recovery(service):
    service.create_node(node_id="p", name="P", type_id="signal")
    for capture in (10, 20):
        service.ingest("manual", {"p": LatestValue(value=1, source_at=2, collected_at=capture, quality="stale")})
    assert service.snapshot()["latest"]["p"].collected_at == 20
    service.ingest("manual", {"p": LatestValue(value=2, source_at=15, collected_at=25)})
    assert service.snapshot()["latest"]["p"].value == 2
    assert [row.timeline_at for row in service.history("p", 10)] == [10, 15]
    assert not service.incidents()[0]["active"]
