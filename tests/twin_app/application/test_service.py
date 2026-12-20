from concurrent.futures import ThreadPoolExecutor
import sqlite3

import pytest
from twin_app.domain.core import TwinNode, Conflict
from twin_app.domain.state import NewNode


def test_atomic_batch_db_error(service):
    db = service.store.db
    db.execute(
        """CREATE TRIGGER fail BEFORE INSERT ON instances WHEN new.id='b'
                  BEGIN SELECT RAISE(ABORT,'failed'); END"""
    )
    nodes = [NewNode(node=TwinNode(node_id=k, type_id="system", name=k)) for k in "ab"]
    with pytest.raises(sqlite3.Error):
        service.add_batch(service.store.model_id, 0, [], nodes, [])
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
