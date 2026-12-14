from fastapi.testclient import TestClient
from tools.kuyuan_simulator.app import create_app
from tools.kuyuan_simulator.config import SimulatorSettings
from twin_app.config import Settings
from twin_app.connectors.kuyuan_client import KuyuanClient
from twin_app.runtime import Runtime


def test_simulator(tmp_path, service, monkeypatch):
    app = create_app(SimulatorSettings(data_dir=tmp_path / "sim"))
    app.state.simulator.start_all()
    runtime = Runtime(service, Settings(refresh=0))
    with TestClient(app) as http:
        monkeypatch.setattr(
            "twin_app.connectors.kuyuan_client.httpx.Client", lambda **kwargs: http
        )
        client = KuyuanClient()
        runtime.step(client)
        first = service.snapshot()
        assert first["latest"]
        runtime.step(client)
        assert service.snapshot()["nodes"] == first["nodes"]
        key = next(iter(first["latest"]))
        assert len(service.history(key, 10)) == 2

        def offline():
            raise ConnectionError("断线")

        with monkeypatch.context() as patch:
            patch.setattr(client, "get_twin_tree", offline)
            runtime.poll_once(client)
        assert service.snapshot()["error"]
        assert service.snapshot()["nodes"] == first["nodes"]
        assert runtime.next_refresh == 0
        runtime.poll_once(client)
        assert service.snapshot()["error"] is None
        assert len(service.history(key, 10)) == 3
        assert not any(
            a["active"] for a in service.incidents() if a["topic"] == "upstream"
        )
