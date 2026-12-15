from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest
from twin_app.core import TwinNode, Conflict
from twin_app.state import Discovery, ExternalBinding


def external(key):
    return Discovery(
        TwinNode(node_id=key, type_id="system", name=key),
        ExternalBinding(source="test", external_id=key),
    )


def test_disappearing_external_parent(service):
    root = external("external")

    def sync(nodes):
        service.sync("test", service.template(), nodes)

    sync([root])
    child = service.create_node(type_id="module", name="人工", parent_id="external")
    sync([])
    assert "external" in service.snapshot()["missing"]
    assert child in service.snapshot()["nodes"]
    sync([root])
    assert "external" not in service.snapshot()["missing"]
    with pytest.raises(Conflict):
        service.delete("external", service.preview("external")["structure_revision"])


def test_atomic_batch_db_error(service):
    db = service.store.db
    db.execute(
        """CREATE TRIGGER fail BEFORE INSERT ON instances WHEN new.id='b'
                  BEGIN SELECT RAISE(ABORT,'failed'); END"""
    )
    nodes = [external(k) for k in "ab"]
    with pytest.raises(sqlite3.Error):
        service.sync("test", service.template(), nodes)
    assert not service.snapshot()["nodes"]
    assert service.change.revision == 0
    assert not db.execute("SELECT * FROM instances").fetchall()


def test_concurrent_duplicates(service):
    def add(i):
        try:
            service.create_node(node_id="x", type_id="system", name=str(i))
            return 1
        except Conflict:
            return 0

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(add, range(12))) == 1
    assert len(service.snapshot()["nodes"]) == 1
