from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest
from twin_app.core import TwinNode, Conflict


def test_disappearing_external_parent(service):
    root = TwinNode(node_id="external", type_id="system", name="上游", source="test")

    def sync(nodes):
        service.sync("test", service.template(), nodes)

    sync([root])
    child = service.create_node(type_id="module", name="人工", parent_id="external")
    sync([])
    assert service.snapshot()["nodes"][0].missing
    assert child in service.snapshot()["nodes"]
    sync([root])
    assert not service.snapshot()["nodes"][0].missing
    with pytest.raises(Conflict):
        service.delete("external", service.preview("external")["structure_revision"])


def test_atomic_batch_db_error(service):
    db = service.store.db
    db.execute(
        """CREATE TRIGGER fail BEFORE INSERT ON instances WHEN new.id='b'
                  BEGIN SELECT RAISE(ABORT,'failed'); END"""
    )
    nodes = [TwinNode(node_id=k, type_id="system", name=k, source="test") for k in "ab"]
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
