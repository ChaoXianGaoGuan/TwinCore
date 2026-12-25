"""Fresh-install v2 defaults; cached catalogs remain authoritative."""
import json

from fastapi.testclient import TestClient

from elementary.services.kuyuan_catalog import normalize_catalog
from tools.kuyuan_simulator.app import create_app
from tools.kuyuan_simulator.config import ROOT, SimulatorSettings
from tools.kuyuan_simulator.service import SimulatorService


def test_default_archive_four_levels_profiles_and_http(tmp_path):
    settings = SimulatorSettings(data_dir=tmp_path)
    raw = json.loads(settings.archive_file.read_text(encoding="utf-8"))
    catalog = normalize_catalog(raw)
    assert [len(catalog[key]) for key in ("systems", "modules", "devices", "points")] == [2, 6, 11, 189]
    simulator = SimulatorService(settings)
    assert simulator.status()["counts"] == {"number": 156, "boolean": 27, "waveform": 6}
    assert simulator.status()["runningCount"] == 0
    assert simulator.channels["precilock-com5:is_lock"].config.booleanValue is True
    assert simulator.channels["2-1544.dfb:dfb_wavelength"].config.center == 1544
    assert simulator.channels["precilock-com5:transmission_mean_v"].config.deriveFromWaveform
    client = TestClient(create_app(settings, simulator))
    twin = normalize_catalog(client.get("/api/v2/twin").json())
    assert {p["pointId"] for p in twin["points"]} == set(simulator.channels)
    pid = "precilock-com5:is_lock"
    simulator.set_running(pid, True)
    response = client.get("/api/v2/signals", params={"ids": pid})
    assert response.status_code == 200
    assert response.json()["data"]["items"][0]["value"] is True
    simulator.update_channel(pid, {"booleanValue": False})
    restarted = SimulatorService(settings)
    assert restarted.channels[pid].config.booleanValue is False
    assert restarted.status()["runningCount"] == 0


def test_cached_legacy_catalog_retained_until_explicit_reset(tmp_path):
    settings = SimulatorSettings(data_dir=tmp_path)
    legacy = ROOT / "docs" / "integrations" / "kuyuan-api" / "接口实测样例" / "2026-10-14" / "bootstrap.json"
    cached = legacy.read_text(encoding="utf-8-sig")
    (tmp_path / "catalog.json").write_text(cached, encoding="utf-8")
    simulator = SimulatorService(settings)
    assert simulator.status()["channelCount"] == 148
    assert simulator.status()["catalog"]["source"] == "synced-cache"
    assert (tmp_path / "catalog.json").read_text(encoding="utf-8") == cached
    simulator.reset_catalog()
    assert simulator.status()["channelCount"] == 189
    assert simulator.status()["runningCount"] == 0
    assert simulator.status()["catalog"]["source"] == "archive"
    assert not (tmp_path / "catalog.json").exists()
    assert SimulatorService(settings).status()["channelCount"] == 189


def test_v1_discovery_tracks_history_and_subscriptions_on_catalog_reset(tmp_path):
    settings = SimulatorSettings(data_dir=tmp_path, refresh_hz=50)
    legacy = ROOT / "docs" / "integrations" / "kuyuan-api" / "接口实测样例" / "2026-10-14" / "bootstrap.json"
    (tmp_path / "catalog.json").write_bytes(legacy.read_bytes())
    simulator = SimulatorService(settings, clock=lambda: 1_800_000_000)
    with TestClient(create_app(settings, simulator)) as client:
        for count, realtime, history in [(148, 148, 142), (189, 0, 0)]:
            capabilities = client.get("/api/v1/discovery").json()["capabilities"]
            assert capabilities == dict(telemetry=True, waveform=True, realtime=bool(realtime), history=bool(history))
            simulator.start_all()
            catalog = client.get("/api/v1/bootstrap").json()
            assert catalog["capabilities"]["realtime"] == bool(catalog["links"]["realtime"]) == bool(realtime)
            assert catalog["capabilities"]["history"] == bool(history)
            points = [p for m in catalog["modules"] for d in m["devices"] for p in d["points"]]
            assert len(points) == count
            assert sum(p["access"]["realtime"] for p in points) == realtime
            assert sum(p["access"]["history"] for p in points) == history
            sample = next(p for p in points if p["dataType"] == "number")
            assert client.get(sample["links"]["latest"]).is_success
            response = client.get(f'/api/v1/points/{sample["pointId"]}/history',
                                  params={"start": "2027-01-15T07:59:58Z", "end": "2027-01-15T08:00:01Z"})
            assert response.status_code == (200 if history else 422)
            if history:
                assert response.json()["samples"]
            ticket = client.post("/api/v1/realtime-tickets").json()["ticket"]
            with client.websocket_connect(f"/api/v1/realtime?ticket={ticket}") as socket:
                socket.send_json({"pointIds": [p["pointId"] for p in points]})
                assert socket.receive_json()["acceptedPoints"] == realtime
                assert socket.receive_json()["type"] == ("update" if realtime else "heartbeat")
            if realtime:
                simulator.reset_catalog()


def test_current_archive_metadata_and_live_connection_counts(tmp_path):
    settings = SimulatorSettings(data_dir=tmp_path)
    original = json.loads(settings.archive_file.read_text(encoding='utf-8'))['data']
    simulator = SimulatorService(settings)
    with TestClient(create_app(settings, simulator)) as client:
        def verify(tree, started):
            assert len(tree['systems']) == len(original['systems'])
            for actual, expected in zip(tree['systems'], original['systems']):
                for key in ('systemId', 'name', 'moduleCount', 'deviceCount', 'endpointCount', 'physicalDeviceCount'):
                    assert actual[key] == expected[key]
                assert actual['connection']['connected'] == (actual['endpointCount'] if started else 0)
                assert actual['connection']['state'] == ('connected' if started else 'disconnected')
                for module, old_module in zip(actual['modules'], expected['modules']):
                    for key in ('configuration', 'endpointCount', 'physicalDeviceCount', 'signalCount'):
                        assert module[key] == old_module[key]
                    assert module['connection']['connected'] == (module['endpointCount'] if started else 0)
                    for device, old_device in zip(module['devices'], old_module['devices']):
                        assert device['assetId'] == old_device['assetId']
                        assert device['connectionState'] == ('running' if started else 'disconnected')
                        assert len(device['signals']) == len(old_device['signals'])
                        for signal, old_signal in zip(device['signals'], old_device['signals']):
                            for key in old_signal:
                                assert signal[key] == old_signal[key], (signal['signalId'], key)
        verify(client.get('/api/v2/twin').json()['data'], False)
        entry = client.get('/api/v2').json()['data']
        assert entry['capabilities']['statePreview'] is False
        assert entry['capabilities']['skipCompleted'] is False
        assert client.post('/api/console/start-all').status_code == 200
        verify(client.get('/api/v2/twin').json()['data'], True)
        health = client.get('/api/v2/health').json()['data']['devices']
        assert health['total'] == 11 and health['physicalDeviceCount'] == 10 and health['online'] == 11
        client.patch('/api/console/devices/2-1544.amp', json={'online':False})
        tree = client.get('/api/v2/twin').json()['data']
        cavity = next(s for s in tree['systems'] if s['systemId'] == 'ultrastable-cavity')
        assert cavity['connection'] == {'state':'partial', 'connected':7, 'total':8}
        module = next(m for m in cavity['modules'] if m['moduleId'] == 'laser-840')
        assert module['connection'] == {'state':'partial', 'connected':4, 'total':5}
        assert module['physicalDeviceCount'] == 4
        unavailable = client.get('/api/v2/signals/not-a-device:not-a-signal')
        assert unavailable.status_code == 404
        assert unavailable.json()['error']['details'] == []
        assert unavailable.json()['error']['retryable'] is False
