"""调度的授权、积压和回收。用闸门制造竞争，不对主机毫秒性能做断言。"""

import threading
from unittest.mock import Mock

import pytest

from twin_app.application.execution import MAX_JOBS, RESERVED_LIVE
from .helpers import algorithm, app, capture, ingest, initialize, publish, run, session, source, step, wait

TRIGGER = dict(kind="capture", source_id="lab", capture_kind="fast")
FLOW = "/api/pipelines/example"


def _enable(http, enabled=True):
    return http.post(FLOW + "/enabled", json=dict(version=1, enabled=enabled)).raise_for_status().json()


def _latest(http, count=1):
    for _ in range(240):
        results = http.get("/api/runs").raise_for_status().json()["items"]
        if len(results) >= count:
            return wait(http, results[0]["id"])
        threading.Event().wait(.025)
    pytest.fail("未产生预期的调度运行")


def _gate(entered, release):
    def infer(url, payload, timeout):
        entered.set()
        assert release.wait(8)
        return dict(outputs=dict(y=payload["inputs"]["x"]))
    return infer


def _model():
    return step("model", "model", {"x": "a"}, model_id="predict", version="1.0")


def test_scheduled_model_cannot_commit_across_pause_and_resume():
    entered, release = threading.Event(), threading.Event()
    simulate = Mock()
    with app(":memory:", infer=_gate(entered, release), simulate=simulate) as http:
        initialize(http)
        session(http)
        http.post("/api/algorithms", json=algorithm()).raise_for_status()
        nodes = [source("a"), _model(), step("gate", "constant", value=True),
                 step("write", "write", dict(x="model.y"), node_id="out"),
                 step("act", "action", dict(setting="model.y", allow="gate"), operation="demo", mode="automatic")]
        publish(http, nodes, trigger=TRIGGER)
        _enable(http)
        capture(http, "old", dict(a=111))
        try:
            assert entered.wait(5)
            _enable(http, False)
            _enable(http)
        finally:
            release.set()
        result = _latest(http)
        assert result["status"] == "failed" and "调度" in result["error"]
        assert "out" not in http.get("/api/tree").json()["latest"]
        simulate.assert_not_called()
        simulate.return_value = dict(applied=True, readback=dict(setting=2), verification=dict(readback_matches=True))
        capture(http, "new", dict(a=2))
        current = _latest(http, 2)
        assert current["schedule_epoch"] > result["schedule_epoch"]
        assert current["trace"]["published"]["out"]["value"] == 2


def test_pause_revokes_only_schedule_evidence_and_not_manual_approval():
    simulate = Mock(return_value=dict(applied=True, readback=dict(v=1), verification=dict(readback_matches=True)))
    with app(":memory:", simulate=simulate) as http:
        initialize(http)
        session(http)
        publish(http, [source("a"), step("act", "action", {"v": "a"}, operation="demo")], trigger=TRIGGER)
        _enable(http)
        capture(http, "f1", {"a": 1})
        scheduled = _latest(http)
        old = scheduled["actions"][0]
        manual = run(http, capture_id="f1")["actions"][0]
        assert old["status"] == manual["status"] == "pending"
        _enable(http, False)
        _enable(http)
        previous = http.get("/api/runs/" + scheduled["id"]).json()["actions"][0]
        assert previous["status"] == "rejected" and "暂停" in previous["error"]
        assert http.post("/api/actions/" + old["id"] + "/confirm").status_code == 409
        assert http.post("/api/actions/" + manual["id"] + "/confirm").json()["status"] == "applied"
        simulate.assert_called_once()


def test_delay_queue_preserves_observation_order_with_repeated_enable():
    entered, release = threading.Event(), threading.Event()
    with app(":memory:", infer=_gate(entered, release)) as http:
        initialize(http)
        session(http)
        http.post("/api/algorithms", json=algorithm()).raise_for_status()
        publish(http, [source("a"), _model()], trigger=TRIGGER)
        _enable(http)
        keys = [f"c{i}" for i in range(12)]
        try:
            for i, key in enumerate(keys):
                capture(http, key, dict(a=i))
            assert entered.wait(3)
            _enable(http)
            status = http.get("/api/status/workload").raise_for_status().json()
            assert status["files"] is None and status["queue"]["live"] == 1
            assert status["queue"]["captures"][0]["pending"] == len(keys) - 1
            assert status["queue"]["captures"][0]["oldest_s"] >= 0
        finally:
            release.set()
        assert _latest(http, len(keys))["status"] == "succeeded"
        entries = http.get("/api/runs").json()["items"]
        ordered = [http.get("/api/runs/" + row["id"]).json()["options"]["capture_id"] for row in reversed(entries)]
        assert ordered == keys


def test_history_queue_reserves_live_slots_and_cancellation_releases_immediately():
    entered, release = threading.Event(), threading.Event()
    with app(":memory:", infer=_gate(entered, release)) as http:
        initialize(http)
        ingest(http, 10, {"a": 1})
        http.post("/api/algorithms", json=algorithm()).raise_for_status()
        publish(http, [source("a"), _model()])
        publish(http, [source("a")], "live")
        opts = dict(mode="history", start=10, end=11)
        try:
            results = [http.post(FLOW + "/runs", json=opts).raise_for_status().json()
                       for _ in range(MAX_JOBS - RESERVED_LIVE)]
            assert entered.wait(3)
            assert http.post(FLOW + "/runs", json=opts).status_code == 409
            queue = http.get("/api/status/workload").json()["queue"]
            assert queue["queued"] == queue["history"] - 1 == len(results) - 1
            assert run(http, "live")["rows"][0][1] == 1
            old = results[-1]["id"]
            assert http.post(f"/api/runs/{old}/cancel").json()["status"] == "cancelled"
            assert http.post(FLOW + "/runs", json=opts).status_code == 202
        finally:
            release.set()


@pytest.mark.parametrize("readback,valid", [({"wrong": 1}, True), ({"v": None}, True), ({"v": 99}, False)])
def test_inconsistent_receipt_remains_available_but_cannot_be_retried(readback, valid):
    reply = dict(applied=True, readback=readback, verification=dict(readback_matches=True, valid=valid))
    with app(":memory:", simulate=lambda *args: reply) as http:
        initialize(http)
        session(http)
        capture(http, "f", {"a": 1})
        publish(http, [source("a"), step("act", "action", {"v": "a"}, operation="demo")])
        detail = run(http, capture_id="f")
        assert detail["server_time"] >= detail["finished_at"]
        assert "server_time" not in http.app.state.service.run(detail["id"])
        item = detail["actions"][0]
        url = f"/api/actions/{item['id']}/confirm"
        confirmed = http.post(url).raise_for_status().json()
        assert confirmed["status"] == "unknown" and confirmed["result"] == reply
        assert http.post(url).status_code == 409
