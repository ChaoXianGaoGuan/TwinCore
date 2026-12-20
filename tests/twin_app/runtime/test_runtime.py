"""两个独立 ASGI 服务间以标准 HTTP 契约联调，不使用运行库。"""

from fastapi.testclient import TestClient
from tools.kuyuan_simulator.app import create_app
from tools.kuyuan_simulator.config import SimulatorSettings
from connectors.kuyuan.client import KuyuanClient
from connectors.kuyuan.collect import Collector
from connectors.kuyuan.import_model import run
from connectors.kuyuan.mapping import parser


def test_simulator(tmp_path, client, monkeypatch):
    app = create_app(SimulatorSettings(data_dir=tmp_path / "sim"))
    app.state.simulator.start_all()
    options = parser("").parse_args(["--directory", str(tmp_path)])
    options.apply, options.rules, options.refresh = True, False, 0
    with TestClient(app) as http:
        monkeypatch.setattr("connectors.kuyuan.client.httpx.Client", lambda **kwargs: http)
        upstream = KuyuanClient()
        run(client, upstream, options)
        collector = Collector(client, upstream, options)
        assert collector.poll()["accepted"]
        first = client.get("/api/tree").json()
        assert first["latest"] and not first["rules"]
        assert collector.poll()["accepted"]
        key = next(iter(first["latest"]))
        assert len(client.get("/api/signals/"+key+"/history").json()) == 2

        def offline():
            raise ConnectionError("断线")

        with monkeypatch.context() as patch:
            patch.setattr(upstream, "get_twin_tree", offline)
            assert collector.poll() is None
        assert client.get("/api/tree").json()["source_errors"]["kuyuan"]
        assert collector.poll()["accepted"]
        snapshot = client.get("/api/tree").json()
        assert snapshot["nodes"] == first["nodes"]
        assert snapshot["source_errors"]["kuyuan"] is None
        assert not any(a["active"] for a in client.get("/api/alerts").json() if a["topic"] == "source/kuyuan")
