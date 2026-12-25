"""训练快照到推理草稿的往返，拒绝标签和变更后的测点来源。"""

import pytest

from twin_app.domain.feature_reuse import derive
from twin_app.domain.pipeline import Algorithm, Derive
from .helpers import algorithm, app, capture, ingest, initialize, publish, run, session, source, step


def train(http, *, options=None, source_options=None):
    initialize(http, {"a": dict(unit="mW"), "b": {}, "depth": dict(origin="truth")})
    ingest(http, 2, dict(a=1500, b=3, depth=0.9))
    nodes = [
        source("inference", "a", **(source_options or {})),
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


def test_reused_source_uses_the_stricter_validated_age():
    with app(":memory:", infer=lambda *args: None) as http:
        endpoint = train(http, options=dict(max_age_s=6), source_options=dict(max_age_s="5"))
        draft = http.post(endpoint, json=params()).raise_for_status().json()["pipeline"]
        source = next(item for item in draft["nodes"] if item["op"] == "signal")
        assert source["params"]["max_age_s"] == 5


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


@pytest.mark.parametrize("strict", [True, False])
def test_reuse_reports_replaced_ports_and_unconstrained_batches(strict):
    with app(":memory:", infer=lambda *_: None) as http:
        initialize(http)
        session(http)
        capture(http, "both", {"a": 1, "b": 3})
        opts = {"same_capture": True} if strict else {}
        columns = [source(k, capture_kind="fast", **opts) for k in ("a", "b")]
        publish(http, [*columns, step("table", "dataset", {"pd": "a", "scale": "b"}, name="同量纲")])
        job = run(http, mode="history", session_id="session")
        url = f"/api/datasets/{job['dataset_id']}/derive"
        spec = algorithm(inputs={k: {"dtype": "float64"} for k in ("pd", "scale")})
        http.post("/api/algorithms", json=spec).raise_for_status()
        same = dict(model_id="predict", version="1.0")
        normal = http.post(url, json=same).raise_for_status().json()
        assert any("可能跨批" in w for w in normal["warnings"]) is not strict
        swapped = http.post(url, json=dict(same, mapping={"pd": "scale", "scale": "pd"}))
        warnings = swapped.raise_for_status().json()["warnings"]
        assert sum("同名特征" in w for w in warnings) == 2
        assert not any("同名特征" in w for w in normal["warnings"])


def test_legacy_training_archive_without_label_warnings_needs_recheck():
    with app(":memory:", infer=lambda *_: None) as http:
        url = train(http)
        manifest = http.get(url.removesuffix("/derive")).json()["manifest"]
        manifest.pop("warnings")
        model = Algorithm.model_validate(http.get("/api/algorithms").json()["items"][0])
        _, warnings = derive(manifest, model, Derive(**params()), "old")
        assert any("同源标签" in w for w in warnings)
