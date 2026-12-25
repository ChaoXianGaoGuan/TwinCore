"""真实训练包交接。只使用临时目录和本次启动的回环 HTTP 服务。"""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
from threading import Thread
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from connectors.algorithms.client import infer
from connectors.optical_tweezers.worker import MissingSDK, sdk_interpreters
from examples.optical_training import FEATURES, OUTPUT, predict
from examples.optical_training.__main__ import make_server
from examples.optical_training.training import LABEL, read_dataset
from scripts.optical_demo import demo_app


def _cli(*args):
    for interpreter in sdk_interpreters():
        run = subprocess.run([interpreter, "-X", "utf8", "-B", "-m", "examples.optical_training", *args],
                             cwd=Path(__file__).resolve().parents[3], capture_output=True, timeout=25, encoding="utf-8")
        if "No module named 'numpy'" in run.stderr:
            continue
        assert run.returncode == 0, run.stderr
        return json.loads(run.stdout)
    pytest.fail("仿真 SDK 可用，但训练环境中未找到 NumPy")


def _check_split(bundle, output, port, model):
    # 只改变留出行的标签。归一化统计量和网络参数都不应因此发生变化。
    with ZipFile(bundle) as source:
        manifest = json.loads(source.read("manifest.json"))
        table = source.read("data.csv").rsplit(b",", 1)[0] + b",2.5\r\n"
        lineage = source.read("lineage.jsonl")
    altered = bundle.with_name("heldout.zip")

    def repack(lines=lineage):
        with ZipFile(altered, "w") as archive:
            for name, content in (("data.csv", table), ("lineage.jsonl", lines)):
                archive.writestr(name, content)
                manifest["files"][name] = sha256(content).hexdigest()
            archive.writestr("manifest.json", json.dumps(manifest))

    repack()
    result = _cli("train", altered, "--out", output, "--port", str(port))
    assert result["held_out_label"] == 2.5
    assert json.loads((output / "model.json").read_text("utf-8")) == model
    columns = next(n["inputs"] for n in manifest["pipeline"]["nodes"] if n["op"] == "dataset")
    columns["power_pd"], columns["power_scale"] = columns["power_scale"], columns["power_pd"]
    repack()
    with pytest.raises(ValueError, match="power_pd"):
        read_dataset(altered)
    columns["power_pd"], columns["power_scale"] = columns["power_scale"], columns["power_pd"]
    sources = [n["params"] for n in manifest["pipeline"]["nodes"] if n["op"] == "signal"]
    sources[0].pop("same_capture")
    repack()
    with pytest.raises(ValueError, match="同批"):
        read_dataset(altered)
    for source in sources:
        source.pop("same_capture", None)
    repack()
    assert len(read_dataset(altered)[1]) == 5
    records = list(map(json.loads, lineage.splitlines()))
    records[-1]["inputs"]["power_pd"]["capture_id"] = "different"
    repack(b"\n".join(json.dumps(record).encode() for record in records))
    with pytest.raises(ValueError, match="同批"):
        read_dataset(altered)
    manifest["features"].append(LABEL)
    repack()
    with pytest.raises(ValueError, match="特征"):
        read_dataset(altered)


def _exchange(server, client, tmp_path):
    dataset = client.get("/api/datasets").json()["items"][0]
    bundle, output = tmp_path / "dataset.zip", tmp_path / "model"
    url = "/api/datasets/" + dataset["id"] + "/download?format=zip"
    bundle.write_bytes(client.get(url).raise_for_status().content)
    with ZipFile(bundle) as payload:
        frames = {row["capture_id"]: row for row in map(json.loads, payload.read("captures.jsonl").splitlines())}
        lineage = list(map(json.loads, payload.read("lineage.jsonl").splitlines()))
        timing = [frames[item["inputs"]["power_pd"]["capture_id"]]["timing"] for item in lineage]
        assert [row["end_s"] for row in timing] == pytest.approx([16, 32, 48, 64, 80])
        assert all(row["settled_s"] <= row["exposure_start_s"] < row["exposure_end_s"] for row in timing)
        assert all(len({ref["capture_id"] for ref in item["inputs"].values()}) == 1 for item in lineage)
    check = _cli("train", bundle, "--out", output, "--port", str(server.server_port))

    def artifact(name):
        return json.loads((output / f"{name}.json").read_text("utf-8"))

    model, request, response = artifact("model"), artifact("request"), artifact("response")
    assert check["train_rows"] == 4 and check["dataset_id"] == dataset["id"]
    assert set(request["inputs"]) == set(FEATURES) and set(response["outputs"]) == {OUTPUT}
    assert model["parameters"]["weights"][2] == [0, 0, 0, 0]
    assert _cli("predict", output) == response == predict(model, request)
    with pytest.raises(ValueError, match="版本"):
        predict(dict(model, parameters=dict(model["parameters"], offset=5)), request)
    _check_split(bundle, tmp_path / "altered", server.server_port, model)

    server.model = model
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        registration = artifact("registration")
        client.post("/api/algorithms", json=registration).raise_for_status()
        test = f"/api/algorithms/{model['model_id']}/{model['version']}/test"
        assert client.post(test, json={"inputs": request["inputs"]}).raise_for_status().json() == response
        status = client.get("/api/optical-demo/status").json()
        preview = artifact("preview")
        preview["options"].update(session_id=status["session_id"], capture_id=status["latest_fast_id"])
        run = client.post("/api/pipelines/preview", json=preview).raise_for_status().json()
        assert run["outputs"]["estimate"] == response["outputs"] and not run["actions"]
        assert client.get("/api/optical-demo/status").json()["action_count"] == 0
        with pytest.raises(ValueError, match="HTTP 422"):
            infer(registration["endpoint"], dict(request, inputs=request["inputs"] | {LABEL: 1}), 2)
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_external_training_registration_prediction_and_read_only_preview(tmp_path):
    try:
        with make_server(0) as server, demo_app(algorithm_port=server.server_port) as app:
            with TestClient(app) as client:
                _exchange(server, client, tmp_path)
    except MissingSDK as exc:
        pytest.skip(str(exc))


def test_isolated_training_example_uses_the_real_bundle_and_the_held_out_capture():
    try:
        with demo_app(with_training_example=True) as app, TestClient(app) as client:
            status = client.get("/api/optical-demo/status").raise_for_status().json()
            example = status["training_example"]
            assert status["action_count"] == 0 and example["train_rows"] == 4
            path = f"/api/datasets/{example['dataset_id']}/download?format=csv"
            table = client.get(path).raise_for_status().content
            assert sha256(table).hexdigest() == example["csv_sha256"]
            frame = client.get("/api/captures/" + example["capture_id"]).raise_for_status().json()
            assert frame["ended_at"] == example["held_out_timestamp"]
            assert frame["samples"]["ot_ccd"]["value"] == example["image"]
            assert frame["samples"]["ot_mean_depth"]["value"] == example["held_out_label"]
            assert example["estimated"] == example["online_estimate"]
            flow = next(p for p in client.get("/api/pipelines").json()["items"] if p["id"] == example["pipeline_id"])
            assert not flow["enabled"] and flow["trigger"]["kind"] == "manual"
            assert {step["op"] for step in flow["nodes"]} == {"signal", "convert", "model"}
            assert {step["params"]["node_id"] for step in flow["nodes"] if step["op"] == "signal"} == {
                "ot_power_pd", "ot_power_scale", "ot_main_temp"
            }
            run = client.get("/api/runs/" + example["run_id"]).raise_for_status().json()
            assert run["rows"] == [[frame["ended_at"], example["online_estimate"]]]
            assert not run["actions"]
            # 后续采集不改写启动时的独立核对记录。
            client.post("/api/optical-demo/capture", json={"kind": "fast_loop"}).raise_for_status()
            assert client.get("/api/optical-demo/status").json()["training_example"] == example
    except MissingSDK as exc:
        pytest.skip(str(exc))
