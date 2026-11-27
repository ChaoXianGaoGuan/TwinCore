import asyncio
import copy
import json
import socket

import pytest
import uvicorn
from fastapi.testclient import TestClient
from tools.kuyuan_simulator.config import ROOT
from tools.kuyuan_simulator.app import create_app
from tools.kuyuan_simulator.config import SimulatorSettings
from tools.kuyuan_simulator.service import SimulatorService, legacy_default_config, waveform_values


class Clock:
    def __init__(self, value=1_800_000_000.0):
        self.value = value

    def __call__(self):
        return self.value


def make_service(tmp_path, *, clock=None, fetcher=None):
    # These tests retain explicit coverage of the historical v1 catalog.
    legacy_archive = ROOT / "docs" / "integrations" / "kuyuan-api" / "接口实测样例" / "2026-10-14" / "bootstrap.json"
    settings = SimulatorSettings(data_dir=tmp_path / "simulator", archive_file=legacy_archive)
    return SimulatorService(settings, clock=clock or Clock(), catalog_fetcher=fetcher)


def channel_of(service, kind, *, history=None):
    return next(
        channel
        for channel in service.channels.values()
        if channel.dataType == kind and (history is None or bool(channel.access.get("history")) == history)
    )


def test_archive_catalog_defaults_and_restart_state(tmp_path):
    service = make_service(tmp_path)
    assert service.status()["counts"] == {"number": 116, "boolean": 26, "waveform": 6}
    assert len(service.raw_catalog["modules"]) == 3
    assert sum(len(module["devices"]) for module in service.raw_catalog["modules"]) == 10
    assert service.status()["runningCount"] == 0

    number = channel_of(service, "number")
    service.update_channel(number.pointId, {"mode": "constant", "center": 7.5, "participatesInAll": False})
    service.set_running(number.pointId, True)
    restarted = make_service(tmp_path)
    restored = restarted.channels[number.pointId]
    assert restored.config.center == 7.5
    assert restored.config.participatesInAll is False
    assert restored.running is False
    assert restored.segments == []
    assert "ticket" not in service.state_file.read_text(encoding="utf-8")


def test_realistic_default_operating_profile(tmp_path):
    service = make_service(tmp_path)

    assert service.channels["pdh.cavity.lock840.is-lock"].config.booleanValue is True
    assert service.channels["pdh.laser.chassis1-1844.temp-alarm"].config.booleanValue is False

    transmission = service.channels["pdh.cavity.lock840.transmission"].config
    error = service.channels["pdh.cavity.lock840.error"].config
    assert (transmission.mode, transmission.center, transmission.amplitude) == ("noise", 0.80, 0.015)
    assert (error.mode, error.center, error.amplitude) == ("noise", 0.0, 0.008)

    assert service.channels["device-d7c10d5c4d028bcf511a.dfb_wavelength"].config.center == 780.24
    assert service.channels["pdh.laser.amp1013.current-power"].config.center == 10.0
    assert service.channels["device-d4fdaed4d16bc8d02117.crystal_temperature_c"].config.center == 80.6
    assert service.channels["device-d4fdaed4d16bc8d02117.output_wavelength_nm"].config.center == 852.3
    assert service.channels["device-d4fdaed4d16bc8d02117.output_power_dbm"].config.center == 23.98


def test_v1_defaults_upgrade_without_overwriting_console_edits(tmp_path):
    service = make_service(tmp_path)
    untouched_id = "pdh.cavity.lock840.is-lock"
    edited_id = "pdh.cavity.temperature.outer"
    untouched_point = service._catalog_point(untouched_id)
    edited_point = service._catalog_point(edited_id)
    document = {
        "version": 1,
        "channels": {
            untouched_id: vars(legacy_default_config(untouched_point)),
            edited_id: {**vars(legacy_default_config(edited_point)), "center": 22.75},
        },
    }
    service.state_file.write_text(json.dumps(document), encoding="utf-8")

    upgraded = make_service(tmp_path)
    assert upgraded.channels[untouched_id].config.booleanValue is True
    assert upgraded.channels[edited_id].config.center == 22.75
    assert json.loads(upgraded.state_file.read_text(encoding="utf-8"))["version"] == 4


def test_generators_modes_and_validation(tmp_path):
    clock = Clock()
    service = make_service(tmp_path, clock=clock)
    number = channel_of(service, "number")
    service.update_channel(number.pointId, {"mode": "constant", "center": 12.5})
    service.set_running(number.pointId, True)
    assert service.sample(number.pointId)["value"] == 12.5
    service.update_channel(number.pointId, {"mode": "random", "center": 10, "amplitude": 2})
    first = service.sample(number.pointId)["value"]
    assert 8 <= first <= 12 and service.sample(number.pointId)["value"] == first
    with pytest.raises(ValueError, match="amplitude"):
        service.update_channel(number.pointId, {"amplitude": -1})

    boolean = channel_of(service, "boolean")
    service.update_channel(boolean.pointId, {"mode": "toggle", "booleanValue": False, "periodSec": 2})
    service.set_running(boolean.pointId, True)
    assert service.sample(boolean.pointId)["value"] is False
    clock.value += 2
    assert service.sample(boolean.pointId)["value"] is True

    wave = channel_of(service, "waveform")
    service.update_channel(wave.pointId, {"mode": "pulse", "center": 1, "amplitude": 2, "periodSamples": 4, "sampleCount": 16})
    service.set_running(wave.pointId, True)
    values = waveform_values(wave, wave.config, clock.value)
    assert len(values) == 16 and values[:4] == [3, 3, 1, 1]


def test_history_only_contains_running_configuration_segments(tmp_path):
    clock = Clock()
    service = make_service(tmp_path, clock=clock)
    channel = channel_of(service, "number", history=True)
    service.update_channel(channel.pointId, {"mode": "constant", "center": 1})
    service.set_running(channel.pointId, True)
    clock.value += 2
    service.update_channel(channel.pointId, {"center": 9})
    clock.value += 2
    service.set_running(channel.pointId, False)
    start = "2027-01-15T07:59:58Z"
    end = "2027-01-15T08:00:06Z"
    # Use exact timestamps derived from the fake clock to avoid timezone assumptions.
    from tools.kuyuan_simulator.service import utc_iso

    start, end = utc_iso(1_799_999_998), utc_iso(1_800_000_006)
    result = service.history(channel.pointId, start, end, 5000)
    assert [item["value"] for item in result["samples"]] == [1, 1, 9, 9]
    assert result["samples"] == sorted(result["samples"], key=lambda item: item["timestamp"])
    assert service.history(channel.pointId, start, end, 2)["samples"] == result["samples"][-2:]


def test_catalog_sync_preserves_matching_config_and_failure_keeps_catalog(tmp_path):
    source = make_service(tmp_path / "source")
    incoming = copy.deepcopy(source.raw_catalog)

    async def fetcher(_):
        return incoming

    service = make_service(tmp_path, fetcher=fetcher)
    channel = channel_of(service, "number")
    service.update_channel(channel.pointId, {"center": 42})
    old_runtime = service.runtime_id
    import asyncio

    asyncio.run(service.sync_catalog("http://127.0.0.1:8871"))
    assert service.channels[channel.pointId].config.center == 42
    assert service.runtime_id != old_runtime
    assert service.catalog_file.exists()

    previous_ids = set(service.channels)

    async def broken(_):
        raise RuntimeError("offline")

    service.catalog_fetcher = broken
    with pytest.raises(RuntimeError):
        asyncio.run(service.sync_catalog("http://127.0.0.1:8871"))
    assert set(service.channels) == previous_ids
    service.reset_catalog()
    assert service.catalog_source == "archive" and not service.catalog_file.exists()


def test_http_contract_controls_ticket_and_resync(tmp_path):
    clock = Clock()
    service = make_service(tmp_path, clock=clock)
    app = create_app(service.settings, service)
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        bootstrap = client.get("/api/v1/bootstrap").json()
        assert bootstrap["simulation"]["enabled"] is True
        assert bootstrap["links"]["realtime"] == "/api/v1/realtime"
        channel = channel_of(service, "number", history=True)
        encoded = channel.pointId.replace("/", "%2F")
        assert client.get(f"/api/v1/points/{encoded}/latest").status_code == 404
        assert client.patch(
            f"/api/console/channels/{encoded}", json={"mode": "constant", "center": 6.25}
        ).status_code == 200
        assert client.post(f"/api/console/channels/{encoded}/start").status_code == 200
        assert client.get(f"/api/v1/points/{encoded}/latest").json()["value"] == 6.25

        ticket = client.post("/api/v1/realtime-tickets").json()["ticket"]
        with client.websocket_connect(f"/api/v1/realtime?ticket={ticket}") as socket:
            socket.send_json({"type": "subscribe", "moduleIds": [], "pointIds": [channel.pointId]})
            assert socket.receive_json()["acceptedPoints"] == 1
            update = socket.receive_json()
            assert update["values"][0]["value"] == 6.25
            service.reset_catalog()
            assert socket.receive_json()["type"] == "resync.required"
        with pytest.raises(Exception):
            with client.websocket_connect(f"/api/v1/realtime?ticket={ticket}"):
                pass


def test_waveform_api_requires_running_channel(tmp_path):
    service = make_service(tmp_path)
    wave = channel_of(service, "waveform")
    app = create_app(service.settings, service)
    with TestClient(app) as client:
        encoded = wave.pointId.replace("/", "%2F")
        missing = client.get(f"/api/v1/points/{encoded}/waveform")
        assert missing.status_code == 404
        assert missing.json()["error"] == {"code": "no_frame", "message": "暂无波形帧"}
        client.patch(f"/api/console/channels/{encoded}", json={"mode": "noise", "sampleCount": 32})
        client.post(f"/api/console/channels/{encoded}/start")
        response = client.get(f"/api/v1/points/{encoded}/waveform")
        assert response.status_code == 200
        assert len(response.json()["samples"]) == 32
        assert response.json()["source"]["simulated"] is True


def test_http_polling_updates_console_output_counters(tmp_path):
    service=make_service(tmp_path)
    channel=channel_of(service,'number')
    service.set_running(channel.pointId,True)
    with TestClient(create_app(service.settings,service)) as client:
        result=client.get(f'/api/v1/modules/{channel.moduleId}/latest')
        assert result.status_code==200
        assert channel.emitCount==1
        assert channel.lastValue is not None
        assert client.get(f'/api/v1/points/{channel.pointId}/latest').status_code==200
        assert channel.emitCount==2


