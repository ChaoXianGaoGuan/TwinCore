"""每个测试独占数据库，永远不接触运行目录。"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from twin_app.config import Settings
from twin_app.domain.ontology import TwinSchema
from twin_app.server import create_app
from twin_app.bootstrap import build_service
from twin_app.persistence.store import TwinStore


@pytest.fixture(autouse=True)
def disk_space(monkeypatch):
    """只隔离监控模块的容量探测，保留实际临时库大小、阈值判断和告警订阅。"""
    usage = SimpleNamespace(total=100 * 1024**3, free=64 * 1024**3)
    # 替换模块内引用，避免改动 pytest 和其他库共用的 shutil。
    monkeypatch.setattr("twin_app.runtime.monitor.shutil", SimpleNamespace(disk_usage=lambda directory: usage))
    return usage


@pytest.fixture
def example():
    return TwinSchema(name="实验室", entity_types=[
        dict(type_id="system", name="系统"), dict(type_id="module", name="模块"),
        dict(type_id="device", name="设备"),
        dict(type_id="signal", name="测点", capabilities={"timeseries_signal": "required"}),
    ])


@pytest.fixture
def service(tmp_path, example):
    store = TwinStore(str(tmp_path / "unit.db"))
    try:
        yield build_service(store, example)
    finally:
        store.close()


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(db=str(tmp_path / "api.db")))) as http:
        yield http
