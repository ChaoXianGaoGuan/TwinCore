"""训练快照到推理草稿的往返，拒绝标签和变更后的测点来源。"""

import pytest

from .helpers import algorithm, app, ingest, initialize, publish, run, source, step


def train(http, *, options=None):
    initialize(http, {"a": dict(unit="mW"), "b": {}, "depth": dict(origin="truth")})
    ingest(http, 2, dict(a=1500, b=3, depth=0.9))
    nodes = [
        source("inference", "a"),
        step("watts", "convert", dict(x="inference"), unit="W"),
        source("b"), source("truth", "depth", role="label"),
        step("factor", "property", node_id="b", property_id="ratio"),
        step("table", "dataset", dict(power="watts", offset="b", ratio="factor", y="truth"),
             name="带标签的历史数据"),
    ]
    publish(http, nodes)
    spec = algorithm(inputs=dict(x=dict(dtype="float64", unit="W"), factor=dict(dtype="float64"),
                                 target=dict(dtype="float64")))
    http.post("/api/algorithms", json=spec).raise_for_status()
    result = run(http, mode="history", start=1, end=3, **(options or {}))
    return "/api/datasets/" + result["dataset_id"] + "/derive"


def params():
    return dict(model_id="predict", version="1.0", mapping=dict(x="power", factor="ratio"),
                constants=dict(target=1))


def test_use_frozen_features_after_input_graph_archived(tmp_path):
    calls = []

    def predict(url, body, timeout):
        calls.append(body["inputs"])
        return dict(outputs=dict(y=body["inputs"]["x"] * body["inputs"]["factor"]))

    with app(tmp_path / "t.db", infer=predict) as http:
        endpoint = train(http, options=dict(step_s=1, missing="drop"))
        http.delete("/api/pipelines/example?version=1").raise_for_status()
        http.patch("/api/nodes/b", json={"properties": {"ratio": 2}}).raise_for_status()
        derived = http.post(endpoint, json=params()).raise_for_status().json()
        assert len(derived["warnings"]) >= 2
        graph = derived["pipeline"]
        assert graph["version"] == 0 and graph["trigger"]["kind"] == "manual"
        assert [n["op"] for n in graph["nodes"]].count("constant") == 2
        assert {n["op"] for n in graph["nodes"]} == {"signal", "convert", "model", "constant"}
        assert [n["params"]["node_id"] for n in graph["nodes"] if n["op"] == "signal"] == ["a"]
        positions = {n["id"]: n for n in graph["nodes"]}
        assert positions["watts"]["x"] == positions["factor"]["x"]
        assert positions["watts"]["y"] == positions["inference"]["y"]
        assert not calls and not http.get("/api/pipelines").json()["items"]
        url = "/api/pipelines/" + graph["id"]
        http.put(url, json=graph).raise_for_status()
        http.post(url + "/publish", json=dict(version=1)).raise_for_status()
        result = run(http, key=graph["id"])
        assert result["rows"][0][1] == pytest.approx(1.2)
        assert calls == [dict(x=1.5, factor=0.8, target=1)]


def test_training_columns_are_not_arbitrary_bindings(tmp_path):
    with app(tmp_path / "t.db", infer=lambda *_: None) as http:
        endpoint = train(http)
        for wrong in (
            dict(mapping=dict(x="y", factor="ratio")),
            dict(mapping=dict(x="not_found", factor="ratio")),
            dict(mapping=dict(x="offset", factor="ratio")),
            dict(constants=dict(target=1, x=2)),
            dict(constants=dict(target=True)), dict(constants=dict(target=1, y=3)),
            dict(mapping={}, constants=dict(x=0, factor=2, target=1)),
        ):
            assert http.post(endpoint, json=params() | wrong).status_code == 422
        assert http.post(endpoint, json=params() | dict(version="missing")).status_code == 404
        http.patch("/api/nodes/a", json=dict(source_id="laboratory")).raise_for_status()
        assert http.post(endpoint, json=params()).status_code == 409
        assert len(http.get("/api/pipelines").json()["items"]) == 1
