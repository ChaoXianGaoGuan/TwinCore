"""观察真实装配后的事件，防止迁移订阅者时改变批次、顺序或失败语义。"""

import socket

import pytest

from twin_app.domain.alerts import AlarmRule
from twin_app.domain.signals import LatestValue
from twin_app.events.contracts import AlarmChanged, Change, SamplesUpdated, SubscriberChanged


@pytest.fixture
def changes(service, example):
    service.update_schema(example)
    for key in ("a", "b"):
        service.create_node(node_id=key, name=key, type_id="signal")
        service.put_rule(AlarmRule(rule_id=key, name="超限", operator="gt", node_id=key, threshold=60))
    received = []
    service.subscribe(Change, "observer", received.append)
    return received


def test_sample_events_and_ack(service, changes, monkeypatch):
    attempts = []

    def deny(*args):
        # 总线会捕获异常，必须在分发结束后再次检查尝试次数。
        attempts.append(args)
        raise AssertionError("同步订阅者不得联网")

    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    revision = service.change.revision
    service.ingest("manual", {key: LatestValue(value=70, collected_at=2) for key in ("a", "b")})
    change, = changes
    assert change.revision == revision + 1
    assert [type(e) for e in change.events] == [SamplesUpdated, AlarmChanged, AlarmChanged]
    assert [e.topic for e in change.events[1:]] == ["rule/a", "rule/b"]
    alarm = change.events[1]
    service.ack(alarm.alarm_id)
    service.ack(alarm.alarm_id)
    assert len(changes) == 2
    assert changes[-1].events[0].kind == "alarm_acknowledged"

    service.ingest("manual", {"a": LatestValue(value=10, collected_at=1)})
    late, = changes[-1].events
    assert late.late == {"a"}
    assert service.snapshot()["latest"]["a"].value == 70
    service.ingest("manual", {"a": LatestValue(value=10, quality="bad", collected_at=3)})
    _, quality = changes[-1].events
    assert (quality.topic, quality.kind) == ("value/a", "alarm_raised")
    service.ingest("manual", {"a": LatestValue(value=10, collected_at=4)})
    _, first, second = changes[-1].events
    assert (first.topic, second.topic) == ("value/a", "rule/a")
    assert first.kind == second.kind == "alarm_recovered"
    assert [c.revision for c in changes] == list(range(revision + 1, revision + 6))
    assert not attempts


def test_failed_second_snapshot_publishes_no_partial_alarm(service, changes):
    db = service.store.db
    db.execute("""CREATE TRIGGER fail BEFORE INSERT ON incident_rules
                  WHEN json_extract(new.body, '$.rule_id')='b'
                  BEGIN SELECT RAISE(ABORT, 'snapshot'); END""")
    batch = {key: LatestValue(value=70, collected_at=2) for key in ("a", "b")}
    service.ingest("manual", batch)
    change, = changes
    samples, failure = change.events
    assert isinstance(samples, SamplesUpdated)
    assert failure == SubscriberChanged("alerts", False)
    assert service.snapshot()["latest"] == batch
    assert all(service.history(k, 1) == [v] for k, v in batch.items())
    assert not service.incidents()
    db.execute("DROP TRIGGER fail")
    service.ingest("manual", {k: LatestValue(value=70, collected_at=3) for k in batch})
    _, first, second, recovered = changes[-1].events
    assert first.kind == second.kind == "alarm_raised"
    assert recovered == SubscriberChanged("alerts", True)
    assert len(service.incidents()) == 2
