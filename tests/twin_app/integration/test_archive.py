"""仿真与真实设备无关的标量、图像和采集批次集成测试。"""

import json
import math
import sqlite3
import struct
from base64 import b64encode
from contextlib import closing
from hashlib import sha256
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from twin_app.config import Settings
from twin_app.domain.archive import CaptureInput, SampleInput
from twin_app.domain.signals import LatestValue
from twin_app.events.contracts import SamplesUpdated
from twin_app.server import create_app


PIXELS = struct.pack("<4H", 1000, 0, 65535, 750)
SPEC = dict(dtype="uint16", shape=[2, 2], unit="count", semantic="image", dimensions=["row", "col"])
IMAGE = dict(dtype="uint16", shape=[2, 2], data_b64=b64encode(PIXELS).decode())
SESSION = dict(session_id="test.01", name="台架", started_at=5, subject_id="pd", source_id="lab",
               context=dict(calibration="v2", clock="virtual_s"))


def prepare(client):
    types = [dict(type_id="point", name="测点", capabilities=dict(timeseries_signal="optional"))]
    client.put("/api/schema", json=dict(name="实验台", entity_types=types)).raise_for_status()
    for key, name, spec in [
        ("ccd", "后置图像", dict(value_type="array", data_spec=SPEC)),
        ("pd", "功率", dict(value_type="number", history={"mode": "on_change"})),
        ("depth", "真值", dict(value_type="number", origin="truth", history={"mode": "disabled"})),
    ]:
        payload = dict(type_id="point", name=name, node_id=key, source_id="lab", **spec)
        client.post("/api/nodes", json=payload).raise_for_status()


def capture(key="c1", t=10, **kwargs):
    return dict(capture_id=key, kind="frame", source_id="lab", started_at=t, ended_at=t + 1,
                context=dict(t_s=80, config="v1"), expected=["ccd", "pd", "depth"],
                samples=dict(ccd=dict(value=IMAGE, collected_at=t + 1),
                             pd=dict(value=0.98, collected_at=t + 0.1),
                             depth=dict(value=1, collected_at=t))) | kwargs


@pytest.mark.parametrize("memory", [True, False])
def test_capture_lifecycle_retries_and_complete_archive(tmp_path, memory):
    db = ":memory:" if memory else str(tmp_path / "capture.db")
    with TestClient(create_app(Settings(db=db))) as http:
        prepare(http)
        s = http.post("/api/sessions", json=SESSION).raise_for_status().json()
        assert s["status"] == "active" and s["capture_count"] == 0
        assert http.post("/api/sessions", json=SESSION).json() == s
        assert http.post("/api/sessions", json=SESSION | dict(name="重复")).status_code == 409
        payload = capture(session_id=s["session_id"])
        with http.websocket_connect("/ws/live") as socket:
            assert socket.receive_json()["kind"] == "resync"
            first = http.post("/api/captures", json=payload).raise_for_status().json()
            change = socket.receive_json()
            assert change["kind"] == "samples"
            assert "data_b64" not in str(change) and "data_b64" not in str(first)
        assert first["sample_count"] == 3 and first["status"] == "completed"
        assert first["signals"]["ccd"]["data_spec"] == SPEC
        assert first["samples"]["depth"]["origin"] == "truth"
        assert first["samples"]["ccd"]["capture_id"] == "c1"
        ref = first["samples"]["ccd"]["value"]
        uid = sha256(PIXELS).hexdigest()
        assert ref == dict(resource_id=uid, shape=[2, 2], dtype="uint16", nbytes=len(PIXELS))
        assert http.get(f"/api/resources/{uid}").content == PIXELS
        assert http.get("/api/resources/unknown").status_code == 404
        assert http.get("/api/tree").json()["latest"]["ccd"]["value"] == ref
        assert change["events"][0]["samples"]["ccd"]["value"] == ref
        revision = http.get("/api/tree").json()["revision"]
        payload["expected"].reverse()
        payload["samples"]["pd"].update(quality="good", source_id="lab")
        assert http.post("/api/captures", json=payload).json() == first
        assert http.post("/api/captures", json=payload | dict(context={})).status_code == 409
        assert http.get("/api/tree").json()["revision"] == revision
        nxt = capture("c2", 11, session_id=s["session_id"])
        second = http.post("/api/captures", json=nxt).raise_for_status().json()
        assert second["seq"] > first["seq"] and second["recorded_at"] >= first["recorded_at"]
        assert len(http.get("/api/signals/pd/history").json()) == 1
        assert http.get("/api/signals/depth/history").json() == []
        assert second["samples"]["pd"]["value"] == 0.98
        assert second["samples"]["depth"]["value"] == 1
        assert http.get("/api/sessions/test.01").json()["capture_count"] == 2
        assert http.get("/api/sessions?source_id=other").json()["total"] == 0
        page = http.get("/api/captures?source_id=lab&session_id=test.01&kind=frame&limit=1").json()
        assert page["total"] == 2 and page["items"][0]["capture_id"] == "c2"
        assert "samples" not in page["items"][0]
        assert http.get("/api/captures?kind=other").json()["total"] == 0
        assert http.get("/api/captures?offset=1").json()["items"][0]["capture_id"] == "c1"
        assert http.get("/api/captures/c1").json() == first
        endpoint = "/api/sessions/test.01/close"
        assert http.post(endpoint, json={"ended_at": 11}).status_code == 422
        for _ in range(2):
            assert http.post(endpoint, json={"ended_at": 12}).json()["status"] == "completed"
        assert http.post(endpoint, json={"ended_at": 13}).status_code == 409
        new = capture("c3", 14, session_id=s["session_id"])
        assert http.post("/api/captures", json=new).status_code == 409
        assert http.post("/api/captures", json=payload).json() == first
        db = http.app.state.service.store.db
        assert db.execute("SELECT count(*) FROM observation_resources").fetchone()[0] == 1
        assert db.execute("SELECT min(recorded_at) FROM samples").fetchone()[0] >= first["recorded_at"]


def test_standalone_samples_do_not_invent_capture_and_keep_provenance(client):
    prepare(client)
    batch = dict(source_id="lab", samples=capture()["samples"])
    assert client.post("/api/samples/batch", json=batch).json() == {"accepted": 3, "skipped": 0}
    assert client.get("/api/captures").json()["total"] == 0
    assert client.get("/api/sessions").json()["total"] == 0
    latest = client.get("/api/tree").json()["latest"]
    assert latest["depth"]["origin"] == "truth" and latest["ccd"]["capture_id"] is None
    assert client.get("/api/resources/" + latest["ccd"]["value"]["resource_id"]).content == PIXELS
    for source in ("pipeline", "other"):
        client.patch("/api/nodes/depth", json={"source_id": source}).raise_for_status()
        assert client.get("/api/tree").json()["signals"]["depth"]["origin"] == "truth"
    assert client.patch("/api/nodes/depth", json={"origin": "instrument"}).status_code == 422
    assert client.post("/api/captures", json=capture()).status_code == 409


def test_capture_survives_edits_restart_and_resource_damage(tmp_path):
    config = Settings(db=str(tmp_path / "archive.db"))
    with TestClient(create_app(config)) as http:
        prepare(http)
        saved = http.post("/api/captures", json=capture()).raise_for_status().json()
        http.patch("/api/nodes/ccd", json={"name": "新名称"}).raise_for_status()
        archive = http.app.state.service.store.archive
        uid = saved["samples"]["ccd"]["value"]["resource_id"]
        content, = archive.root.glob("*.bin")
        assert content.read_bytes() == PIXELS
    with TestClient(create_app(config)) as http:
        assert http.get("/api/captures/c1").json() == saved
        assert http.get("/api/tree").json()["latest"]["ccd"]["value"]["resource_id"] == uid
        assert http.get("/api/resources/" + uid).content == PIXELS
        assert http.patch("/api/nodes/depth", json={"signal": False}).status_code == 409
        content.write_bytes(b"x" * len(PIXELS))
        assert http.get("/api/resources/" + uid).status_code == 503
        assert http.post("/api/captures", json=capture()).status_code == 503
        assert content.read_bytes() == b"x" * len(PIXELS)
        content.unlink()
        assert http.get("/api/resources/" + uid).status_code == 503
        revision = http.get("/api/tree").json()["revision"]
        assert http.post("/api/captures", json=capture()).json() == saved
        assert http.get("/api/resources/" + uid).content == PIXELS
        assert http.get("/api/tree").json()["revision"] == revision


def test_invalid_and_forged_inputs_do_not_publish(client):
    prepare(client)
    payload = capture()
    before = client.get("/api/tree").json()
    assert client.post("/api/captures", json=payload | dict(session_id="unknown")).status_code == 404
    assert client.post("/api/captures", json=payload | dict(expected=["ccd"])).status_code == 422
    assert client.post("/api/captures", json=payload | dict(source_id="wrong")).status_code == 409
    assert client.post("/api/captures", json=payload | dict(ended_at=1)).status_code == 422
    for bad in [
        dict(value=IMAGE | {"shape": [4]}), dict(value=IMAGE | {"data_b64": "12345"}),
        dict(value=IMAGE | {"data_b64": "!" * 12}), dict(value=123),
        dict(value=dict(resource_id=sha256(PIXELS).hexdigest(), dtype="uint16", shape=[2, 2], nbytes=8)),
        dict(capture_id="forged"), dict(origin="instrument"),
    ]:
        rows = payload["samples"] | {"ccd": payload["samples"]["ccd"] | bad}
        assert client.post("/api/captures", json=payload | dict(samples=rows)).status_code == 422
    unknown = payload["samples"] | dict(missing=dict(value=2, collected_at=13))
    assert client.post("/api/captures", json=payload | dict(samples=unknown, expected=None)).status_code == 404
    assert client.get("/api/captures/c1").status_code == 404
    assert client.get("/api/tree").json()["revision"] == before["revision"]
    assert client.get("/api/resources/" + sha256(PIXELS).hexdigest()).status_code == 404
    archive = client.app.state.service.store.archive
    assert not archive.root.exists() or not list(archive.root.iterdir())


def test_pipeline_reserved_source_accepts_internal_mixed_batch_only(client):
    prepare(client)
    service = client.app.state.service
    for key in ("pd", "ccd"):
        client.patch(f"/api/nodes/{key}", json=dict(source_id="pipeline")).raise_for_status()
    samples = {k: v for k, v in capture()["samples"].items() if k in ("pd", "ccd")}
    assert client.post("/api/samples/batch", json=dict(source_id="pipeline", samples=samples)).status_code == 409
    assert client.post("/api/captures", json=capture(source_id="pipeline")).status_code == 409
    batch = {key: SampleInput(**sample) for key, sample in samples.items()}
    seen = []
    service.subscribe(SamplesUpdated, "verify", seen.append)
    assert service.ingest("pipeline", batch, internal=True) == 0
    assert len(seen) == 1 and seen[0].samples.keys() == samples.keys()
    assert service.snapshot()["latest"]["pd"].origin == "estimate"
    bad = LatestValue(value=service.snapshot()["latest"]["ccd"].value, collected_at=15)
    with pytest.raises(ValueError):
        service.ingest("pipeline", {"ccd": bad}, internal=True)


def test_archive_sql_failure_rolls_back_resources_before_publication(client):
    prepare(client)
    service = client.app.state.service
    db = service.store.db
    seen = []
    service.subscribe(SamplesUpdated, "verify", seen.append)
    db.execute("""CREATE TRIGGER fail AFTER INSERT ON capture_samples
                  BEGIN SELECT RAISE(ABORT, 'archive failure'); END""")
    before = service.snapshot()
    with pytest.raises(sqlite3.IntegrityError):
        service.capture(CaptureInput(**capture()))
    assert service.snapshot() == before and not seen
    assert not db.in_transaction and not list(service.store.archive.root.iterdir())
    for table in ("captures", "capture_samples", "observation_resources", "samples"):
        assert not db.execute(f"SELECT * FROM {table}").fetchall()
    db.execute("DROP TRIGGER fail")
    # 普通历史独立失败后，仍能读取完整采集档案。
    db.execute("""CREATE TRIGGER fail AFTER INSERT ON samples
                  BEGIN SELECT RAISE(ABORT, 'history failure'); END""")
    service.capture(CaptureInput(**capture()))
    assert len(seen) == 1 and service.history("pd", 1) == []
    assert client.get("/api/captures/c1").json()["samples"]["pd"]["value"] == 0.98


def test_legacy_scalar_restart_preserves_clock_and_identity(tmp_path):
    db_path = tmp_path / "old.db"
    schema = dict(name="旧库", entity_types=[
        dict(type_id="meter", name="仪表", capabilities=dict(timeseries_signal="required"))
    ])
    with closing(sqlite3.connect(db_path)) as db, db:
        db.executescript("""
            CREATE TABLE template(id INTEGER PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE instances(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE signal_configs(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE samples(seq INTEGER PRIMARY KEY,node TEXT,body TEXT,late INTEGER NOT NULL DEFAULT 0);
        """)
        db.execute("INSERT INTO template VALUES(1,?)", (json.dumps(schema),))
        db.execute("INSERT INTO instances VALUES('p',?)", (json.dumps(dict(
            node_id="p", type_id="meter", name="压力计")),))
        db.execute("INSERT INTO signal_configs VALUES('p',?)", (json.dumps(dict(
            unit="Pa", source_id="lab", value_type="number")),))
        db.execute("INSERT INTO samples(node,body) VALUES('p',?)", (json.dumps(dict(
            source_id="lab", value=0, source_at=0, collected_at=2, observation_id="first", quality="good")),))
    for attempt in range(2):
        with TestClient(create_app(Settings(db=str(db_path)))) as http:
            tree = http.get("/api/tree").json()
            signal = tree["signals"]["p"]
            assert signal["data_spec"]["dtype"] == "float64" and signal["data_spec"]["unit"] == "Pa"
            assert tree["latest"]["p"]["origin"] == "instrument"
            assert signal["origin"] == ("instrument" if not attempt else "manual")
            history = http.get("/api/signals/p/history").json()
            assert history[0]["timeline_at"] == 0 and history[0]["capture_id"] is None
            db = http.app.state.service.store.db
            assert db.execute("SELECT recorded_at FROM samples").fetchone()[0] is None
            if not attempt:
                http.patch("/api/nodes/p", json=dict(source_id="manual")).raise_for_status()
    assert not (tmp_path / "old.db.objects").exists()


def test_capture_membership_is_unique_even_when_ordinary_history_disabled(client):
    prepare(client)
    first = capture()
    first["samples"]["depth"]["observation_id"] = "stable"
    saved = client.post("/api/captures", json=first).raise_for_status().json()
    first.pop("expected")
    assert client.post("/api/captures", json=first).json() == saved
    first["capture_id"] = "another"
    assert client.post("/api/captures", json=first).status_code == 409
    assert client.get("/api/captures").json()["total"] == 1
    assert client.get("/api/resources/" + sha256(PIXELS).hexdigest()).content == PIXELS
    first["samples"]["depth"].update(observation_id="new")
    first["samples"]["pd"].update(observation_id="stable")  # 可以跨测点复用同一设备序号。
    client.post("/api/captures", json=first).raise_for_status()


def test_late_capture_and_unavailable_array_preserve_quality_and_realtime(client):
    prepare(client)
    client.post("/api/sessions", json=SESSION).raise_for_status()
    recent = capture("new", 20, session_id=SESSION["session_id"])
    recent["samples"]["ccd"].update(value=None, quality="unavailable")
    newest = client.post("/api/captures", json=recent).raise_for_status().json()
    assert newest["samples"]["ccd"]["value"] is None
    older = capture("old", 10, session_id=SESSION["session_id"])
    client.post("/api/captures", json=older).raise_for_status()
    latest = client.get("/api/tree").json()["latest"]["ccd"]
    assert latest["quality"] == "unavailable" and latest["capture_id"] == "new"
    row = client.get("/api/signals/ccd/history").json()[-1]
    assert row["late"] and row["capture_id"] == "old"
    command = dict(status="interrupted", ended_at=21)
    assert client.post("/api/sessions/test.01/close", json=command).json()["status"] == "interrupted"
    assert client.get("/api/sessions/test.01").json()["status"] == "interrupted"
    rule = dict(name="图像", rule_id="over", node_id="ccd", operator="eq", threshold=1)
    assert client.put("/api/rules/over", json=rule).status_code == 422


def test_manual_truth_and_illegal_origin_bindings(client):
    prepare(client)
    client.patch("/api/nodes/depth", json=dict(source_id="manual")).raise_for_status()
    result = client.post("/api/nodes/depth/property", json=dict(value=1)).raise_for_status().json()
    assert result["origin"] == "truth" and result == client.get("/api/tree").json()["latest"]["depth"]
    data = dict(type_id="point", node_id="result", name="计算值", value_type="number",
                source_id="pipeline", origin="instrument")
    assert client.post("/api/nodes", json=data).status_code == 422
    forged = dict(source_id="lab", samples=dict(pd=dict(
        value=2, collected_at=9, origin="instrument", capture_id="fake")))
    assert client.post("/api/samples/batch", json=forged).status_code == 422


def test_resource_write_error_keeps_state_unpublished(client, monkeypatch):
    prepare(client)
    service = client.app.state.service
    archive = service.store.archive
    before = service.snapshot()

    def abort(*args):
        raise OSError("disk offline")

    monkeypatch.setattr(archive, "_publish_file", abort)
    for route, request in (("captures", capture()), ("samples/batch", dict(
            source_id="lab", samples=capture()["samples"]))):
        assert client.post("/api/" + route, json=request).status_code == 503
        assert service.snapshot() == before
        assert not list(archive.root.iterdir())
        assert not service.store.db.execute("SELECT * FROM observation_resources").fetchall()


def test_coarse_receipt_clock_and_independent_cursor_across_restarts(tmp_path, monkeypatch):
    # 模拟一个系统时钟周期内的连续写入。只替换归档模块的时间来源。
    stamp = 1_700_000_000
    clock = SimpleNamespace(time_ns=lambda: stamp * 1_000_000_000)
    monkeypatch.setattr("twin_app.persistence.archive.time", clock)
    config = Settings(db=str(tmp_path / "clock.db"))
    with TestClient(create_app(config)) as http:
        prepare(http)
        store = http.app.state.service.store
        first = http.post("/api/captures", json=capture()).raise_for_status().json()
        assert first["recorded_at"] == stamp and first["sample_cursor"] == 0
        times = store.db.execute("SELECT recorded_at FROM samples ORDER BY seq").fetchall()
        assert [r[0] for r in times] == [math.nextafter(stamp, math.inf)] * 2
        ordinary = dict(source_id="lab", samples=dict(pd=dict(value=3, collected_at=13)))
        http.post("/api/samples/batch", json=ordinary).raise_for_status()
        second = http.post("/api/captures", json=capture("c2", 15)).raise_for_status().json()
        seq, received = store.db.execute("SELECT seq,recorded_at FROM samples WHERE seq=3").fetchone()
        assert seq == second["sample_cursor"]
        assert times[-1][0] < received < second["recorded_at"]
        with store.db:
            store.db.execute("UPDATE captures SET body=json_remove(body,'$.sample_cursor') WHERE seq=1")
    stamp -= 3600
    with TestClient(create_app(config)) as http:
        assert http.get("/api/captures/c1").json()["sample_cursor"] is None
        assert http.get("/api/captures/c2").json() == second
        third = http.post("/api/captures", json=capture("c3", 17)).raise_for_status().json()
        assert third["recorded_at"] == stamp and third["sample_cursor"] > second["sample_cursor"]
