"""通过真实应用装配验证业务事件、派生事件和单人 WebSocket。"""

import asyncio

from twin_app.domain.alerts import AlarmRule
from twin_app.bootstrap import build_service
from twin_app.events.bus import EventBus
from twin_app.events.contracts import AlarmChanged, Change, SamplesUpdated, SubscriberChanged
from twin_app.runtime.gateway import LiveGateway
from twin_app.domain.ontology import TwinSchema
from twin_app.domain.signals import LatestValue, is_late
from twin_app.persistence.store import TwinStore


def setup_signal(service):
    """创建一条阈值为 60 的规则。"""
    service.update_schema(TwinSchema(name="实验室", entity_types=[
        dict(type_id="sensor", name="测点", capabilities={"timeseries_signal": "required"})
    ]))
    service.create_node(node_id="p", type_id="sensor", name="温度")
    service.put_rule(AlarmRule(rule_id="high", node_id="p", name="过高",
                               operator="gt", threshold=60))


def test_alarm_frames_and_reconnect(client):
    """连续超限只推送一次产生事件，确认和恢复各有独立事件。"""
    service = client.app.state.service
    setup_signal(service)
    observed = []
    service.subscribe(AlarmChanged, "observer", observed.append)
    with client.websocket_connect("/ws/live") as ws:
        first = ws.receive_json()
        assert first["kind"] == "resync"
        service.ingest("manual", {"p": LatestValue(value=85, collected_at=1)})
        frame = ws.receive_json()
        assert frame["revision"] == first["revision"] + 1
        sample, alarm = frame["events"]
        assert sample["samples"]["p"]["value"] == 85
        assert alarm["type"] == "alarm_raised" and alarm["topic"] == "rule/high"
        service.ingest("manual", {"p": LatestValue(value=88, collected_at=2)})
        assert len(ws.receive_json()["events"]) == 1
        service.ack(alarm["alarm_id"])
        assert ws.receive_json()["events"][0]["type"] == "alarm_acknowledged"
        service.ingest("manual", {"p": LatestValue(value=10, collected_at=3)})
        assert ws.receive_json()["events"][1]["type"] == "alarm_recovered"
    assert [e.kind for e in observed] == ["alarm_raised", "alarm_acknowledged", "alarm_recovered"]
    with client.websocket_connect("/ws/live") as ws:
        assert ws.receive_json()["revision"] == client.get("/api/tree").json()["revision"]


def test_disk_events_survive_alarm_failure(client):
    """磁盘告警无法入库时，空间变化和订阅故障仍能推送。"""
    service = client.app.state.service
    with client.websocket_connect("/ws/live") as ws:
        ws.receive_json()
        initial = service.status()["storage"]
        service.store.db.execute("PRAGMA query_only=ON")
        service.update_storage(dict(initial, level="critical", free_bytes=0))
        frame = ws.receive_json()
        assert [e["type"] for e in frame["events"]] == ["storage_status", "subscriber_failed"]
        assert frame["events"][0]["storage"]["free_bytes"] == 0
        assert not frame["subscribers"]["disk_alerts"]["healthy"]
        service.store.db.execute("PRAGMA query_only=OFF")
        service.update_storage(dict(initial, level="warning"))
        types = [e["type"] for e in ws.receive_json()["events"]]
        assert types == ["storage_status", "alarm_raised", "subscriber_recovered"]
        service.update_storage(dict(initial, level="normal"))
        assert ws.receive_json()["events"][-1]["type"] == "alarm_recovered"


def test_late_sample_history_and_restart(tmp_path):
    """源时钟倒序时仍保存历史，重启不把迟到值当成最新值。"""
    path = str(tmp_path / "late.db")
    store = TwinStore(path)
    schema = TwinSchema(name="测试", entity_types=[dict(type_id="x", name="X")])
    try:
        service = build_service(store, schema)
        setup_signal(service)
        changes = []
        service.subscribe(Change, "observer", changes.append)
        high = LatestValue(value=88, source_at="2026-12-16T12:00:03+08:00", collected_at=1)
        late = LatestValue(value=10, source_at="2026-12-16T04:00:01Z", collected_at=2)
        service.ingest("manual", {"p": high})
        service.ingest("manual", {"p": late})
        assert changes[-1].events[0].late == {"p"}
        assert service.snapshot()["latest"]["p"] == high
        assert service.history("p", 1, include_late=True)[0]["late"]
        assert service.incidents()[0]["active"]
    finally:
        store.close()
    store = TwinStore(path)
    try:
        service = build_service(store, schema)
        assert service.snapshot()["latest"]["p"] == high
        assert service.history("p", 10) == [high, late]
        assert service.incidents()[0]["active"]
    finally:
        store.close()


def test_source_clocks():
    """覆盖 Unix 秒、毫秒及不可解析时间的回退。"""
    old = LatestValue(value=1, source_at="1700000001000", collected_at=10)
    assert is_late(LatestValue(value=2, source_at="1700000000", collected_at=12), old)
    assert not is_late(LatestValue(value=2, source_at="unknown", collected_at=12), old)
    assert is_late(LatestValue(value=2, collected_at=8), old)


def test_derived_events_fifo_and_fault_isolation():
    """派生消息等待所有原订阅者完成，诊断订阅者失败不会自触发。"""
    bus = EventBus()
    order = []

    def derive(event):
        order.append("start")
        bus.publish(AlarmChanged("alarm_raised", 1, "topic", "message"))

    def fail(event):
        raise ValueError("failed")

    bus.subscribe(SamplesUpdated, "first", derive)
    bus.subscribe(SamplesUpdated, "second", lambda event: order.append("second"))
    bus.subscribe(AlarmChanged, "third", lambda event: order.append("alarm"))
    bus.subscribe(AlarmChanged, "bad", fail)
    bus.subscribe(SubscriberChanged, "fault", fail)
    delivered = bus.publish(SamplesUpdated("manual", {}))
    assert order == ["start", "second", "alarm"]
    assert len(delivered) == 3 and bus.health()["fault"]["failure_count"] == 1


def test_gateway_overflow():
    """单个连接积压时发出强制重同步信号。"""
    async def run():
        gateway = LiveGateway()
        queue = asyncio.Queue(maxsize=1)
        gateway.listeners.add(queue)
        gateway.enqueue(Change(1, "samples"), {})
        gateway.enqueue(Change(2, "samples"), {})
        await asyncio.sleep(0)
        assert queue.get_nowait() == {"kind": "resync", "revision": 2}

    asyncio.run(run())
