"""光镊演示验收。所有请求均发往本次测试持有的 ASGI 应用或独立算法进程。"""

import csv
import io
import json
import time
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from connectors.optical_tweezers.worker import MissingSDK
from scripts.optical_demo import demo_app


def _check_initial_archive(client):
    tree = client.get("/api/tree").json()
    assert tree["template"]["name"] == "光镊阵列 · 仿真"
    assert len(tree["nodes"]) == 32
    status = client.get("/api/optical-demo/status").json()
    assert status["training_example"] is None
    assert status["preset"] == "thermal_slow_drift" and status["t_s"] == pytest.approx(80)
    assert status["active"] and status["action_count"] == 0
    sessions = client.get("/api/sessions").json()["items"]
    assert len(sessions) == 4
    assert {s["session_id"] for s in sessions if s["status"] == "active"} == {status["session_id"]}
    scenes = {s["session_id"]: s["context"]["preset"] for s in sessions}
    packets = client.get("/api/captures").json()
    assert packets["total"] == 15
    fast = {}
    for capture in packets["items"]:
        if capture["kind"] == "fast_loop" and capture["context"]["virtual_end_s"] == pytest.approx(80):
            key = capture["capture_id"]
            fast[scenes[capture["session_id"]]] = client.get("/api/captures/" + key).json()["samples"]
    # 假漂与彗差抵消构成两个反例，单一后置 CCD 无法识别原子平面的真实阱深。
    ideal = fast["ideal_clean"]
    rear = fast["rear_lens_false_fault"]
    coma = fast["coma_4f_cancel_trap"]
    assert ideal["ot_ccd"]["value"] == coma["ot_ccd"]["value"] != rear["ot_ccd"]["value"]
    depth = ideal["ot_mean_depth"]["value"]
    assert depth == pytest.approx(rear["ot_mean_depth"]["value"])
    assert depth - coma["ot_mean_depth"]["value"] > 0.15
    return fast["thermal_slow_drift"]


def _check_bundle(client, latest):
    [dataset] = client.get("/api/datasets").json()["items"]
    assert dataset["row_count"] == 5 and dataset["has_arrays"]
    url = "/api/datasets/" + dataset["id"] + "/download?format="
    with ZipFile(io.BytesIO(client.get(url + "zip").content)) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["field_specs"]["temperature_K"]["unit"] == "K"
        assert manifest["field_specs"]["ccd"]["shape"] == [512, 512]
        assert len(bundle.read("lineage.jsonl").splitlines()) == 5
        table = bundle.read("data.csv")
        assert table == client.get(url + "csv").content
        rows = list(csv.DictReader(io.StringIO(table.decode("utf-8-sig"))))
        assert len(rows) == 5
        assert float(rows[-1]["temperature_K"]) == pytest.approx(latest["ot_main_temp"]["value"] + 273.15)
        assert float(rows[-1]["mean_depth_label"]) == pytest.approx(latest["ot_mean_depth"]["value"])
        for row in rows:
            data = bundle.read(row["ccd"])
            assert data.startswith(b"\x93NUMPY\x01\x00")
            assert len(data) == 10 + int.from_bytes(data[8:10], "little") + 512 * 512 * 2


def _await_action(client, capture_id, *, automatic=False):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        runs = client.get("/api/runs", params={"pipeline_id": "optical_control"}).json()["items"]
        for run in runs:
            detail = client.get("/api/runs/" + run["id"]).json()
            if detail["options"].get("capture_id") == capture_id and detail["status"] == "succeeded":
                [action] = detail["actions"]
                if automatic:
                    if action["status"] in ("pending", "executing"):
                        continue
                    assert action["mode"] == "automatic" and action["status"] == "applied"
                    return action
                assert action["status"] == "pending"
                return action
        time.sleep(0.05)
    pytest.fail("快环触发后未出现预期操作")


def _pending(client, capture_id):
    return "/api/actions/" + _await_action(client, capture_id)["id"] + "/confirm"


def _check_control(client):
    runs = client.get("/api/runs").json()["items"]
    assert len(runs) == 3 and all(run["status"] == "succeeded" for run in runs)
    analysis = next(run for run in runs if run["pipeline_id"] == "optical_analysis")
    features = client.get("/api/runs/" + analysis["id"]).json()["outputs"]["extract"]
    assert features["brightness"]["shape"] == [64] and features["centers"]["shape"] == [64, 2]
    status = client.get("/api/optical-demo/status").json()
    route = _pending(client, status["latest_capture_id"])
    receipt = client.post(route, json={}).json()
    assert receipt["status"] == "applied" and receipt["mode"] == "review"
    assert receipt["context"]["parameter_specs"]["power_scale"]["unit"] == "1"
    assert receipt["parameters"] == receipt["result"]["readback"]
    check = receipt["result"]["verification"]
    assert abs(check["pd_after"] - 1) < abs(check["pd_before"] - 1)
    verification = client.get("/api/captures/" + check["capture_id"]).json()
    assert verification["kind"] == "verification"
    assert verification["context"]["verification_of"] == receipt["id"]
    assert client.post(route, json={}).status_code == 409
    assert client.get("/api/optical-demo/status").json()["action_count"] == 1
    assert client.get("/api/captures").json()["total"] == 16
    assert len(client.get("/api/runs").json()["items"]) == 3

    endpoint = "/api/optical-demo/capture"
    assert client.post(endpoint, json={"kind": "verification"}).status_code == 422
    assert client.post(endpoint, json={"advance_s": 99}).status_code == 422
    latest = client.post(endpoint, json={}).json()
    stale = _pending(client, latest["capture_id"])
    slow = client.post(endpoint, json={"kind": "fluorescence", "advance_s": 0}).json()
    assert slow["samples"]["ot_patches"]["value"]["shape"] == [16, 64, 16, 16]
    response = client.post(stale, json={})
    assert response.status_code == 409 or response.json()["result"]["applied"] is False
    assert client.get("/api/optical-demo/status").json()["action_count"] == 1

    session = "/api/optical-demo/session"
    assert client.post(session, json={"preset": "invalid"}).status_code == 409
    new = client.post(session, json={"preset": "ideal_clean"}).json()
    assert new["kind"] == "fast_loop" and new["session_id"] != latest["session_id"]
    assert client.get("/api/sessions/" + latest["session_id"]).json()["status"] == "completed"
    _pending(client, new["capture_id"])


def _check_automatic(client):
    url = "/api/pipelines/optical_control"
    draft = client.get(url).json()
    action = next(node for node in draft["nodes"] if node["op"] == "action")
    action["params"]["mode"] = "automatic"
    version = dict(version=client.put(url, json=draft).raise_for_status().json()["version"])
    client.post(url + "/publish", json=version).raise_for_status()
    client.post(url + "/enabled", json=dict(version, enabled=True)).raise_for_status()
    latest = client.post("/api/optical-demo/capture", json={}).json()
    receipt = _await_action(client, latest["capture_id"], automatic=True)
    assert receipt["result"]["verification"]["readback_matches"] is True
    assert client.get("/api/optical-demo/status").json()["action_count"] == 1
    captures = client.get("/api/captures", params={"session_id": latest["session_id"]}).json()["items"]
    assert sorted(c["kind"] for c in captures) == ["fast_loop", "fast_loop", "verification"]


def test_isolated_workbench_from_acquisition_to_review_and_verification():
    try:
        with demo_app() as app, TestClient(app) as client:
            algorithms = client.get("/api/algorithms").json()
            assert algorithms["simulation"] and len(algorithms["items"]) == 2
            assert len(algorithms["allowed_ports"]) == 1
            _check_bundle(client, _check_initial_archive(client))
            _check_control(client)
            _check_automatic(client)
    except MissingSDK as exc:
        pytest.skip(str(exc))
