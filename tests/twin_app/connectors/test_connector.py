"""脚本仅通过 HTTP 接触工作台。测试中的上游和映射均为独立测试数据。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from connectors.kuyuan.collect import Collector
from connectors.kuyuan.import_model import run
from connectors.kuyuan.mapping import Mapping, directory, parser
from twin_app.config import Settings
from twin_app.server import create_app


def options(tmp_path):
    return parser("").parse_args(["--directory", str(tmp_path), "--source", "lab"])


@pytest.mark.parametrize("reserved", ["manual", "pipeline"])
def test_reserved_mapping_source_cannot_create_models(tmp_path, reserved):
    args = options(tmp_path)
    args.source = reserved
    with pytest.raises(ValueError, match=reserved):
        Mapping(args, "f" * 32)
    assert not list(tmp_path.iterdir())


def test_real_directory(client, tmp_path):
    fixture = next((Path(__file__).parents[3] / "docs/integrations").rglob("2026-10-30/twin.json"))
    tree = json.loads(fixture.read_text(encoding="utf8"))["data"]
    rows = directory({"systems": tree["systems"][:1]})
    assert len(rows) == 99
    assert sum(row["kind"] == "signal" for row in rows.values()) == 86
    args = options(tmp_path)
    args.apply, args.rules = True, True
    run(client, SimpleNamespace(get_twin_tree=lambda: tree), args)
    snapshot = client.get("/api/tree").json()
    assert len(snapshot["nodes"]) == sum(r["kind"] in ("signal", "device") for r in directory(tree).values())
    assert len(snapshot["relations"]) == len(snapshot["signals"])
    assert len(snapshot["groups"]) == len(directory(tree)) - len(snapshot["signals"])
    assert len(snapshot["rules"]) == 3
    assert all(snapshot["signals"][r["node_id"]]["source_id"] == "lab"
               for r in snapshot["rules"].values())


def test_import_and_collect(tmp_path):
    args = options(tmp_path)
    args.apply, args.rules, args.refresh = False, True, 0
    signal = dict(signalId="p", valueType="boolean", signal="is_lock")
    device = dict(deviceId="d", signals=[signal], connectionState="running")
    module = dict(moduleId="m", devices=[device])
    tree = dict(systems=[dict(systemId="s", modules=[module])])
    upstream = SimpleNamespace(get_twin_tree=lambda: tree,
        get_signals=lambda ids: [dict(signalId=k, ok=True, value=False) for k in ids])
    app = create_app(Settings(db=str(tmp_path / "workbench.db")))
    with TestClient(app) as http:
        assert run(http, upstream, args)["新增实体"] == 2
        assert not http.get("/api/tree").json()["nodes"]
        args.apply = True
        run(http, upstream, args)
        snapshot = http.get("/api/tree").json()
        mapping = Mapping(args, snapshot["model_id"])
        point = mapping.ids["signal:p"]
        dev = mapping.ids["device:d"]
        rule, = snapshot["rules"]
        assert http.delete("/api/rules/" + rule).is_success
        assert http.patch("/api/nodes/"+dev, json={"name":"本地名称","group_id":None}).is_success
        assert http.post("/api/nodes/"+point+"/property", json={"value":True}).status_code == 409
        assert run(http, upstream, args)["新增实体"] == 0
        assert not http.get("/api/rules").json()
        assert args.upstream not in json.dumps(snapshot)
    with TestClient(app) as http:
        collector = Collector(http, upstream, args)
        assert collector.step()["accepted"] == 1
        module["devices"] = []
        assert run(http, upstream, args)["上游缺失"] == ["device:d","signal:p"]
        collector.step()
        snapshot = http.get("/api/tree").json()
        assert snapshot["connections"][dev]["online"] is False
        assert snapshot["latest"][point]["quality"] == "unavailable"
        assert snapshot["latest"][point]["source_id"] == "lab"
        local = next(n for n in snapshot["nodes"] if n["node_id"] == dev)
        assert local["name"] == "本地名称" and local["group_id"] is None
        module["devices"] = [device]
        assert http.patch("/api/nodes/"+point, json={"source_id":"manual"}).is_success
        assert collector.step()["accepted"] == 0
        assert http.post("/api/nodes/"+point+"/property", json={"value":True}).is_success
        history = http.get("/api/signals/"+point+"/history").json()
        assert [s["source_id"] for s in history] == ["lab", "lab", "manual"]
        revision = http.get("/api/tree").json()["structure_revision"]
        assert http.delete("/api/nodes/"+dev,params={"revision":revision}).is_success
        device["signals"].append(dict(signalId="child"))
        result = run(http, upstream, args)
        assert result["新增实体"] == 0 and result["缺少父项"] == ["signal:child"]
        assert collector.step()["accepted"] == 0
        assert len(http.get("/api/tree").json()["nodes"]) == 1


def test_atomic_batch(client):
    model = client.get("/api/tree").json()
    payload = dict(model_id=model["model_id"], revision=0,
                   entity_types=[dict(type_id="point",name="点")],
                   entries=[dict(node=dict(node_id="p",type_id="point",name="P"),
                                 signal=dict(source_id="lab"))])
    assert client.post("/api/model/batch",json=payload).status_code == 422
    assert not client.get("/api/schema").json()["entity_types"]
    payload["entity_types"][0]["capabilities"] = dict(timeseries_signal="optional")
    assert client.post("/api/model/batch",json=payload).is_success
    assert client.post("/api/model/batch",json=payload).status_code == 409
    sample = dict(value=1, collected_at=2)
    assert client.post("/api/samples/batch",json=dict(source_id="other",samples={"p":sample})).status_code == 409
    assert not client.get("/api/signals/latest").json()


def test_no_collect_without_import(client, tmp_path):
    args = options(tmp_path)
    with pytest.raises(ValueError,match="没有映射"):
        Collector(client, None, args).step()


def test_interrupted_mapping_publication(client, tmp_path, monkeypatch):
    """工作台提交成功、映射发布中断后，重试可恢复映射且不重复创建。"""
    args = options(tmp_path)
    args.apply, args.rules = True, False
    upstream = SimpleNamespace(get_twin_tree=lambda: {"systems":[dict(systemId="s", modules=[])]})
    save = Mapping.save

    def interrupted(self, ids, pending=None):
        if pending is None:
            raise OSError("模拟响应后中断")
        save(self, ids, pending)

    with monkeypatch.context() as patch:
        patch.setattr(Mapping, "save", interrupted)
        with pytest.raises(OSError):
            run(client, upstream, args)
    assert run(client, upstream, args)["新增实体"] == 0
    tree = client.get("/api/tree").json()
    assert Mapping(args, tree["model_id"]).ids == {"system:s": tree["groups"][0]["group_id"]}


def test_independent_sources(client):
    """单个来源的恢复不应解除另一个来源的告警。"""
    for source, error in [("left","断开"),("right","断开"),("left",None)]:
        assert client.put(f"/api/sources/{source}/status", json={"error": error}).is_success
    active = [a["topic"] for a in client.get("/api/alerts").json() if a["active"]]
    assert active == ["source/right"]


def test_dissolved_device_folder_and_removed_edge(client, tmp_path):
    args = options(tmp_path)
    args.apply, args.rules = True, False
    device = dict(deviceId="d", signals=[dict(signalId="x")], connectionState="running")
    tree = dict(systems=[dict(systemId="s", modules=[dict(moduleId="m", devices=[device])])])
    upstream = SimpleNamespace(get_twin_tree=lambda: tree)
    run(client, upstream, args)
    snap = client.get("/api/tree").json()
    ids = Mapping(args, snap["model_id"]).ids
    assert client.post("/api/groups", json=dict(action="dissolve", group_id=ids["group:device:d"],
                                                revision=snap["structure_revision"])).is_success
    assert client.delete("/api/relations/" + ids["edge:signal:x"]).is_success
    device["signals"].append(dict(signalId="y"))
    result = run(client, upstream, args)
    assert result["新增组合"] == 0 and result["新增监测关系"] == 1
    snap = client.get("/api/tree").json()
    assert {n["group_id"] for n in snap["nodes"]} == {ids["module:m"]}
    assert ids["edge:signal:x"] not in snap["relations"]
    assert len(snap["nodes"]) == 3 and len(snap["groups"]) == 2
