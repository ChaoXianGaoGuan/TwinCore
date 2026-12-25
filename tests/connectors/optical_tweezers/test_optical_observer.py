"""光镊 HTTP v1 旁听的离线协议测试。只使用 MockTransport，不访问正在运行的服务。"""

import json
import sys

from fastapi.testclient import TestClient
import httpx
import pytest

from connectors.optical_tweezers.catalog import MONITOR, catalog
from connectors.optical_tweezers.observe import archive, main, observe
from twin_app.config import Settings
from twin_app.server import create_app


def _state():
    return dict(array="wide_64", seed=42, seq=25, t_s=1.25, params=dict(power_scale=1.01),
                ground_truth={"well_depth_mean": "private"}, base_state={"fault": "private"},
                site_well_depths=["private"] * 64, active_preset="private", history=["private"],
                telemetry=dict(seq=25, t_s=1.25, power_pd=0.93, seq_state_flag="idle_no_atom",
                               temperature_c=dict(main_obj=17.5, rear_obj=22, slm_heatsink=24, table_air=21),
                               vibration_rms_mg=0.14))


def _upstream(request):
    assert request.method == "GET"
    assert request.url.host == "127.0.0.1" and request.url.port == 8765
    assert "authorization" not in request.headers and "cookie" not in request.headers
    if request.url.raw_path == b"/api/info":
        return httpx.Response(200, headers={"set-cookie": "ignored=value"},
                              json=dict(protocol_version="1.0", array="wide_64", grid_shape=[8, 8],
                                        device_id="virtual_full_rig_wide_64_seed42"))
    assert request.url.raw_path == b"/api/state"
    return httpx.Response(200, json=_state())


def test_telemetry_excludes_truth_and_does_not_advance_or_shoot(tmp_path):
    transport = httpx.MockTransport(_upstream)
    one, two = observe(transport=transport), observe(transport=transport)
    assert one["capture_id"] != two["capture_id"] and one["context"]["seq"] == two["context"]["seq"]
    assert "private" not in json.dumps(one)
    assert one["source_id"] == MONITOR and one["kind"] == "telemetry"
    assert one["samples"]["ot_power_pd"]["value"] == 0.93
    assert one["samples"]["ot_power_scale"]["value"] == 1.01
    assert len(one["samples"]) == 8 and "source_at" not in one["samples"]["ot_power_scale"]
    with TestClient(create_app(Settings(db=str(tmp_path / "observer.db")))) as workbench:
        first, second = archive(workbench, one), archive(workbench, two)
        assert first["status"] == second["status"] == "completed"
        assert workbench.get("/api/captures").json()["total"] == 2
        assert workbench.get("/api/algorithms").json()["simulation"] is False
        assert workbench.get("/api/optical-demo/status").status_code == 404


def test_telemetry_rejects_redirects_mixed_sources_and_ambiguous_timestamps():
    def redirect(request):
        assert request.url.path == "/api/info"
        return httpx.Response(307, headers={"location": "/api/ccd"})

    with pytest.raises(httpx.HTTPStatusError):
        observe(transport=httpx.MockTransport(redirect))

    def physical(request):
        assert request.url.path == "/api/info"
        return httpx.Response(200, json=dict(protocol_version="1.0", array="wide_64", grid_shape=[8, 8],
                                             device_id="real_lab"))

    with pytest.raises(ValueError):
        observe(transport=httpx.MockTransport(physical))
    for bad in [dict(seed=43), dict(seq=26), dict(t_s=1.24), dict(params={"power_scale": True})]:
        def serve(request):
            if request.url.path == "/api/state":
                return httpx.Response(200, json=_state() | bad)
            return _upstream(request)

        with pytest.raises(ValueError):
            observe(transport=httpx.MockTransport(serve))
    for bad_port in (0, 65536, "example.invalid", "user:pass@127.0.0.1"):
        with pytest.raises(ValueError):
            observe(bad_port, transport=httpx.MockTransport(_upstream))


@pytest.mark.parametrize("change", ["unit", "origin", "dtype", "semantic"])
def test_existing_telemetry_definition_must_match_before_archive(change):
    with TestClient(create_app(Settings(db=":memory:"))) as client:
        model = catalog(client.get("/api/tree").json(), monitor=True)
        signal = next(item["signal"] for item in model["entries"] if item["node"]["node_id"] == "ot_main_temp")
        signal["data_spec"] = signal["data_spec"].copy()
        if change == "unit":
            signal["unit"] = signal["data_spec"]["unit"] = "K"
        elif change == "origin":
            signal["origin"] = "readback"
        else:
            signal["data_spec"][change] = "float32" if change == "dtype" else "unrelated"
        client.post("/api/model/batch", json=model).raise_for_status()
        with pytest.raises(ValueError, match="ot_main_temp"):
            archive(client, observe(transport=httpx.MockTransport(_upstream)))
        assert client.get("/api/captures").json()["total"] == 0
        assert not client.get("/api/tree").json()["latest"]


def test_observer_preview_is_default_and_requires_an_explicit_different_destination(monkeypatch, capsys):
    def observe_offline(port):
        return observe(port, transport=httpx.MockTransport(_upstream))

    monkeypatch.setattr("connectors.optical_tweezers.observe.observe", observe_offline)
    monkeypatch.setattr(sys, "argv", ["observer"])
    main()
    assert json.loads(capsys.readouterr().out)["source_id"] == MONITOR
    for args in (["--apply"], ["--workbench-port", "8080"], ["--apply", "--workbench-port", "8765"]):
        monkeypatch.setattr(sys, "argv", ["observer"] + args)
        with pytest.raises(SystemExit):
            main()
