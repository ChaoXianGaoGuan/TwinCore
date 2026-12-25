"""旧酷原标量接入到训练 CSV。两个 ASGI 应用、数据目录和映射均为本次测试独占。"""

import csv
import io
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from connectors.kuyuan.client import KuyuanClient
from connectors.kuyuan.collect import Collector
from connectors.kuyuan.import_model import run as import_model
from connectors.kuyuan.mapping import Mapping, parser
from scripts.check_archive import inspect_archive
from tools.kuyuan_simulator.app import create_app as simulator
from tools.kuyuan_simulator.config import SimulatorSettings
from .helpers import app, publish, run, source, step


def test_kuyuan_standalone_training_export(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("ku")
    db = root / "t.db"
    upstream = simulator(SimulatorSettings(data_dir=root / "sim"))
    upstream.state.simulator.start_all()
    options = parser("").parse_args(["--directory", str(root)])
    options.apply, options.rules, options.refresh = True, True, 0
    start = 1_700_000_000
    with app(db) as twin, TestClient(upstream) as mock:
        # 保留真实客户端和上游协议解析。只替换本模块的传输，杜绝连接现有设备。
        monkeypatch.setattr("connectors.kuyuan.client.httpx", SimpleNamespace(Client=lambda **_: mock))
        api = KuyuanClient()
        import_model(twin, api, options)
        before = twin.get("/api/tree").json()
        mapping = Mapping(options, before["model_id"])
        points = before["signals"]

        def numeric(unit):
            return next(k for k, v in points.items() if v["value_type"] == "number" and v["unit"] == unit)

        current, voltage, power = numeric("mA"), numeric("V"), numeric("W")
        current_external = next(k.split(":", 1)[1] for k, v in mapping.ids.items() if v == current)
        assert before["rules"] and points[current]["data_spec"]["dtype"] == "float64"

        # 不等待真实秒数。保留模拟器生成的原始标量，给四轮观测分配可复现的上游时钟。
        read = api.get_signals

        def frames(ids):
            samples = read(ids)
            for item in samples:
                item["at"] = (stamp * 1000 if stamp % 2 else datetime.fromtimestamp(stamp, timezone.utc).isoformat())
                if item["signalId"] == current_external and stamp == start + 2:
                    item["stale"] = True
            return samples

        monkeypatch.setattr(api, "get_signals", frames)
        clock = SimpleNamespace(time=lambda: stamp + .25, monotonic=time.monotonic)
        monkeypatch.setattr("connectors.kuyuan.collect.time", clock)
        collector = Collector(twin, api, options)
        expected = []
        for stamp in range(start, start + 4):
            assert collector.poll()["accepted"] > 0
            latest = twin.get("/api/signals/latest").json()
            assert latest[current]["source_at"] == stamp
            assert all(v["capture_id"] is None and v["source_id"] == "kuyuan" for v in latest.values())
            if stamp != start + 2:
                expected.append([stamp, latest[current]["value"] / 1000, latest[voltage]["value"], latest[power]["value"]])
        history = twin.get(f"/api/signals/{current}/history").json()
        assert [s["quality"] for s in history] == ["good", "good", "stale", "good"]
        alarm = next(a for a in twin.get("/api/alerts").json() if a["topic"] == "value/" + current)
        assert not alarm["active"] and alarm["sample"]["quality"] == "stale"

        # 三个测点仅展示平台转换与取数能力，不假定属于同一物理电路。
        graph = [
            source("current", current), source("voltage", voltage), source("power", power),
            step("amperes", "convert", {"x": "current"}, unit="A"),
            step("table", "dataset", dict(current_A="amperes", voltage_V="voltage", power_W="power"),
                 name="酷原独立采样"),
        ]
        publish(twin, graph)
        result = run(twin, mode="history", start=start, end=start + 4, step_s=1, missing="drop")
        assert result["quality"]["current"]["invalid"] == 1
        assert result["row_count"] == 3
        url = "/api/datasets/" + result["dataset_id"] + "/download"
        data = twin.get(url).raise_for_status().content
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        assert rows[0] == ["timestamp", "current_A", "voltage_V", "power_W"]
        for row, values in zip(rows[1:], expected, strict=True):
            assert [float(x) for x in row] == pytest.approx(values, rel=1e-12)
        with ZipFile(io.BytesIO(twin.get(url + "?format=zip").raise_for_status().content)) as bundle:
            assert bundle.read("data.csv") == data
            lineage = [json.loads(line) for line in bundle.read("lineage.jsonl").splitlines()]
            assert len(lineage) == 3
            for entry in lineage:
                ref = entry["inputs"]["current"]
                assert ref["sample_seq"] and ref["source_id"] == "kuyuan"
                assert ref["archive_seq"] is None and ref["capture_id"] is None
        assert twin.get("/api/sessions").json()["total"] == twin.get("/api/captures").json()["total"] == 0
        assert twin.get(f"/api/signals/{current}/history").json() == history
        assert twin.get("/api/tree").json()["rules"] == before["rules"]
    assert inspect_archive(db) == (0, 1, [])
    with app(db) as twin:
        assert twin.get(url).content == data
        assert twin.get(f"/api/signals/{current}/history").json() == history
        assert not next(a for a in twin.get("/api/alerts").json() if a["topic"] == "value/" + current)["active"]
