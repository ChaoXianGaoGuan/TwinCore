import ast
import base64
import csv
import hashlib
import io
import json
import struct
import zipfile

import pytest

from twin_app.domain.signals import LatestValue
from .helpers import app, capture, draft, ingest, initialize, publish, run, session, source, step


def target(**columns):
    return step("table", "dataset", columns, name="导出测试")


def test_history_intervals_missing_and_snapshot(client):
    initialize(client, {"a": {"unit": "mW"}, "b": {"unit": "℃"}})
    ingest(client, 1, {"a": 1000, "b": 25})
    ingest(client, 1.2, {"a": 2000})
    ingest(client, 2, {"a": 0})
    ingest(client, 3, {"b": None}, quality="bad")
    ingest(client, 4, {"a": 2500})
    ingest(client, 5, {"a": 3000, "b": 15})
    nodes = [source("a", aggregation="mean"), source("b"), step("w", "convert", {"x": "a"}, unit="W"),
             target(power="w", temperature="b")]
    publish(client, nodes)
    options = dict(mode="history", start=1, end=5, step_s=1, fill="forward", max_age_s=2)
    dataset = run(client, **options)
    assert dataset["columns"] == ["timestamp", "power", "temperature"]
    assert dataset["quality"]["a"]["filled"] == 1
    assert dataset["quality"]["b"] == dict(total=4, missing=2, invalid=1, filled=1)
    assert dataset["rows"] == [[1, 1.5, 25], [2, 0, 25], [3, 0, None], [4, 2.5, None]]
    url = "/api/datasets/" + dataset["dataset_id"]
    info = client.get(url).json()
    assert not info["has_arrays"] and info["manifest"]["field_specs"]["power"]["unit"] == "W"
    csv_data = client.get(url + "/download").content
    assert list(csv.reader(io.StringIO(csv_data.decode("utf-8-sig"))))[0] == dataset["columns"]
    ingest(client, 1.8, {"a": 0.5})
    assert client.get(url + "/download").content == csv_data
    dropped = run(client, **options, missing="drop")
    assert dropped["row_count"] == 2
    assert dropped["dataset_id"] != dataset["dataset_id"]
    assert dropped["rows"][0] != dataset["rows"][0]
    assert "缺失" in run(client, **options, missing="fail", status="failed")["error"]
    assert len(client.get("/api/datasets").json()["items"]) == 2


@pytest.mark.parametrize("memory", [False, True])
def test_archived_images_npy_origin_and_inactive_history(tmp_path, memory):
    path = ":memory:" if memory else tmp_path / "source.sqlite3"
    with app(path) as http:
        initialize(http, {"image": dict(value_type="array", data_spec=dict(dtype="uint16", shape=[2, 2]),
                                        history={"mode": "disabled"}),
                          "depth": dict(origin="truth", history={"mode": "disabled"})})
        session(http)
        pixels = struct.pack("<4H", 0, 1, 2, 3)
        image = dict(dtype="uint16", shape=[2, 2], data_b64=base64.b64encode(pixels).decode())
        for i in range(2):
            capture(http, "c" + str(i), dict(image=image, depth=0.9), stamp=2 + i)
        capture(http, "invalid", dict(image=image, depth=0.7), stamp=4, valid=False)
        http.post("/api/sessions/session/close", json=dict(ended_at=4)).raise_for_status()
        assert http.get("/api/signals/image/history").json() == []
        invalid = [source("depth"), target(label="depth")]
        assert http.post("/api/pipelines/validate", json=draft(invalid)).status_code == 422
        invalid = [source("depth", role="label"), step("leak", "formula", {"x": "depth"}, expression="x+0")]
        assert http.post("/api/pipelines/validate", json=draft(invalid)).status_code == 422
        nodes = [source("img", "image"), source("y", "depth", role="label"),
                 step("peak", "stats", {"x": "img"}, method="max"),
                 step("pixel", "index", {"x": "img"}, indices=[1, 0]),
                 target(image="img", label="y", intensity="peak", pixel="pixel")]
        publish(http, nodes)
        options = dict(mode="history", session_id="session", missing="drop")
        preview = http.post("/api/pipelines/preview", json=dict(pipeline=draft(nodes), options=options))
        assert preview.json()["rows"][0][1]["nbytes"] == 8
        assert http.get("/api/datasets").json()["items"] == []
        saved = run(http, **options)
        assert saved["row_count"] == 2 and saved["quality"]["img"]["invalid"] == 1
        assert saved["rows"][0][2:] == [0.9, 3, 2]
        url = f"/api/datasets/{saved['dataset_id']}/download?format=zip"
        archive = http.get(url).raise_for_status().content
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            manifest = json.loads(bundle.read("manifest.json"))
            assert manifest["features"] == ["image", "intensity", "pixel"]
            assert manifest["labels"] == ["label"] and manifest["schema_version"] == 1
            assert manifest["files"]["data.csv"] == hashlib.sha256(bundle.read("data.csv")).hexdigest()
            lines = [json.loads(line) for line in bundle.read("lineage.jsonl").splitlines()]
            assert [row["inputs"]["img"]["capture_id"] for row in lines] == ["c0", "c1"]
            assert len([k for k in bundle.namelist() if k.endswith(".npy")]) == 1
            assert manifest["array_count"] == 1
            assert manifest["array_index_sha256"] == hashlib.sha256(
                (saved["rows"][0][1] + "\n").encode("ascii")).hexdigest()
            npy = bundle.read(saved["rows"][0][1])
            assert npy[:8] == b"\x93NUMPY\x01\x00"
            offset = struct.unpack("<H", npy[8:10])[0] + 10
            assert ast.literal_eval(npy[10:offset].decode().strip()) == dict(descr="<u2", fortran_order=False,
                                                                            shape=(2, 2))
            assert npy[offset:] == pixels
            assert (offset % 64) == 0
    if not memory:
        with app(path) as http:
            assert http.get(url).content == archive


def test_input_breaks_and_escaped_text(client):
    initialize(client, {"text": {"value_type": "string"}})
    ingest(client, 0, {"text": "=10+2"})
    ingest(client, 1, {"text": "正常,内容"})
    publish(client, [source("text"), target(raw="text")])
    result = run(client, mode="history", start=0, end=2)
    url = "/api/datasets/" + result["dataset_id"] + "/download?format=zip"
    with zipfile.ZipFile(io.BytesIO(client.get(url).content)) as bundle:
        rows = list(csv.reader(io.StringIO(bundle.read("data.csv").decode("utf-8-sig"))))
        assert rows[1][1] == "'=10+2" and rows[2][1] == "正常,内容"
        lines = bundle.read("lineage.jsonl").splitlines()
        assert json.loads(lines[0])["escaped"] == ["raw"]
        assert json.loads(lines[1])["escaped"] == []


def test_window_and_replay_excludes_future_observations(client):
    initialize(client)
    for i in range(1, 5):
        ingest(client, i, {"a": i})
    publish(client, [source("a"), step("window", "window", {"x": "a"}, size=3, method="mean"),
                     step("w", "write", {"x": "window"}, node_id="out")])
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE samples SET recorded_at=timeline_at")
        db.execute("UPDATE samples SET recorded_at=10 WHERE timeline_at=4")
    live = run(client)
    assert live["rows"][0][1] == 3
    replay = run(client, mode="replay", start=1, end=5)
    assert replay["rows"] == [[1, None], [2, None], [3, 2]]
    assert len(client.get("/api/signals/out/history").json()) == 1
    history = run(client, mode="history", start=1, end=5)
    assert history["rows"][-1] == [4, 3]
    assert not history["dataset_id"]


def test_pages_and_preview_are_bounded(client):
    initialize(client)
    svc = client.app.state.service
    for i in range(1050):
        svc.ingest("lab", {"a": LatestValue(value=i, collected_at=i)})
    nodes = [source("a"), target(raw="a")]
    publish(client, nodes)
    opts = dict(mode="history", start=0, end=1050)
    preview = client.post("/api/pipelines/preview", json=dict(pipeline=draft(nodes), options=opts)).json()
    assert len(preview["rows"]) == 50 and not preview["dataset_id"]
    saved = run(client, **opts)
    assert saved["row_count"] == 1050 and len(saved["rows"]) == 50
    data = client.get("/api/datasets/" + saved["dataset_id"] + "/download").content
    assert len(data.splitlines()) == 1051
