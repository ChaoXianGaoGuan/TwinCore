"""验证心跳、故障隔离与恢复，不依赖实际等待和本机磁盘状态。"""

from types import SimpleNamespace

from twin_app.domain.signals import LatestValue


def test_heartbeat_deadline_is_monotonic_and_per_source(client, monkeypatch):
    clock = [0]
    monkeypatch.setattr("twin_app.application.service.time",
                        SimpleNamespace(monotonic=lambda: clock[0], time=lambda: 1000 - clock[0]))
    svc = client.app.state.service
    url = "/api/sources/test/status"
    for invalid in (0, -1, True):
        assert client.put(url, json={"error": None, "timeout_seconds": invalid}).status_code == 422
    with client.websocket_connect("/ws/live") as ws:
        ws.receive_json()
        for clock[0] in (0, 7):
            assert client.put(url, json={"error": None, "timeout_seconds": 10}).is_success
            frame = ws.receive_json()
            assert frame["events"][0]["source"]["last_success_at"] == 1000 - clock[0]
    svc.report("once", None)
    clock[0] = 16
    svc.check_sources()
    assert not svc.incidents()
    clock[0] = 17
    svc.check_sources()
    rev = svc.change.revision
    svc.check_sources()
    assert rev == svc.change.revision
    tree = client.get("/api/tree").json()
    assert tree["health"]["sources"]["test"]["timed_out"]
    assert tree["source_errors"] == {"once": None, "test": "采集报告超时"}
    event, = svc.incidents()
    assert event["active"] and event["topic"] == "source/test"
    svc.report("test", "上游异常", 10)
    assert svc.status()["sources"]["test"].last_success_at == 993
    assert any(e["active"] for e in svc.incidents())
    svc.report("test", None, 10)
    assert not any(e["active"] for e in svc.incidents())


def test_timeout_rechecks_failed_condition_only(service):
    service.report("device", None, 5)
    service._deadlines["device"] = 0
    service.store.db.execute("PRAGMA query_only=ON")
    service.check_sources()
    assert service.status()["subscribers"]["upstream_alerts"]["pending"] == ["device"]
    service.store.db.execute("PRAGMA query_only=OFF")
    service.report("other", None)
    service.check_sources()
    assert service.status()["subscribers"]["upstream_alerts"]["pending"] == []
    assert service.incidents()[0]["topic"] == "source/device"


def test_skipped_work_and_unrelated_readings_do_not_clear_failure(service):
    for key in "ab":
        service.create_node(node_id=key, name=key, type_id="signal")
    service.edit_node("b", history={"mode": "disabled"})

    def send(k, t, quality="good"):
        service.ingest("manual", {k: LatestValue(value=1, quality=quality, collected_at=t)})

    db = service.store.db
    db.execute("PRAGMA query_only=ON")
    send("a", 2, "bad")
    db.execute("PRAGMA query_only=OFF")
    send("a", 1)  # 全量保存允许迟到样本，告警不能以此证明恢复。
    assert service.status()["subscribers"]["alerts"]["healthy"] is False
    db.execute("PRAGMA query_only=ON")
    send("a", 3, "bad")
    db.execute("PRAGMA query_only=OFF")
    send("b", 4)
    status = service.status()["subscribers"]
    assert status["history"]["healthy"] is False
    assert status["alerts"]["healthy"] and status["alerts"]["pending"] == ["a"]
    send("a", 5, "bad")
    assert service.status()["subscribers"]["alerts"]["pending"] == ["a"]
    send("a", 6)
    status = service.status()["subscribers"]
    assert status["history"]["healthy"] and status["history"]["failed_samples"] == 2
    assert not status["alerts"]["pending"]
    assert status["alerts"]["failure_count"] == 2


def test_failure_recovery_frames_and_rotating_log(client, tmp_path):
    """订阅者状态随原有帧发送，刷新也能读到；诊断日志不含触发器原文。"""
    from twin_app.domain.ontology import TwinSchema

    svc = client.app.state.service
    svc.update_schema(TwinSchema(name="示例", entity_types=[
        dict(type_id="point", name="测点", capabilities={"timeseries_signal": "required"})
    ]))
    svc.create_node(node_id="p", name="功率", type_id="point")
    db = svc.store.db
    with client.websocket_connect("/ws/live") as ws:
        ws.receive_json()
        db.execute("""CREATE TRIGGER fail BEFORE INSERT ON samples
                      BEGIN SELECT RAISE(ABORT,'private trigger message'); END""")
        svc.ingest("manual", {"p": LatestValue(value=99, collected_at=1)})
        frame = ws.receive_json()
        assert frame["subscribers"]["history"]["healthy"] is False
        assert frame["events"][-1]["type"] == "subscriber_failed"
        assert client.get("/api/tree").json()["health"]["subscribers"]["history"]["failed_samples"] == 1
        db.execute("DROP TRIGGER fail")
        svc.ingest("manual", {"p": LatestValue(value=98, collected_at=2)})
        assert ws.receive_json()["events"][-1]["type"] == "subscriber_recovered"
    log = (tmp_path / "api.platform.log").read_text(encoding="utf-8")
    assert "history failed" in log and "history recovered" in log
    assert "private trigger message" not in log
