"""每个测试独占数据库，永远不接触运行目录。"""

import pytest
from fastapi.testclient import TestClient
from twin_app.config import Settings
from twin_app.connectors.kuyuan import DEFAULT
from twin_app.server import create_app
from twin_app.bootstrap import build_service
from twin_app.store import TwinStore


@pytest.fixture
def service(tmp_path):
    store = TwinStore(str(tmp_path / "unit.db"))
    try:
        yield build_service(store, DEFAULT)
    finally:
        store.close()


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(db=str(tmp_path / "api.db")))) as http:
        yield http
