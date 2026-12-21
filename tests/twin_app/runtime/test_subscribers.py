"""隔离验证使用临时库和故障注入，不依赖本机真实剩余空间。"""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from twin_app.domain.alerts import AlarmRule
from twin_app.config import Settings
from twin_app.events.contracts import Change, SamplesUpdated
from twin_app.runtime.monitor import StorageMonitor
from twin_app.domain.ontology import TwinSchema
from twin_app.server import create_app
from twin_app.domain.signals import LatestValue


def prepare(service):
    service.update_schema(TwinSchema(
        name="试验", entity_types=[dict(type_id="x", name="读数", capabilities={"timeseries_signal": "required"})]
    ))
    for key in "ab":
        service.create_node(node_id=key, name=key, type_id="x")
    service.put_rule(AlarmRule(
        rule_id="high", node_id="a", name="超温", operator="gt", threshold=60
    ))


def test_history_batch_rollback_and_recovery(service):
    prepare(service)
    db = service.store.db
    db.execute("""CREATE TRIGGER fail BEFORE INSERT ON samples WHEN new.node='b'
                  BEGIN SELECT RAISE(ABORT,'failed'); END""")
    batch = {k: LatestValue(value=90, collected_at=1) for k in "ab"}
    assert service.ingest("manual", batch) == 0
    assert service.snapshot()["latest"] == batch
    assert not service.history("a", 1) and not service.history("b", 1)
    event, = service.incidents()
    assert event["active"] and event["rule"]["rule_id"] == "high"
    status = service.status()["subscribers"]
    assert status["alerts"]["healthy"]
    assert status["history"]["healthy"] is False
    assert status["history"]["failed_samples"] == 2
    db.execute("DROP TRIGGER fail")
    service.ingest("manual", {"a": LatestValue(value=10, collected_at=2)})
    recovered = service.status()["subscribers"]["history"]
    assert recovered["healthy"] and recovered["last_success"]
    assert recovered["failure_count"] == 1 and recovered["last_failure"]
    assert len(service.history("a", 10)) == 1
    assert not service.incidents()[0]["active"]


def test_order_isolation_and_read_only_batch(service):
    prepare(service)
    seen = []

    def broken(event):
        event.samples["a"] = None

    service.subscribe(SamplesUpdated, "broken", broken)
    service.subscribe(SamplesUpdated, "collector", lambda event: seen.append(event.samples["a"].value))
    service.subscribe(Change, "versions", lambda event: seen.append(event.kind))
    with pytest.raises(ValueError):
        service.subscribe(Change, "collector", seen.append)
    with pytest.raises(ValueError):
        service.ingest("manual", {"a": LatestValue(value=True, collected_at=0)})
    assert seen == []
    service.ingest("manual", {"a": LatestValue(value=45, collected_at=1)})
    assert seen == [45, "samples"]
    assert service.status()["subscribers"]["broken"]["last_error"] == "TypeError"


def test_concurrent_dispatch_matches_history(service):
    prepare(service)
    seen = []
    service.subscribe(SamplesUpdated, "observe", lambda event: seen.append(event.samples["a"]))

    def add(i):
        service.ingest("manual", {"a": LatestValue(value=i, collected_at=i)})

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(add, range(30)))
    assert len(seen) == 30
    assert seen == service.history("a", 30)
    # 线程获取写锁的顺序不确定，迟到样本进入历史但不能覆盖实时值。
    assert service.snapshot()["latest"]["a"] == max(seen, key=lambda sample: sample.collected_at)


def test_api_failure_is_visible(client):
    service = client.app.state.service
    prepare(service)
    response = client.get("/api/status").json()
    assert response["storage"]["database_bytes"] > 0
    assert response["subscribers"]["history"]["healthy"] is None
    service.store.db.execute("PRAGMA query_only=ON")
    assert client.post("/api/nodes/a/property", json={"value": 95}).is_success
    status = client.get("/api/status").json()["subscribers"]
    assert status["websocket"]["healthy"]
    for key in ("history", "alerts"):
        assert status[key]["last_error"] == "SQLITE_READONLY"
        assert status[key]["failure_count"] == status[key]["failed_samples"] == 1


def test_storage_alert_isolated_from_host(tmp_path, disk_space):
    """用同一临时库重启，验证低空间告警随模拟容量变化且不会重复创建。"""
    settings = Settings(db=str(tmp_path / "storage.db"))
    for free, level in [(64, "normal"), (12, "notice"), (64, "normal")]:
        disk_space.free = free * 1024**3
        with TestClient(create_app(settings)) as client:
            assert client.get("/api/status").json()["storage"]["level"] == level
            events = client.get("/api/alerts").json()
            assert [e["topic"] for e in events if e["active"]] == (
                ["system/storage"] if level == "notice" else []
            )
    assert len(events) == 1


@pytest.mark.parametrize("free,level", [
    (0, "critical"), (1, "warning"), (5, "notice"), (20, "normal")
])
def test_storage_thresholds(tmp_path, monkeypatch, free, level):
    path = tmp_path / "db.sqlite3"
    path.write_bytes(b"test")

    def usage(directory):
        assert directory == tmp_path
        return SimpleNamespace(total=100 * 1024**3, free=free * 1024**3)

    monkeypatch.setattr("twin_app.runtime.monitor.shutil.disk_usage", usage)
    status = StorageMonitor(str(path), Settings().disk_thresholds).measure()
    assert status["level"] == level and status["database_bytes"] == 4


def test_storage_settings_and_probe_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("TWIN_DISK_THRESHOLDS_GIB", "0.2,1,2")
    limits = Settings.from_env().disk_thresholds
    assert limits == (0.2, 1, 2)
    assert StorageMonitor(":memory:", limits).measure()["level"] == "memory"
    assert StorageMonitor(str(tmp_path / "missing"), limits).measure()["level"] == "unknown"
    monkeypatch.setenv("TWIN_DISK_THRESHOLDS_GIB", "3,2,1")
    with pytest.raises(ValueError):
        Settings.from_env()


def test_reentrant_write_cannot_reorder_events(service):
    prepare(service)
    seen = []

    def recursive(event):
        service.ingest("manual", {"a": LatestValue(value=99, collected_at=2)})

    service.subscribe(SamplesUpdated, "recursive", recursive)
    service.subscribe(SamplesUpdated, "observer", lambda e: seen.append(e.samples["a"].value))
    service.ingest("manual", {"a": LatestValue(value=25, collected_at=1)})
    assert seen == [25]
    assert service.status()["subscribers"]["recursive"]["failure_count"] == 1
    assert [s.value for s in service.history("a", 10)] == [25]
