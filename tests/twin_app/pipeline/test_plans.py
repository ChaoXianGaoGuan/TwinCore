import math

import pytest

from twin_app.domain.operators import conversion, formula, from_wire
from twin_app.domain.signals import DataSpec
from .helpers import app, draft, initialize, ingest, publish, run, source, step


def test_version_immutability_drafts_and_dependencies(tmp_path):
    path = tmp_path / "case.db"
    with app(path) as http:
        initialize(http)
        ingest(http, 10, {"a": 1.25, "b": 0})
        nodes = [source("a"), step("w", "write", {"x": "a"}, node_id="out")]
        saved = publish(http, nodes)
        assert saved["published_version"] == 1 and not saved["enabled"]
        saved["nodes"][0]["params"]["node_id"] = "b"
        saved["published_version"] = 777
        saved["enabled"] = True
        route = "/api/pipelines/example"
        changed = http.put(route, json=saved).raise_for_status().json()
        assert changed["version"] == 2 and changed["published_version"] == 1 and not changed["enabled"]
        assert http.put(route, json=saved).status_code == 409
        assert http.post(route + "/publish", json=dict(version=1)).status_code == 409
        assert [e["version"] for e in http.get(route + "/versions").json()["items"]] == [2, 1]
        assert run(http)["outputs"]["a"]["value"] == 1.25
        assert http.get("/api/tree").json()["latest"]["out"]["value"] == 1.25
        http.post(route + "/publish", json=dict(version=2)).raise_for_status()
        assert http.post(route + "/runs", json={"version": 1}).status_code == 409
        assert run(http)["outputs"]["a"]["value"] == 0
        http.put("/api/pipelines/other", json=draft(nodes, "other")).raise_for_status()
        assert http.post("/api/pipelines/other/publish", json=dict(version=1)).status_code == 422
    with app(path) as http:
        saved = http.get(route).json()
        assert saved["published_version"] == 2
        assert http.get("/api/tree").json()["latest"]["out"]["value"] == 0
        assert len(http.get("/api/runs").json()["items"]) == 2
        assert http.delete(route + "?version=1").status_code == 409
        http.delete(route + "?version=2").raise_for_status()
        assert http.get(route).status_code == 404
        assert len(http.get("/api/runs").json()["items"]) == 2
        http.post("/api/pipelines/other/publish", json=dict(version=1)).raise_for_status()


@pytest.mark.parametrize("nodes", [
    [],
    [source("a"), source("a")],
    [source("unknown")],
    [source("a"), step("f", "formula", {"x": "a"}, expression="y+3")],
    [source("a"), step("b", "filter", {"x": "b"}, min=0)],
    [source("a"), step("w", "write", {"x": "a"}, node_id="b")],
    [source("out"), step("w", "write", {"x": "out"}, node_id="out")],
    [source("a"), step("cv", "convert", {"x": "a"}, unit="nm")],
    [source("a"), step("tx", "index", {"x": "a"}, indices=[0])],
    [source("a"), step("tx", "stats", {"x": "a"}, method="mean")],
    [source("a"), step("ts", "formula", {"x": "a.no"}, expression="x+2")],
    [source("a"), step("data", "dataset", {"timestamp": "a"}, name="out")],
    [source("a"), step("data", "dataset", {"ok": "a"}, columns=["other"], name="out")],
    [source("a"), step("act", "action", {"p": "a"}, operation="fake", mode="automatic")],
    [source("a"), step("act", "action", {"p": "a", "allow": "a"}, operation="fake")],
])
def test_invalid_draft_is_not_executable(client, nodes):
    initialize(client)
    response = client.post("/api/pipelines/validate", json=draft(nodes))
    assert response.status_code == 422, response.text


def test_cross_pipeline_cycle(client):
    initialize(client, {"a": {"source_id": "pipeline"}, "b": {"source_id": "pipeline"}})
    publish(client, [source("a"), step("write", "write", {"x": "a"}, node_id="b")])
    response = client.post("/api/pipelines/validate", json=draft(
        [source("b"), step("write", "write", {"x": "b"}, node_id="a")], "second"))
    assert response.status_code == 422 and "循环" in response.text


@pytest.mark.parametrize("text", ["1 /", "x as y", "len(x)", "x**100", "x.foo", "x[1]",
                                  "x + 1e500", "min(x)", "sum([x])", "(lambda: x)()", "x or 0"])
def test_expression_subset(text):
    with pytest.raises(ValueError):
        formula(text, {"x"})


def test_algorithm_array_checks_exact_integer_axes_and_size():
    spec = DataSpec(dtype="uint8", shape=(1,))
    value = dict(dtype="uint8", shape=[1], data_b64="AQ==")
    assert from_wire(spec, value) == bytes([1])
    for invalid in (dict(shape=[True]), dict(shape=[1.0]), dict(data_b64="AQIDBA==")):
        with pytest.raises(ValueError):
            from_wire(spec, value | invalid)


def test_comparison_and_units():
    evaluate, dtype = formula("min(a, b) + abs(a) < sqrt(b) * 2", {"a", "b"})
    assert dtype == "bool" and evaluate(dict(a=-2, b=4)) is True
    for source_unit, dest, x, expected in (
        ("mW", "W", 200, 0.2), ("℃", "K", 10, 283.15), ("°F", "℃", 32, 0),
        ("μm", "nm", 0.41, 410), ("ms", "s", 250, .25),
    ):
        a, b = conversion(source_unit, dest)
        assert math.isclose(a * x + b, expected, abs_tol=1e-10)


def test_live_formula_and_readonly_trial(client):
    initialize(client)
    ingest(client, 2, {"a": 25, "b": 2})
    graph = [step("target", "write", {"x": "f"}, node_id="out"),
             step("f", "formula", {"a": "a", "b": "b", "c": "k"}, expression="a/b*c"),
             source("a"), source("b"), step("k", "property", node_id="a", property_id="ratio")]
    preview = client.post("/api/pipelines/preview", json=dict(pipeline=draft(graph))).raise_for_status().json()
    assert preview["outputs"]["f"]["value"] == 10
    assert not client.get("/api/runs").json()["items"]
    assert "out" not in client.get("/api/tree").json()["latest"]
    publish(client, graph)
    assert run(client)["rows"][0][1] == 10
    ingest(client, 3, {"b": 0})
    assert "计算失败" in run(client, status="failed")["error"]
    assert len(client.get("/api/signals/out/history").json()) == 1
