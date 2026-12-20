"""单条创建的能力意图和批量采样的来源一致性。"""

import pytest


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
