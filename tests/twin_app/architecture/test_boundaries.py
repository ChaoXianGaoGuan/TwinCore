"""用真实 SQLite 事务验证写入失败、事件可见性与只读查询。"""

import sqlite3

import pytest

from twin_app.bootstrap import build_runtime
from twin_app.domain.alerts import AlarmRule
from twin_app.domain.core import Relation
from twin_app.domain.ontology import TwinSchema
from twin_app.domain.signals import LatestValue
from twin_app.events.contracts import AlarmChanged, Change, ModelChanged
from twin_app.persistence.store import TwinStore


def populate(service):
    service.update_schema(TwinSchema(
        name="事务验证",
        entity_types=[dict(type_id="point", name="测点", capabilities={"timeseries_signal": "required"},
                           properties=[dict(property_id="pos", name="位置", value_type="text")])],
        relation_types=[dict(relation_type_id="link", name="连接")],
    ))
    for key in ("a", "b"):
        service.create_node(node_id=key, name=key, type_id="point", properties={"pos": key})
    service.change_relation("r", Relation(relation_id="r", relation_type_id="link",
                                          source_id="a", target_id="b"))
    rule = AlarmRule(rule_id="high", name="超温", node_id="a", operator="gt", threshold=60)
    service.put_rule(rule)
    service.ingest("manual", {"a": LatestValue(value=65, collected_at=1)})
    return rule


@pytest.mark.parametrize("operation", ["delete", "rule", "ack", "relation", "schema"])
def test_rollback_before_publish(service, operation):
    rule = populate(service)
    event, = service.incidents()
    db = service.store.db
    before = service.snapshot()
    seen = []
    for kind in (Change, ModelChanged, AlarmChanged):
        service.subscribe(kind, kind.__name__, seen.append)

    # 在实际 SQL 已执行后中断。删除节点和修改规则要到关闭告警时才报错。
    stage = {"relation": "DELETE ON relations", "schema": "DELETE ON property_values"}.get(
        operation, "UPDATE ON incidents"
    )
    db.execute(f"""CREATE TRIGGER fail AFTER {stage}
                   BEGIN SELECT RAISE(ABORT, 'boundary'); END""")
    contents = list(db.iterdump())
    with pytest.raises(sqlite3.IntegrityError, match="boundary"):
        if operation == "delete":
            service.delete("a", before["structure_revision"])
        elif operation == "rule":
            service.put_rule(rule.model_copy(update={"threshold": 70}))
        elif operation == "ack":
            service.ack(event["id"])
        elif operation == "relation":
            service.change_relation("r", None)
        else:
            data = service.template().model_dump()
            data["entity_types"][0]["properties"] = ()
            schema = TwinSchema.model_validate(data)
            service.update_schema(schema, service.preview_schema(schema)["confirmation"])

    assert not db.in_transaction
    assert list(db.iterdump()) == contents
    assert service.snapshot() == before
    assert service.incidents() == [event]
    assert not seen


def test_committed_change_is_visible_before_notification(service):
    populate(service)
    observed = []

    def capture(event):
        observed.append((event, service.store.db.in_transaction, service.snapshot(), service.incidents()))

    for kind in (ModelChanged, AlarmChanged, Change):
        service.subscribe(kind, kind.__name__, capture)
    previous = service.snapshot()
    service.delete("a", previous["structure_revision"])
    assert [type(row[0]) for row in observed] == [ModelChanged, AlarmChanged, Change]
    assert observed[-1][0].events == (observed[0][0], observed[1][0])
    for _, pending, state, incidents in observed:
        assert not pending
        assert state["revision"] == previous["revision"] + 1
        assert state["structure_revision"] == previous["structure_revision"] + 1
        assert not state["rules"] and not state["relations"] and "a" not in state["latest"]
        assert incidents[0]["close_reason"] == "node_deleted"


@pytest.mark.parametrize("memory", [True, False])
def test_queries_are_read_only(tmp_path, memory):
    store = TwinStore(":memory:" if memory else str(tmp_path / "query.db"))
    try:
        runtime = build_runtime(store, TwinSchema(name="读取验证"))
        service = runtime.service
        populate(service)
        seen = []
        service.subscribe(Change, "observer", seen.append)
        before = service.snapshot()
        writes = store.db.total_changes

        # 内存库必须复用连接。只在测试期间限制它，避免改变运行时的写入能力。
        def authorize(action, *_):
            if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        if memory:
            store.db.set_authorizer(authorize)
        monitor = runtime.reads.monitor
        alarms = runtime.reads.alarms
        assert monitor._lock is alarms._lock is service._lock
        assert runtime.reads.recent_history("a", 1) == service.history("a", 1, include_late=True)
        assert runtime.reads.recent_incidents() == service.incidents()
        assert monitor.history("a", 0, 2, 10)["items"]
        assert monitor.alerts()["items"] and monitor.alerts(0, 1e11)["items"]
        assert alarms.page(None, None, True, False, "a", "high", 10, None)["items"]
        with pytest.raises(sqlite3.DatabaseError) as error:
            monitor._read("UPDATE incidents SET active=0", ())
        assert error.value.sqlite_errorcode == (sqlite3.SQLITE_AUTH if memory else sqlite3.SQLITE_READONLY)
        assert store.db.total_changes == writes
        assert service.snapshot() == before and not seen
    finally:
        store.close()


def test_persisted_routes_use_current_read_dependencies(client, monkeypatch):
    service = client.app.state.service
    populate(service)
    service.ingest("manual", {"a": LatestValue(value=55, collected_at=0.5)})
    expected = service.incidents()

    # 装配完成后，查询路由不再通过服务定位查询对象。
    monkeypatch.setattr(client.app.state, "service", None)
    path = "/api/signals/a/history"
    recent = client.get(path).raise_for_status().json()
    assert [(x["value"], x["late"]) for x in recent] == [(65, False), (55, True)]
    assert client.get(path + "?limit=1").json() == recent[-1:]
    interval = client.get(path + "/range?start=0&end=2").raise_for_status().json()
    assert interval == {"items": recent[::-1], "truncated": False}
    assert client.get("/api/alerts").raise_for_status().json() == expected
    for suffix in ("active", "range?start=0&end=100000000000", "history"):
        rows = client.get("/api/alerts/" + suffix).raise_for_status().json()["items"]
        assert [row["id"] for row in rows] == [expected[0]["id"]]
