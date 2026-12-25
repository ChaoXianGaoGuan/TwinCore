"""普通上报与完整归档共用观测身份，重试不能改写读数。"""

import pytest
from fastapi.testclient import TestClient

from twin_app.config import Settings
from twin_app.domain.alerts import AlarmRule
from twin_app.domain.ontology import TwinSchema
from twin_app.domain.pipeline import Step
from twin_app.domain.signals import LatestValue
from twin_app.events.contracts import CaptureArchived, SamplesUpdated
from twin_app.server import create_app


SAMPLE = dict(value=3, source_at=10, collected_at=11, observation_id="e")
SCHEMA = TwinSchema(name="观测", entity_types=[dict(
    type_id="point", name="测点",
    capabilities={"timeseries_signal": "required", "connection_status": "optional"},
    properties=[dict(property_id="size", name="直径", value_type="number")],
)])


def prepare(http, mode="all"):
    service = http.app.state.service
    service.update_schema(SCHEMA)
    for key in "ab":
        service.create_node(node_id=key, type_id="point", name=key, source_id="lab",
                            connection=True, history={"mode": mode})
    service.put_rule(AlarmRule(node_id="a", rule_id="high", name="过高", operator="gt", threshold=30))
    return service


def send(http, samples, *, capture=None, source="lab"):
    payload = dict(source_id=source, samples=samples)
    if capture:
        return http.post("/api/captures", json=dict(payload, capture_id=capture, kind="frame",
                                                     started_at=10, ended_at=20))
    return http.post("/api/samples/batch", json=payload)


@pytest.mark.parametrize("url", ["/api/nodes/%20a%20/property", "/api/nodes/property?key=%20a%20"])
def test_manual_reply_uses_the_same_normalized_key_as_the_committed_sample(client, url):
    service = client.app.state.service
    service.update_schema(SCHEMA)
    service.create_node(node_id="a", type_id="point", name="a", source_id="manual")
    response = client.post(url, json=dict(value=7)).raise_for_status()
    assert response.json()["value"] == 7
    assert len(service.history("a", 10)) == 1


def test_normalized_duplicates_rejected_before_conversion(client):
    service = prepare(client)
    before = service.snapshot()
    bad = {"a": SAMPLE, " a\u3000": dict(SAMPLE, value=999)}
    for capture in (None, "invalid"):
        result = send(client, bad, capture=capture)
        assert result.status_code == 422 and "重复" in result.text
    states = {"a": True, " a ": False}
    assert client.post("/api/connections/batch", json=dict(source_id="manual", states=states)).status_code == 422
    with pytest.raises(ValueError, match="重复"):
        service.ingest("lab", {k: LatestValue(**v) for k, v in bad.items()})
    with pytest.raises(ValueError, match="重复"):
        service.update_connections("manual", states)
    # 属性和端口使用严格 Key，含空白的键直接无效。
    attrs = dict(properties={"size": 1, " size ": 2})
    assert client.patch("/api/nodes/a", json=attrs).status_code == 422
    with pytest.raises(ValueError):
        Step(id="test", op="preview", inputs={"x": {"node": "a"}, " x ": {"node": "b"}})
    assert service.snapshot() == before
    assert not service.history("a", 1) and not service.incidents()
    assert client.get("/api/captures/invalid").status_code == 404
    send(client, {" a ": SAMPLE}).raise_for_status()
    assert service.snapshot()["latest"]["a"].value == 3


@pytest.mark.parametrize("initial", [None, "first"])
@pytest.mark.parametrize("mode", ["all", "disabled"])
def test_identity_conflict_rejects_whole_batch_and_both_routes(client, initial, mode):
    service = prepare(client, mode)
    send(client, {"a": SAMPLE}, capture=initial).raise_for_status()
    before = service.snapshot()
    seen = []
    service.subscribe(SamplesUpdated, "samples_test", seen.append)
    service.subscribe(CaptureArchived, "archive_test", seen.append)
    for capture in (None, "other"):
        for change in ({"value": 999}, {"source_at": 9}, {"source_at": 12}, {"source_at": None}):
            samples = {"b": SAMPLE, "a": SAMPLE | change}
            result = send(client, samples, capture=capture)
            assert result.status_code == 409 and "观测标识" in result.text
    assert not seen and service.snapshot() == before
    assert not service.incidents() and not service.history("b", 1)
    assert [s.value for s in service.history("a", 2)] == ([3] if mode == "all" else [])
    assert client.get("/api/captures/other").status_code == 404


def test_retry_append_to_capture_and_reopen(tmp_path):
    config = Settings(db=str(tmp_path / "retry.db"))
    with TestClient(create_app(config)) as http:
        service = prepare(http)
        seen = []
        service.subscribe(CaptureArchived, "capture_test", seen.append)
        send(http, {"a": SAMPLE}).raise_for_status()
        recheck = dict(SAMPLE, value=3.0, collected_at=12)
        for _ in range(2):
            send(http, {"a": recheck, "b": SAMPLE}, capture="original").raise_for_status()
        assert seen == [CaptureArchived("original")]
        assert send(http, {"a": recheck}, capture="duplicate").status_code == 409
        send(http, {"a": dict(SAMPLE, collected_at=13)}).raise_for_status()
        latest = service.snapshot()["latest"]["a"]
        assert (latest.collected_at, latest.capture_id) == (13, "original")
        assert [s.collected_at for s in service.history("a", 10)] == [11]
    with TestClient(create_app(config)) as http:
        service = http.app.state.service
        assert service.snapshot()["latest"]["a"].capture_id == "original"
        send(http, {"a": dict(SAMPLE, observation_id="second", source_at=20, value=4)}).raise_for_status()
        # 重启和新观测覆盖实时值后，历史和归档仍能发现旧标识的冲突。
        assert send(http, {"a": dict(SAMPLE, value=99)}).status_code == 409
        service.edit_node("a", source_id="other")
        send(http, {"a": dict(SAMPLE, value=9)}, source="other").raise_for_status()
        assert service.snapshot()["latest"]["a"].value == 9


@pytest.mark.parametrize("initial,mode", [(None, "all"), ("first", "disabled")])
def test_persisted_identity_works_without_latest(tmp_path, initial, mode):
    config = Settings(db=str(tmp_path / "retention.db"))
    with TestClient(create_app(config)) as http:
        service = prepare(http, mode)
        send(http, {"a": SAMPLE}, capture=initial).raise_for_status()
        service.edit_node("a", history={"mode": "disabled"})
    with TestClient(create_app(config)) as http:
        assert not http.get("/api/tree").json()["latest"]
        assert send(http, {"a": dict(SAMPLE, value=99)}).status_code == 409
        assert send(http, {"a": dict(SAMPLE, value=99)}, capture="c").status_code == 409
        send(http, {"a": dict(SAMPLE, collected_at=15)}).raise_for_status()
        assert http.get("/api/tree").json()["latest"]["a"]["collected_at"] == 15


def test_quality_transitions_and_missing_source_time(client):
    service = prepare(client)
    sample = dict(SAMPLE, source_at=None)
    for collected in (10, 11):
        send(client, {"a": dict(sample, collected_at=collected)}).raise_for_status()
    assert len(service.history("a", 5)) == 1
    assert service.snapshot()["latest"]["a"].collected_at == 11
    for collected in (12, 13):
        status = dict(sample, value=None, quality="unavailable", collected_at=collected)
        send(client, {"a": status}).raise_for_status()
    assert service.incidents()[0]["active"]
    send(client, {"a": dict(sample, observation_id="restored", collected_at=14)}).raise_for_status()
    assert not service.incidents()[0]["active"]
    assert [s.quality for s in service.history("a", 5)] == ["good", "unavailable", "good"]


@pytest.mark.parametrize("stamp", [10, 11])
@pytest.mark.parametrize("clock", [None, 10])
def test_old_identity_cannot_reactivate_an_alarm_even_when_clocks_tie(client, stamp, clock):
    service = prepare(client)
    high = dict(value=100, source_at=clock, collected_at=10, observation_id="old")
    low = dict(value=1, source_at=clock, collected_at=stamp, observation_id="new")
    send(client, {"a": high}).raise_for_status()
    send(client, {"a": low}).raise_for_status()
    send(client, {"a": dict(high, collected_at=12)}).raise_for_status()
    assert service.snapshot()["latest"]["a"].value == 1
    assert [s.value for s in service.history("a", 5)] == [100, 1]
    [incident] = service.incidents()
    assert not incident["active"]


def test_repoll_cannot_rewind_clock_or_clear_newer_quality_failure(client):
    service = prepare(client)
    sample = dict(SAMPLE, source_at=None)
    for stamp in (10, 15, 13):
        send(client, {"a": dict(sample, collected_at=stamp)}).raise_for_status()
    assert service.snapshot()["latest"]["a"].collected_at == 15
    send(client, {"a": dict(sample, quality="bad", value=None, collected_at=16)}).raise_for_status()
    send(client, {"a": dict(sample, collected_at=17)}).raise_for_status()
    assert service.snapshot()["latest"]["a"].quality == "bad" and service.incidents()[0]["active"]
    send(client, {"a": dict(sample, collected_at=18, observation_id="fresh")}).raise_for_status()
    assert not service.incidents()[0]["active"]


def test_conflicting_array_does_not_leave_a_resource(client):
    service = prepare(client)
    spec = dict(dtype="uint8", shape=[1])
    service.create_node(node_id="image", name="图", type_id="point", source_id="lab",
                        value_type="array", data_spec=spec)
    first = dict(SAMPLE, value=dict(spec, data_b64="AQ=="))
    send(client, {"image": first}).raise_for_status()
    archive = service.store.archive
    files = list(archive.root.iterdir())
    other = dict(SAMPLE, value=dict(spec, data_b64="Ag=="))
    assert send(client, {"image": other}, capture="conflict").status_code == 409
    assert list(archive.root.iterdir()) == files and files[0].read_bytes() == b"\x01"
    assert service.store.db.execute("SELECT count(*) FROM observation_resources").fetchone()[0] == 1
