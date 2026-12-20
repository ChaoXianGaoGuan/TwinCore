"""历史筛选不能改变实时、告警和重启恢复的语义。"""

from twin_app.domain.alerts import AlarmRule
from twin_app.bootstrap import build_service
from twin_app.domain.signals import LatestValue


def test_mixed_batch(service):
    """同批次分别筛选，迟到值只进全量历史，不推进实时基准。"""
    for mode in ("disabled", "all", "interval", "on_change"):
        policy = dict(mode=mode)
        if mode == "interval":
            policy["interval_seconds"] = 0.5
        service.create_node(node_id=mode, name=mode, type_id="signal", history=policy)
    keys = service.snapshot()["signals"]
    for at, value, quality in [(1, 2, "good"), (1.1, 2, "good"), (1.2, 2, "bad"),
                               (1.3, 2, "good"), (1.5, 3, "good"), (1, 5, "good"),
                               (1.6, 3, "good")]:
        sample = LatestValue(value=value, quality=quality, collected_at=at)
        service.ingest("manual", dict.fromkeys(keys, sample))
    assert service.snapshot()["latest"] == dict.fromkeys(keys, sample)
    assert not service.history("disabled", 10)
    assert len(service.history("all", 10)) == 7
    assert [s.collected_at for s in service.history("interval", 10)] == [1, 1.5]
    assert [s.collected_at for s in service.history("on_change", 10)] == [1, 1.2, 1.3, 1.5]


def test_restart_and_edit(service, example):
    """关闭历史不清旧数据，重启按已存值而非上一轮实时值筛选。"""
    for key in "abc":
        service.create_node(node_id=key, name=key, type_id="signal", value_type="boolean")
    first = LatestValue(value=False, collected_at=10)
    service.ingest("manual", dict.fromkeys("abc", first))
    service.edit_node("a", history={"mode": "disabled"})
    service.edit_node("b", history={"mode": "on_change"})
    service.edit_node("c", history={"mode": "interval", "interval_seconds": 10})
    service.ingest("manual", dict.fromkeys("abc", LatestValue(value=False, collected_at=11)))
    restarted = build_service(service.store, example)
    assert restarted.snapshot()["latest"] == {"b": first, "c": first}
    restarted.ingest("manual", dict.fromkeys("abc", LatestValue(value=False, collected_at=12)))
    assert all(restarted.history(key, 10) == [first] for key in "abc")
    restarted.edit_node("a", history={"mode": "all"})
    restarted.ingest("manual", dict.fromkeys("abc", LatestValue(value=True, collected_at=20)))
    assert all(len(restarted.history(key, 10)) == 2 for key in "abc")


def test_failed_commit_does_not_advance_baseline(service):
    """失败后再次收到相同值仍须尝试写入。"""
    service.create_node(node_id="p", name="P", type_id="signal", history={"mode": "on_change"})
    db = service.store.db
    db.execute("CREATE TRIGGER fail BEFORE INSERT ON samples BEGIN SELECT RAISE(ABORT,'x'); END")
    service.ingest("manual", {"p": LatestValue(value=1, collected_at=10)})
    db.execute("DROP TRIGGER fail")
    service.ingest("manual", {"p": LatestValue(value=1, collected_at=11)})
    assert service.history("p", 1)[0].collected_at == 11


def test_alarm_snapshot_without_history(client, example):
    """质量异常与越限各自保留首次观测，后续命中和恢复不覆盖。"""
    service = client.app.state.service
    service.update_schema(example)
    service.create_node(node_id="p", name="P", type_id="signal", history={"mode": "disabled"})
    service.put_rule(AlarmRule(rule_id="low", name="低", node_id="p", operator="lt", threshold=80))
    low = LatestValue(value=0, collected_at=1, source_at="1700000000")
    bad = LatestValue(value=None, quality="unavailable", collected_at=3)
    for sample in (low, LatestValue(value=10, collected_at=2), bad, LatestValue(value=90, collected_at=4)):
        service.ingest("manual", {"p": sample})
    quality, rule = client.get("/api/alerts").json()
    assert not quality["active"] and not rule["active"]
    assert quality["sample"] == bad.model_dump()
    assert rule["sample"] == low.model_dump() and rule["rule"]["threshold"] == 80
    assert not service.history("p", 1)


def test_alarm_snapshot_failure_rolls_back_only_alarm(service):
    """快照失败应回滚同次告警和规则，已提交的历史不受影响。"""
    service.create_node(node_id="p", name="P", type_id="signal")
    service.put_rule(AlarmRule(rule_id="low", name="低", node_id="p", operator="lt", threshold=80))
    db = service.store.db
    db.execute("CREATE TRIGGER fail BEFORE INSERT ON incident_samples BEGIN SELECT RAISE(ABORT,'x'); END")
    service.ingest("manual", {"p": LatestValue(value=10, collected_at=1)})
    assert service.history("p", 1)[0].value == 10
    assert not service.incidents()
    assert not db.execute("SELECT * FROM incident_rules").fetchall()
    assert service.status()["subscribers"]["alerts"]["failure_count"] == 1


def test_policy_api(client, example):
    """单独修改历史策略不改变测点类型、单位和来源。"""
    client.put("/api/schema", json=example.model_dump())
    point = dict(node_id="p", name="P", type_id="signal", unit="V", source_id="lab",
                 history={"mode": "interval", "interval_seconds": 0.2})
    assert client.post("/api/nodes", json=point).status_code == 201
    url = "/api/nodes/p"
    for invalid in ({"mode": "interval"}, {"mode": "all", "interval_seconds": 1},
                    {"mode": "interval", "interval_seconds": 0}, {"mode": "wrong"},
                    {"mode": "on_change", "deadband": 1}):
        assert client.patch(url, json={"history": invalid}).status_code == 422
    policy = {"history": {"mode": "on_change"}}
    assert client.patch(url, json=policy).is_success
    config = client.get("/api/tree").json()["signals"]["p"]
    assert config["history"]["mode"] == "on_change"
    assert config["source_id"] == "lab" and config["unit"] == "V" and config["value_type"] == "number"
    client.post("/api/nodes", json=dict(node_id="s", name="S", type_id="system"))
    assert not client.patch("/api/nodes/s", json=policy).is_success
