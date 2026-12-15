"""落盘失败后，内存模板和历史都必须与数据库一致。"""

import sqlite3
import pytest
from twin_app.signals import LatestValue


def test_failed_schema_and_history(service):
    old = service.template()
    db = service.store.db
    parent = None
    for level in old.levels:
        parent = service.create_node(
            name=level.name, type_id=level.type_id, parent_id=parent
        ).node_id
    before = service.snapshot()
    db.execute("PRAGMA query_only=ON")
    with pytest.raises(sqlite3.Error):
        service.update_schema(old.model_copy(update={"name": "新模板"}))
    with pytest.raises(sqlite3.Error):
        service.ingest("manual", {parent: LatestValue(value=12, collected_at=1)})
    assert service.snapshot() == before
    assert service.history(parent, 100) == []


def test_upstream_incident_after_restart(service):
    service.store.upstream("中断")
    service.report(None)
    assert not service.incidents()[0]["active"]
