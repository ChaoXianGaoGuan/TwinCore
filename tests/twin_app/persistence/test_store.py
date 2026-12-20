"""结构写入失败保留原状态，订阅者失败不撤销已接收的读数。"""

import sqlite3
import pytest
from twin_app.domain.signals import LatestValue


def test_failed_schema_and_history(service):
    old = service.template()
    db = service.store.db
    parent = None
    for level in old.entity_types:
        parent = service.create_node(
            name=level.name, type_id=level.type_id, parent_id=parent
        ).node_id
    before = service.snapshot()
    db.execute("PRAGMA query_only=ON")
    with pytest.raises(sqlite3.Error):
        service.update_schema(old.model_copy(update={"name": "新模板"}))
    assert service.snapshot() == before
    sample = LatestValue(value=12, collected_at=1)
    service.ingest("manual", {parent: sample})
    assert service.snapshot()["latest"][parent] == sample
    health = service.status()["subscribers"]
    assert not health["history"]["healthy"] and not health["alerts"]["healthy"]
    assert service.history(parent, 100) == []


def test_upstream_incident_recovery(service):
    service.report("lab", "中断")
    service.report("lab", None)
    assert not service.incidents()[0]["active"]
