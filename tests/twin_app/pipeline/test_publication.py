"""发布、旧图兼容和不可变训练包的恢复语义。"""

import io
import json
import logging
import tempfile
import zipfile

import pytest

from scripts.check_archive import inspect_archive
from .helpers import app, capture, draft, ingest, initialize, publish, run, session, source, step


def _write(src, dest):
    return [source("input", src), step("w", "write", {"x": "input"}, node_id=dest)]


def test_normalized_node_identity_cannot_bypass_writer_or_cycle(client):
    initialize(client, {"a": {"source_id": "pipeline"}, "b": {"source_id": "pipeline"}, "free": {}})
    saved = publish(client, _write("  a", " b "))
    assert [node["params"]["node_id"] for node in saved["nodes"]] == ["a", "b"]
    for nodes, reason in [(_write("free", " b "), "写入"), (_write(" b ", "a "), "循环")]:
        check = client.post("/api/pipelines/validate", json=draft(nodes, "other"))
        assert check.status_code == 422 and reason in check.text


def test_preexisting_conflict_blocks_execution_until_offending_flow_archived(client):
    initialize(client)
    ingest(client, 10, {"a": 3, "b": 5})
    publish(client, _write("a", "out"))
    extra = draft(_write("b", " out "), "old", version=1)
    db = client.app.state.service.store.db
    with db:
        db.execute("INSERT INTO flow_heads(id,version,published,modified) VALUES('old',1,1,0)")
        db.execute("INSERT INTO flow_versions(id,version,body,modified) VALUES('old',1,?,0)", (json.dumps(extra),))
    result = client.post("/api/pipelines/example/runs", json={})
    assert result.status_code == 422 and "写入" in result.text
    publish(client, [source("b")], "unrelated")
    assert run(client, "unrelated")["rows"][0][1] == 5
    client.delete("/api/pipelines/old?version=1").raise_for_status()
    assert run(client)["trace"]["published"]["out"]["value"] == 3


def test_published_trigger_is_independent_from_draft_and_archive_only_serves_versions(client):
    initialize(client)
    base = "/api/pipelines/example"
    v1 = publish(client, [source("a")], trigger=dict(kind="interval", seconds=30))
    v2 = client.put(base, json={**v1, "trigger": {"kind": "manual"}}).raise_for_status().json()
    for item in (v2, client.get("/api/pipelines").json()["items"][0]):
        assert item["trigger"]["kind"] == "manual"
        assert item["published_trigger"] == v1["trigger"]
    client.delete(base + "?version=2").raise_for_status()
    versions = client.get(base + "/versions").raise_for_status().json()["items"]
    assert [(v["version"], v["archived"]) for v in versions] == [(2, True), (1, True)]
    assert client.get(base).status_code == 404
    assert client.post(base + "/runs", json={}).status_code == 404
    assert client.post(base + "/enabled", json={"enabled": True, "version": 1}).status_code == 404
    assert client.put(base, json=versions[0]).status_code == 409
    assert client.get("/api/pipelines/unknown/versions").status_code == 404


def test_later_capture_at_same_time_takes_precedence_even_after_restart(tmp_path):
    path = tmp_path / "tied.db"
    with app(path) as http:
        initialize(http)
        session(http)
        capture(http, "first", {"a": 1}, 10)
        capture(http, "second", {"a": 2}, 10)
        publish(http, _write("a", "out"))
        run(http, capture_id="second")
    with app(path) as http:
        assert "同刻" in run(http, capture_id="first", status="failed")["error"]
        assert http.get("/api/tree").json()["latest"]["out"]["value"] == 2
        run(http, capture_id="second")


def test_dataset_search_filters_before_pagination(client):
    db = client.app.state.service.store.db
    rows = [dict(id=f"ds_{i}", name="早期实验 10% ΔT Ω" if i == 0 else "x", pipeline_id=f"model_{i}") for i in range(105)]
    with db:
        db.executemany("INSERT INTO flow_datasets VALUES(?,?,?)", [(r["id"], json.dumps(r), "{}") for r in rows])
    assert client.get("/api/datasets").json()["total"] == 105
    page = client.get("/api/datasets?limit=10&offset=100").json()
    assert page["total"] == 105 and page["items"] == list(reversed(rows[:5]))
    for term in ("早期", "10%", "MoDel_0", "ds_0", "ΔT Ω", "δt ω"):
        assert client.get("/api/datasets", params={"q": term}).json() == dict(items=[rows[0]], total=1)


def test_label_warning_follows_source_not_node_name(client):
    initialize(client)
    ingest(client, 1, {"a": 6})
    graph = [source("feature", "a"), source("target", "a", role="label"),
             step("table", "dataset", {"x": "feature", "y": "target"}, name="实验")]
    warnings = client.post("/api/pipelines/validate", json=draft(graph)).json()["warnings"]
    assert len(warnings) == 1 and "泄漏" in warnings[0]
    publish(client, graph)
    job = run(client, mode="history", start=1, end=2)
    meta = client.get("/api/datasets/" + job["dataset_id"]).json()
    assert meta["manifest"]["warnings"] == warnings and warnings[0] in job["logs"]
    for item, kind in zip(graph, ["before", "after"]):
        item["params"]["capture_kind"] = kind
    assert not client.post("/api/pipelines/validate", json=draft(graph)).json()["warnings"]


@pytest.mark.parametrize("prior", [True, False])
def test_run_failure_rolls_back_array_index_and_only_its_own_files(tmp_path, prior):
    path = tmp_path / "array.db"
    with app(path) as http:
        initialize(http, {"a": {}, "out": dict(source_id="pipeline", value_type="array",
                                                data_spec=dict(dtype="float64", shape=[1], dimensions=["time"]))})
        ingest(http, 10, {"a": 1})
        publish(http, [source("a"), step("w", "window", {"x": "a"}, method="stack", size=1),
                       step("save", "write", {"x": "w"}, node_id="out")])
        if prior:
            run(http)
        db = http.app.state.service.store.db
        db.execute("""CREATE TRIGGER break_run BEFORE UPDATE OF status ON flow_runs
                      WHEN NEW.status='succeeded' BEGIN SELECT raise(ABORT,'stop'); END""")
        attempt = run(http, status="failed")
        assert "published" not in attempt["trace"]
        assert db.execute("SELECT count(*) FROM observation_resources").fetchone()[0] == int(prior)
        assert ("out" in http.get("/api/tree").json()["latest"]) is prior
    assert inspect_archive(path) == (int(prior), 0, [])


def test_stage_cleanup_cannot_turn_a_committed_dataset_into_a_failure(tmp_path, monkeypatch, caplog):
    path = tmp_path / "stage.db"
    with caplog.at_level(logging.WARNING), app(path) as http:
        initialize(http)
        ingest(http, 10, {"a": 1})
        publish(http, [source("a"), step("data", "dataset", {"a": "a"}, name="实验")])
        original = tempfile.TemporaryDirectory.cleanup

        def cleanup(folder):
            original(folder)
            if "build-" in folder.name:
                raise PermissionError("simulated cleanup failure")

        monkeypatch.setattr(tempfile.TemporaryDirectory, "cleanup", cleanup)
        job = run(http, mode="history", start=10, end=11)
        assert http.get("/api/datasets/" + job["dataset_id"] + "/download").is_success
        assert http.get("/api/runs/" + job["id"]).json()["dataset_id"] == job["dataset_id"]
    # 运行终态先于暂存清理可见，关停时才保证后台工作线程已退出。
    assert "暂存目录清理失败" in caplog.text
    assert inspect_archive(path) == (0, 1, [])


def test_zip_only_copies_explicit_capture_timing(tmp_path):
    path = tmp_path / "time.db"
    with app(path) as http:
        initialize(http)
        session(http)
        timing = dict(clock_id="virtual_seconds", start_s=15.95, end_s=16.0, valid=True, sequence=4)
        context = dict(valid=True, private_note="not-in-zip", export_timing=dict(timing, private="not-in-zip"))
        http.post("/api/captures", json=dict(capture_id="ff", source_id="lab", session_id="session",
                  kind="fast", started_at=10, ended_at=11, samples={"a": dict(value=1, collected_at=11)},
                  context=context)).raise_for_status()
        publish(http, [source("a"), step("data", "dataset", {"a": "a"}, name="实验")])
        job = run(http, mode="history", session_id="session")
        url = "/api/datasets/" + job["dataset_id"] + "/download?format=zip"
        with zipfile.ZipFile(io.BytesIO(http.get(url).content)) as bundle:
            raw = bundle.read("captures.jsonl")
            assert b"not-in-zip" not in raw
            assert json.loads(raw)["timing"] == timing
            assert "captures.jsonl" in json.loads(bundle.read("manifest.json"))["files"]
    assert inspect_archive(path) == (0, 1, [])
