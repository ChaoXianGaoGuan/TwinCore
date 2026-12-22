"""单条创建的能力意图和批量采样的来源一致性。"""

import pytest
from fastapi.testclient import TestClient

from twin_app.config import Settings
from twin_app.server import create_app


@pytest.fixture
def model(client):
    types = [
        dict(type_id=policy, name=policy, capabilities={"timeseries_signal": policy})
        for policy in ("optional", "required", "disabled")
    ]
    assert client.put("/api/schema", json=dict(name="实验室", entity_types=types)).is_success
    return client


@pytest.mark.parametrize("extra", [
    {"unit": "mW"}, {"source_id": "lab"}, {"history": {"mode": "all"}},
    {"unit": "V", "source_id": "lab", "history": {"mode": "on_change"}, "value_type": None},
])
def test_optional_signal_requires_explicit_type(model, extra):
    node = dict(type_id="optional", name="设备", node_id="p")
    before = model.get("/api/tree").json()
    error = model.post("/api/nodes", json=node | extra)
    assert error.status_code == 422 and "value_type" in error.json()["detail"]
    after = model.get("/api/tree").json()
    assert after["structure_revision"] == before["structure_revision"]
    assert not after["nodes"] and not after["signals"]
    assert model.post("/api/nodes", json=node | extra | {"value_type": "number"}).is_success
    signal = model.get("/api/tree").json()["signals"]["p"]
    assert signal["value_type"] == "number"
    assert signal["unit"] == extra.get("unit", "")
    assert signal["source_id"] == extra.get("source_id", "manual")
    assert signal["history"]["mode"] == extra.get("history", {}).get("mode", "all")


def test_creation_respects_type_policy(model):
    for policy in ("optional", "disabled", "required"):
        node = dict(type_id=policy, node_id=policy, name=policy, source_id="manual", unit="")
        assert model.post("/api/nodes", json=node).is_success
    assert model.post("/api/nodes", json=dict(
        type_id="required", node_id="p", name="电压", source_id="lab", unit="V")).is_success
    for config in ({"unit": "V"}, {"value_type": "number"}):
        assert model.post("/api/nodes", json=dict(
            type_id="disabled", name="普通设备", **config)).status_code == 422
    signals = model.get("/api/tree").json()["signals"]
    assert set(signals) == {"required", "p"}
    assert signals["required"]["value_type"] == signals["p"]["value_type"] == "number"
    assert signals["p"]["unit"] == "V" and signals["p"]["source_id"] == "lab"


@pytest.mark.parametrize("source,other", [("lab", "manual"), ("manual", "lab")])
def test_batch_source_conflict_is_atomic(model, source, other):
    for key in ("a", "b"):
        assert model.post("/api/nodes", json=dict(
            node_id=key, type_id="required", name=key, source_id=source)).is_success
    sample = dict(value=0, collected_at=12)
    samples = {"a": sample, "b": dict(sample, source_id=other)}
    batch = dict(source_id=source, samples=samples)
    before = model.get("/api/tree").json()
    error = model.post("/api/samples/batch", json=batch)
    assert error.status_code == 422 and "source_id" in error.json()["detail"]
    after = model.get("/api/tree").json()
    assert after["revision"] == before["revision"] and not after["latest"]
    assert not model.get("/api/signals/a/history").json()
    assert not model.get("/api/signals/b/history").json()
    samples["b"]["source_id"] = source
    assert model.post("/api/samples/batch", json=batch).json() == {"accepted": 2, "skipped": 0}
    latest = model.get("/api/tree").json()["latest"]
    for key in samples:
        assert latest[key]["source_id"] == source
        assert model.get(f"/api/signals/{key}/history").json()[0]["source_id"] == source
    # 两处来源相同，仍然不能写入配置属于其他来源的测点。
    assert model.post("/api/samples/batch", json=dict(
        source_id=other, samples={"a": dict(sample, source_id=other)})).status_code == 409


def test_display_rounding_does_not_change_alarms_or_history(model):
    display = dict(mode="fixed", digits=2)
    model.post("/api/nodes", json=dict(node_id="p", type_id="required", name="功率", display=display)).raise_for_status()
    model.put("/api/rules/low", json=dict(rule_id="low", node_id="p", name="低功率",
                                         operator="lt", threshold=80)).raise_for_status()
    model.post("/api/nodes/p/property", json={"value": 79.9998}).raise_for_status()
    assert model.get("/api/alerts/history").json()["items"][0]["sample"]["value"] == 79.9998
    model.patch("/api/nodes/p", json={"name": "功率计"}).raise_for_status()
    assert model.get("/api/tree").json()["signals"]["p"]["display"] == display
    for config in (dict(mode="scientific", digits=5), dict(mode="significant", digits=3),
                   dict(mode="fixed", digits=0), dict(mode="auto", digits=None), None):
        model.patch("/api/nodes/p", json={"display": config}).raise_for_status()
        assert model.get("/api/tree").json()["signals"]["p"]["display"] == config
    assert model.get("/api/signals/p/history").json()[0]["value"] == 79.9998


@pytest.mark.parametrize("invalid", [
    dict(mode="auto", digits=1), dict(mode="fixed"), dict(mode="fixed", digits=True),
    dict(mode="scientific", digits=0), dict(mode="significant", digits=16), dict(mode="wrong"),
])
def test_bad_display_is_atomic(model, invalid):
    model.post("/api/nodes", json=dict(node_id="p", type_id="required", name="功率")).raise_for_status()
    before = model.get("/api/tree").json()
    assert model.patch("/api/nodes/p", json=dict(display=invalid, name="不应生效")).status_code == 422
    assert model.get("/api/tree").json()["structure_revision"] == before["structure_revision"]


def test_display_requires_numeric_signal(model):
    display = dict(mode="fixed", digits=2)
    for policy in ("optional", "disabled"):
        assert model.post("/api/nodes", json=dict(type_id=policy, name="设备", display=display)).status_code == 422
    node = dict(node_id="b", type_id="required", name="开关", value_type="boolean")
    assert model.post("/api/nodes", json=node | dict(display=display)).status_code == 422
    model.post("/api/nodes", json=node).raise_for_status()
    assert model.patch("/api/nodes/b", json=dict(display=display)).status_code == 422


def test_display_survives_restart_and_optional_enable(tmp_path):
    config = Settings(db=str(tmp_path / "display.db"))
    with TestClient(create_app(config)) as http:
        kind = dict(type_id="device", name="设备", capabilities={"timeseries_signal": "optional"})
        http.put("/api/schema", json=dict(name="实验室", entity_types=[kind])).raise_for_status()
        http.post("/api/nodes", json=dict(type_id="device", name="计量仪", node_id="meter")).raise_for_status()
        display = dict(mode="scientific", digits=4)
        http.patch("/api/nodes/meter", json=dict(signal={"unit": "Pa"}, display=display)).raise_for_status()
    with TestClient(create_app(config)) as http:
        signal = http.get("/api/tree").json()["signals"]["meter"]
        assert signal["display"] == display and signal["unit"] == "Pa"
