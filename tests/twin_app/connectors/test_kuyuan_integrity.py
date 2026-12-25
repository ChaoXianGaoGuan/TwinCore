"""用临时映射和工作台验证目录、整批读数及跨进程重试边界。"""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from connectors.kuyuan import import_model
from connectors.kuyuan.client import KuyuanClient
from connectors.kuyuan.collect import Collector
from connectors.kuyuan.mapping import Mapping, directory, parser
from connectors.kuyuan.protocol import IncompleteResponse, SignalMismatch
from twin_app.config import Settings
from twin_app.server import create_app


@pytest.fixture
def source(tmp_path):
    args = parser("").parse_args(["--directory", str(tmp_path), "--source", "lab"])
    args.apply, args.rules, args.refresh = True, False, 0
    signal = dict(signalId="d:p", dataType="scalar", valueType="number", unit="A")
    device = dict(deviceId="d", connectionState="running", signals=[signal])
    module = dict(moduleId="m", deviceCount=1, signalCount=1, devices=[device])
    system = dict(systemId="s", modules=[module])
    items = [dict(**signal, ok=True, value=20)]
    return SimpleNamespace(args=args, signal=signal, device=device, module=module, system=system,
                           get_twin_tree=lambda: dict(systems=[system]), items=items,
                           get_signals=lambda ids: items)


def imported(client, source):
    import_model.run(client, source, source.args)
    return Mapping(source.args, client.get("/api/tree").json()["model_id"])


@pytest.fixture
def cached_source(source):
    source.args.refresh = 60
    source.get_twin_tree = Mock(side_effect=lambda: deepcopy(dict(systems=[source.system])))
    source.get_signals = lambda ids: [item for item in source.items if item["signalId"] in ids]
    return source


@pytest.mark.parametrize("broken", [False, True])
def test_reimport_refreshes_directory_before_collecting_new_devices(client, cached_source, broken):
    source = cached_source
    imported(client, source)
    collector = Collector(client, source, source.args)
    assert collector.poll()["accepted"] == 1
    signal = dict(source.signal, signalId="e:q")
    source.module["devices"].append(dict(deviceId="e", connectionState="running", signals=[signal]))
    source.module.update(deviceCount=2, signalCount=2)
    source.items.append(dict(**signal, ok=True, value=17))
    ids = imported(client, source).ids
    point, device = ids["signal:e:q"], ids["device:e"]
    source.get_twin_tree.reset_mock()
    if broken:
        source.module.update(deviceCount=1)
        before = client.get("/api/tree").json()
        assert collector.poll() is None
        after = client.get("/api/tree").json()
        assert "响应不完整" in after["source_errors"]["lab"]
        assert before["connections"] == after["connections"] and before["latest"] == after["latest"]
        source.module.update(deviceCount=2)
    assert collector.poll()["accepted"] == 2
    tree = client.get("/api/tree").json()
    assert tree["source_errors"]["lab"] is None and tree["connections"][device]["online"] is True
    assert tree["latest"][point]["value"] == 17
    assert [s["quality"] for s in client.get(f"/api/signals/{point}/history").json()] == ["good"]
    assert all(a["topic"] == "source/lab" for a in client.get("/api/alerts").json())
    assert collector.poll()["accepted"] == 2
    assert source.get_twin_tree.call_count == 1 + int(broken)


def test_switching_models_invalidates_directory_even_with_identical_keys(client, cached_source):
    source = cached_source
    source.device["connectionState"] = "disconnected"
    imported(client, source)
    collector = Collector(client, source, source.args)
    assert collector.poll()["accepted"] == 1
    with TestClient(create_app(Settings(db=":memory:"))) as other:
        source.device["connectionState"] = "running"
        device = imported(other, source).ids["device:d"]
        collector.http = other
        assert collector.poll()["accepted"] == 1
        assert other.get("/api/tree").json()["connections"][device]["online"] is True
        assert other.get("/api/alerts").json() == []


@pytest.mark.parametrize("change", [dict(unit="mA"), dict(unit=""), dict(valueType="boolean"),
                                    dict(dataType="waveform"), dict(dataType="waveform", valueType="waveform")])
def test_catalog_and_readings_checked_against_same_binding(client, source, change):
    point = imported(client, source).ids["signal:d:p"]
    client.put("/api/rules/high", json=dict(rule_id="high", name="高电流", node_id=point,
                                             operator="gt", threshold=30)).raise_for_status()
    collector = Collector(client, source, source.args)
    assert collector.poll()["accepted"] == 1
    before = client.get("/api/tree").json()
    original = source.signal.copy()
    source.signal.update(change)
    source.items[0].update(change, value=20000)
    for apply in (False, True):
        source.args.apply = apply
        with pytest.raises(SignalMismatch, match="d:p"):
            import_model.run(client, source, source.args)
    # 先让目录和读数一起变，再只让读数与目录冲突。两种情况下均不能产生高电流告警。
    for _ in range(2):
        assert collector.poll() is None
        snapshot = client.get("/api/tree").json()
        assert "单位或类型" in snapshot["source_errors"]["lab"]
        assert snapshot["signals"] == before["signals"] and snapshot["latest"] == before["latest"]
        assert [a["topic"] for a in client.get("/api/alerts").json() if a["active"]] == ["source/lab"]
        assert len(client.get(f"/api/signals/{point}/history").json()) == 1
        source.signal.update(original)
    # 旧设备可省略读数元数据，不能把 0 当作缺失。
    source.items[:] = [dict(signalId="d:p", ok=True, value=0)]
    assert collector.poll()["accepted"] == 1
    recovered = client.get("/api/tree").json()
    assert recovered["latest"][point]["value"] == 0 and recovered["source_errors"]["lab"] is None


def test_waveform_discovery_is_checked_without_polling_it(client, source):
    source.signal.pop("valueType")
    source.signal["dataType"] = "waveform"
    point = imported(client, source).ids["signal:d:p"]
    targets = client.get("/api/sources/lab/targets").json()
    assert targets["signals"] == [] and "specifications" not in targets
    source.get_signals = lambda ids: pytest.fail("不请求波形预览")
    collector = Collector(client, source, source.args)
    assert collector.poll()["accepted"] == 0
    source.signal["dataType"] = "scalar"
    assert collector.poll() is None
    assert point not in client.get("/api/tree").json()["latest"]


def test_switched_source_does_not_block_new_points_or_accept_external_values(client, source):
    point = imported(client, source).ids["signal:d:p"]
    client.patch(f"/api/nodes/{point}", json={"source_id": "manual"}).raise_for_status()
    client.post(f"/api/nodes/{point}/property", json={"value": 12}).raise_for_status()
    source.signal.update(unit="mA")
    source.device["signals"].append(dict(signalId="d:q", valueType="boolean"))
    source.module.update(signalCount=2)
    mapping = imported(client, source)
    source.items[:] = [dict(signalId="d:q", ok=True, value=False)]
    assert Collector(client, source, source.args).poll()["accepted"] == 1
    snapshot = client.get("/api/tree").json()
    assert snapshot["signals"][point]["unit"] == "A" and snapshot["latest"][point]["value"] == 12
    assert snapshot["latest"][mapping.ids["signal:d:q"]]["value"] is False


@pytest.mark.parametrize("declarations", [
    dict(deviceCount=1, signalCount=1), dict(endpointCount=1), dict(connection=dict(total=1)),
    dict(endpointCount=1, connection=dict(total=1)),
])
def test_broken_catalog_does_not_report_disappearance(client, source, declarations):
    source.module.pop("deviceCount")
    source.module.pop("signalCount")
    source.module.update(declarations)
    mapping = imported(client, source)
    collector = Collector(client, source, source.args)
    assert collector.poll()["accepted"] == 1
    before = client.get("/api/tree").json()
    source.module["devices"] = []
    with pytest.raises(IncompleteResponse):
        import_model.run(client, source, source.args)
    assert collector.poll() is None
    snapshot = client.get("/api/tree").json()
    assert "响应不完整" in snapshot["source_errors"]["lab"]
    assert snapshot["connections"] == before["connections"] and snapshot["latest"] == before["latest"]
    assert [a["topic"] for a in client.get("/api/alerts").json()] == ["source/lab"]
    source.module.update(deviceCount=0, signalCount=0, endpointCount=0, physicalDeviceCount=0,
                         connection=dict(total=0, connected=0, state="disconnected"))
    assert collector.poll()["accepted"] == 1
    snapshot = client.get("/api/tree").json()
    assert snapshot["source_errors"]["lab"] is None
    assert snapshot["connections"][mapping.ids["device:d"]]["online"] is False
    assert snapshot["latest"][mapping.ids["signal:d:p"]]["quality"] == "unavailable"
    assert snapshot["nodes"] == before["nodes"]


def test_malformed_connection_state_does_not_create_offline_alarm(client, source):
    mapping = imported(client, source)
    collector = Collector(client, source, source.args)
    assert collector.poll()["accepted"] == 1
    before = client.get("/api/tree").json()
    source.device["connectionState"] = "running "
    assert collector.poll() is None
    snapshot = client.get("/api/tree").json()
    assert "响应不完整" in snapshot["source_errors"]["lab"]
    assert snapshot["connections"] == before["connections"] and snapshot["latest"] == before["latest"]
    assert [a["topic"] for a in client.get("/api/alerts").json()] == ["source/lab"]
    source.device["connectionState"] = "error"
    assert collector.poll()["accepted"] == 1
    snapshot = client.get("/api/tree").json()
    assert snapshot["source_errors"]["lab"] is None
    assert snapshot["connections"][mapping.ids["device:d"]]["online"] is False


def test_system_summary_deduplicates_shared_assets_across_modules(source):
    source.device.update(assetId="shared")
    second = dict(deviceId="d2", assetId="shared", connectionState="disconnected", signals=[])
    source.system["modules"].append(dict(moduleId="m2", devices=[second]))
    source.system.update(endpointCount=2, physicalDeviceCount=1,
                         connection=dict(total=2, connected=1, state="partial"))
    assert "device:d2" in directory(source.get_twin_tree())
    source.system.update(physicalDeviceCount=2)
    with pytest.raises(IncompleteResponse, match="physicalDeviceCount"):
        directory(source.get_twin_tree())


@pytest.mark.parametrize("level,field,value", [
    ("system", "moduleCount", 0), ("system", "deviceCount", 0), ("module", "signalCount", True),
    ("device", "signalCount", 2), ("device", "signals", {}), ("system", "modules", None),
    ("device", "connectionState", None), ("device", "connectionState", "unknown"),
    ("module", "connection", None), ("system", "endpointCount", 2),
])
def test_invalid_counts_and_lists_are_rejected(source, level, field, value):
    getattr(source, level)[field] = value
    with pytest.raises(IncompleteResponse, match=field):
        directory(source.get_twin_tree())


@pytest.mark.parametrize("field,value", [("total", True), ("connected", 0), ("state", "partial")])
def test_connection_summary_must_describe_current_devices(source, field, value):
    source.system["connection"] = {field: value}
    with pytest.raises(IncompleteResponse, match=field):
        directory(source.get_twin_tree())


def test_missing_readings_and_explicit_item_error_have_distinct_effects(client, source):
    mapping = imported(client, source)
    collector = Collector(client, source, source.args)
    assert collector.poll()["accepted"] == 1
    before = client.get("/api/tree").json()
    source.device["connectionState"] = "disconnected"
    item, = source.items
    for broken in ([], [item, item], [dict(item, signalId="unknown")], [dict(item, ok=1)],
                   [dict(signalId="d:p")], [dict(signalId="d:p", ok=True)], [dict(item, stale="false")]):
        source.items[:] = broken
        assert collector.poll() is None
        snapshot = client.get("/api/tree").json()
        assert snapshot["connections"] == before["connections"] and snapshot["latest"] == before["latest"]
        assert "响应不完整" in snapshot["source_errors"]["lab"]
    source.items[:] = [dict(item, value=False)]
    assert collector.poll() is None
    snapshot = client.get("/api/tree").json()
    assert snapshot["connections"] == before["connections"] and snapshot["latest"] == before["latest"]
    assert "单位或类型" in snapshot["source_errors"]["lab"]
    source.items[:] = [dict(signalId="d:p", ok=False, error=dict(code="signal_unavailable"))]
    assert collector.poll()["accepted"] == 1
    snapshot = client.get("/api/tree").json()
    assert snapshot["source_errors"]["lab"] is None
    assert snapshot["latest"][mapping.ids["signal:d:p"]]["quality"] == "unavailable"


def test_explicit_failure_keeps_reordered_success(client, source):
    source.device["signals"].append(dict(signalId="d:q"))
    source.module.update(signalCount=2)
    mapping = imported(client, source)
    source.items.insert(0, dict(signalId="d:q", ok=False))
    assert Collector(client, source, source.args).poll()["accepted"] == 2
    latest = client.get("/api/tree").json()["latest"]
    assert latest[mapping.ids["signal:d:p"]]["value"] == 20
    assert latest[mapping.ids["signal:d:q"]]["quality"] == "unavailable"


def test_batch_count_and_ids_checked_per_request(monkeypatch):
    with KuyuanClient(token="") as upstream:
        monkeypatch.setattr(upstream, "MAX_BATCH_SIZE", 1)
        for data in ({}, dict(items=[]), dict(items=[dict(signalId="b", ok=False)]),
                     dict(count=2, items=[dict(signalId="a", ok=False)])):
            monkeypatch.setattr(upstream, "_get_data", lambda *args, **kwargs: data)
            with pytest.raises(IncompleteResponse):
                upstream.get_signals(["a", "b"])


def test_empty_success_response_is_not_an_empty_catalog(monkeypatch):
    with KuyuanClient(token="") as upstream:
        for content in (b"", b'{"data": null}', b'{"error": {}, "data": {"systems": []}}'):
            monkeypatch.setattr(upstream._http, "get", lambda *a, **kw: httpx.Response(200, content=content))
            with pytest.raises(IncompleteResponse):
                upstream.get_twin_tree()


def test_recovery_keeps_prior_commit_separate_from_unsubmitted_batch(client, source, monkeypatch):
    save = Mapping.save

    def interrupt_publication(self, ids, pending=None):
        if pending is None:
            raise OSError("映射发布失败")
        save(self, ids, pending)

    with monkeypatch.context() as patch:
        patch.setattr(Mapping, "save", interrupt_publication)
        with pytest.raises(OSError):
            imported(client, source)
    tree = client.get("/api/tree").json()
    old = Mapping(source.args, tree["model_id"])
    assert not old.ids and old.pending
    point = old.pending["signal:d:p"]
    client.delete(f"/api/nodes/{point}", params={"revision": tree["structure_revision"]}).raise_for_status()
    source.system["modules"].append(dict(moduleId="m2", devices=[]))
    source.args.apply = False
    assert import_model.run(client, source, source.args)["跳过已删"] == ["signal:d:p"]
    assert Mapping(source.args, tree["model_id"]).pending == old.pending

    def disconnect(http, method, path, body=None):
        if method == "POST":
            raise ConnectionError("第二批未提交")
        return request(http, method, path, body)

    request = import_model.request
    source.args.apply = True
    with monkeypatch.context() as patch:
        patch.setattr(import_model, "request", disconnect)
        with pytest.raises(ConnectionError):
            import_model.run(client, source, source.args)
    staged = Mapping(source.args, tree["model_id"])
    assert staged.ids == old.pending and set(staged.pending) == {"module:m2"}
    result = import_model.run(client, source, source.args)
    assert result["新增组合"] == 1 and result["跳过已删"] == ["signal:d:p"]
    final = Mapping(source.args, tree["model_id"])
    assert not final.pending and final.ids == staged.ids | staged.pending
    assert point not in client.get("/api/tree").json()["signals"]


def _legacy_mapping(mapping, ids, pending):
    # 旧版连续中断后，pending 可能含多个批次。按当时的磁盘格式重现。
    document = dict(model_id=mapping.model_id, source=mapping.source, upstream=mapping.upstream,
                    ids=ids, pending=pending)
    mapping.path.write_text(json.dumps(document), encoding="utf8")


@pytest.mark.parametrize("removed", [False, True])
def test_partial_legacy_pending_needs_review_before_preview_or_apply(client, source, removed):
    source.system["modules"] = [dict(moduleId="m", devices=[])]
    mapping = imported(client, source)
    source.system["modules"].append(dict(moduleId="m2", devices=[]))
    tree = client.get("/api/tree").json()
    _, ids, _ = import_model.plan(tree, mapping, directory(source.get_twin_tree()))
    if removed:
        imported(client, source)
        version = client.get("/api/tree").json()["structure_revision"]
        client.post("/api/groups", json=dict(action="dissolve", group_id=ids["module:m2"],
                                             revision=version)).raise_for_status()
    # m 已提交。m2 从未提交或提交后解散，两种情况的映射和可见组合无法区分。
    confirmed = {"system:s": ids["system:s"]}
    pending = {"module:m": ids["module:m"], "module:m2": ids["module:m2"]}
    _legacy_mapping(mapping, confirmed, pending)
    before = mapping.path.read_bytes()
    version = client.get("/api/tree").json()["structure_revision"]
    for apply in (False, True):
        source.args.apply = apply
        with pytest.raises(ValueError, match="旧映射.*module:m2.*备份"):
            import_model.run(client, source, source.args)
        assert mapping.path.read_bytes() == before
        assert client.get("/api/tree").json()["structure_revision"] == version

    # 人工核对后，仅将已提交过的成员移入 ids，未提交的由导入器重建。
    _legacy_mapping(mapping, ids if removed else mapping.ids, {})
    result = import_model.run(client, source, source.args)
    assert result["新增组合"] == (0 if removed else 1)
    assert result["跳过已删"] == (["module:m2"] if removed else [])
    assert Mapping(source.args, mapping.model_id).ids == ids


@pytest.mark.parametrize("submitted", [False, True])
def test_legacy_pending_all_present_or_all_absent(client, source, submitted):
    source.system["modules"] = []
    mapping = imported(client, source)
    source.system["modules"] = [dict(moduleId=k, devices=[]) for k in ("m", "m2")]
    tree = client.get("/api/tree").json()
    _, ids, _ = import_model.plan(tree, mapping, directory(source.get_twin_tree()))
    if submitted:
        imported(client, source)
    _legacy_mapping(mapping, mapping.ids, {k: v for k, v in ids.items() if k not in mapping.ids})
    before = mapping.path.read_bytes()
    for apply in (False, True):
        source.args.apply = apply
        result = import_model.run(client, source, source.args)
        assert result["新增组合"] == (0 if submitted else 2)
        if not apply:
            assert mapping.path.read_bytes() == before
    final = Mapping(source.args, mapping.model_id)
    assert final.ids == ids and not final.pending
    assert len(client.get("/api/tree").json()["groups"]) == 3
