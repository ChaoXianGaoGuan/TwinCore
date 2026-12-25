"""不连接真实设备。所有回调均由当前测试注入，存储位于本测试的临时目录。"""

import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from twin_app.application import pipelines

from .helpers import algorithm, app, capture, draft, ingest, initialize, publish, run, session, source, step, wait


def success(operation, params, key, context):
    return dict(applied=True, readback=params, verification=dict(readback_matches=True))


def setup_action(http, *, auto=False, gate=True, **source_params):
    initialize(http)
    session(http)
    nodes = [source("a", **source_params), step("gate", "constant", value=gate),
             step("operation", "action", dict(setting="a", allow="gate"),
                  operation="set_output", mode="automatic" if auto else "review")]
    publish(http, nodes)
    capture(http, "frame", dict(a=1))
    return nodes


def action(http, key="frame", state="pending"):
    result = run(http, capture_id=key)
    item, = result["actions"]
    assert item["status"] == state
    return "/api/actions/" + item["id"], result


def eventually(check, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.03)
    raise AssertionError("等待状态转换超时")


def test_model_request_cannot_change_the_following_window_clock():
    def infer(url, payload, timeout):
        payload["context"]["timestamp"] = 42
        return dict(outputs={"y": payload["inputs"]["x"]})

    with app(":memory:", infer=infer) as http:
        initialize(http)
        for stamp in range(80, 83):
            ingest(http, stamp, {"a": stamp})
        http.post("/api/algorithms", json=algorithm()).raise_for_status()
        publish(http, [source("a"), step("infer", "model", {"x": "a"}, model_id="predict", version="1.0"),
                       step("w", "window", {"x": "infer.y"}, method="mean", size=2)])
        evidence = run(http, mode="history", start=80, end=83)["trace"]["evidence"]
        assert [row["windows"]["w"]["end"] for row in evidence] == [80, 81, 82]


def test_model_versions_and_dry_runs(tmp_path):
    invocations = []

    def infer(url, payload, timeout):
        assert not http.app.state.service._lock._is_owned()
        assert url == algorithm()["endpoint"] and timeout == 5
        assert payload["version"] == "1.0" and payload["model_id"] == "predict"
        invocations.append(payload)
        return dict(outputs={"y": payload["inputs"]["x"] + 0.1})

    with app(tmp_path / "example.db", infer=infer) as http:
        initialize(http)
        ingest(http, 5, dict(a=0.8))
        assert http.get("/api/algorithms").json()["allowed_ports"] == [19023]
        http.post("/api/algorithms", json=algorithm()).raise_for_status()
        assert http.post("/api/algorithms", json=algorithm()).status_code == 409
        path = "/api/algorithms/predict/1.0/test"
        assert http.post(path, json=dict(inputs=dict(x=0.8))).json()["outputs"]["y"] == 0.9
        assert http.post(path, json=dict(inputs=dict(x=True))).status_code == 422
        assert http.post(path, json=dict(inputs=dict(z=0.5))).status_code == 422
        nodes = [source("a"), step("model", "model", dict(x="a"), model_id="predict", version="1.0"),
                 step("write", "write", dict(x="model.y"), node_id="out"),
                 step("request", "action", dict(setting="model.y"), operation="advice")]
        publish(http, nodes)
        preview = http.post("/api/pipelines/preview", json=dict(pipeline=draft(nodes))).raise_for_status().json()
        assert preview["actions"][0]["status"] == "simulated"
        assert http.get("/api/runs").json()["items"] == []
        for mode in ("history", "replay"):
            result = run(http, mode=mode, start=1, end=time.time() + 1)
            assert result["actions"] == [] and not result["dataset_id"]
        assert http.get("/api/signals/out/history").json() == []
        result = run(http)
        item = result["actions"][0]
        assert item["status"] == "simulated"
        assert http.post("/api/actions/" + item["id"] + "/confirm").status_code == 409
        assert result["trace"]["published"]["out"]["observation_id"] == result["id"]
        assert result["trace"]["algorithms"] == dict(model=dict(id="predict", version="1.0"))
        assert http.get("/api/signals/out/history").json()[0]["value"] == 0.9
        assert len(invocations) == 5
        for call in invocations:
            assert call["inputs"].keys() == {"x"}
            assert call["context"].keys() <= {"test", "timestamp", "run_id", "mode", "preview"}


@pytest.mark.parametrize("url", ["http://127.0.0.1:19024/demo", "https://127.0.0.1:19023/test",
                                 "http://localhost:19023/predict", "http://127.0.0.1:19023/test?k=v",
                                 "http://127.0.0.1:19023/a/../test", "http://example.org/predict"])
def test_allowlist_and_local_default(tmp_path, url):
    with app(tmp_path / "test.db", infer=lambda *_: None) as http:
        assert http.post("/api/algorithms", json=algorithm(endpoint=url)).status_code == 422
    with app(tmp_path / "test.db") as http:
        assert http.get("/api/algorithms").json()["allowed_ports"] == []
        assert http.post("/api/algorithms", json=algorithm()).status_code == 422


@pytest.mark.parametrize("reply", [None, {}, {"outputs": {"a": 3}}, {"outputs": {"y": float("nan")}},
                                    {"outputs": {"y": 10**500}},
                                    {"outputs": {"y": 2, "extra": 0}}, {"outputs": {"y": True}}])
def test_model_output_checks(tmp_path, reply):
    with app(tmp_path / "test.db", infer=lambda *_: reply) as http:
        http.post("/api/algorithms", json=algorithm()).raise_for_status()
        response = http.post("/api/algorithms/predict/1.0/test", json=dict(inputs=dict(x=1)))
        assert response.status_code == 422


def test_two_approvers_at_most_one_command(tmp_path):
    entered, release = threading.Event(), threading.Event()
    sent = []

    def simulate(operation, params, key, context):
        assert not http.app.state.service._lock._is_owned()
        assert context["parameter_specs"]["setting"]["dtype"] == "float64"
        assert context["capture_id"] == "frame" and context["session_id"] == "session"
        sent.append(key)
        entered.set()
        assert release.wait(4)
        return success(operation, params, key, context)

    with app(tmp_path / "test.db", simulate=simulate) as http:
        setup_action(http)
        route, result = action(http)
        with ThreadPoolExecutor(1) as pool:
            request = pool.submit(http.post, route + "/confirm")
            try:
                assert entered.wait(3)
                assert http.post(route + "/confirm").status_code == 409
                assert http.post(route + "/reject").status_code == 409
                assert http.get("/api/runs/" + result["id"]).json()["actions"][0]["status"] == "executing"
                ingest(http, time.time(), dict(b=2))
            finally:
                release.set()
            assert request.result().json()["status"] == "applied"
        assert http.post(route + "/confirm").status_code == 409
        assert len(sent) == 1


def test_expired_replaced_stopped_and_rejected(tmp_path):
    calls = []
    with app(tmp_path / "test.db", simulate=lambda *a: calls.append(a)) as http:
        setup_action(http)
        rejected, _ = action(http)
        assert http.post(rejected + "/reject").json()["status"] == "rejected"
        assert http.post(rejected + "/confirm").status_code == 409
        old, _ = action(http)
        capture(http, "new", dict(a=2))
        assert http.post(old + "/confirm").status_code == 409
        current, _ = action(http, "new")
        http.post("/api/sessions/session/close", json=dict(ended_at=time.time())).raise_for_status()
        assert http.post(current + "/confirm").status_code == 409
        action(http, "new", state="rejected")
        session(http, "again")
        capture(http, "ancient", dict(a=1), stamp=time.time() - 360, session_id="again")
        action(http, "ancient", state="rejected")
        assert calls == []


def test_revalidate_age_on_confirmation(tmp_path):
    with app(tmp_path / "test.db", simulate=success) as http:
        setup_action(http, max_age_s=0.2)
        route, result = action(http)
        end = result["actions"][0]["expires_at"]
        time.sleep(max(0, end - time.time()) + 0.01)
        assert http.post(route + "/confirm").status_code == 409


@pytest.mark.parametrize("case", ["rollback", "elapsed", "during_check"])
def test_authorization_checks_both_clocks_after_last_query(monkeypatch, case):
    calls = []
    with app(":memory:", simulate=lambda *args: calls.append(args)) as http:
        setup_action(http)
        route, job = action(http)
        [pending] = job["actions"]
        assert "_deadline" not in pending
        now = pending["created_at"]
        tick = time.monotonic()
        monkeypatch.setattr(pipelines, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: tick))
        if case == "rollback":
            now -= 1
        elif case == "elapsed":
            tick += 301
        else:
            def slow_lookup(item):
                nonlocal now
                now = item["expires_at"] + 1
                return False

            monkeypatch.setattr(http.app.state.service._flows, "action_taken", slow_lookup)
        assert http.post(route + "/confirm").status_code == 409
        [rejected] = http.get("/api/runs/" + job["id"]).json()["actions"]
        assert rejected["status"] == "rejected" and not calls


def test_adapter_cannot_erase_request_or_repeat_an_unknown_action():
    attempts = []

    def simulate(operation, parameters, key, context):
        attempts.append(key)
        context.pop("capture_id")
        context["parameter_specs"].clear()
        parameters.pop("setting")
        return dict(applied=True, readback={}, verification=dict(readback_matches=True))

    with app(":memory:", simulate=simulate) as http:
        setup_action(http)
        route, first = action(http)
        result = http.post(route + "/confirm").raise_for_status().json()
        assert result["status"] == "unknown"
        assert result["parameters"] == {"setting": 1}
        assert result["context"] == first["actions"][0]["context"]
        assert "_deadline" not in result
        duplicate, _ = action(http)
        assert http.post(duplicate + "/confirm").status_code == 409
        assert attempts == [result["id"]]


def test_late_frame_cannot_supersede_or_authorize_action(tmp_path):
    with app(tmp_path / "test.db", simulate=success) as http:
        setup_action(http)
        first, _ = action(http)
        capture(http, "late", {"a": 1}, stamp=time.time() - 5)
        second, _ = action(http, "late")
        for route in (first, second):
            assert http.post(route + "/confirm").status_code == 409


def test_no_borrowing_a_different_frame_to_get_permission(tmp_path):
    with app(tmp_path / "test.db", simulate=success) as http:
        setup_action(http, capture_kind="slow")
        capture(http, "slow", {"a": 1}, kind="slow")
        capture(http, "bad", {"b": 1}, valid=False)
        result = run(http, capture_id="bad", status="failed")
        assert not result["actions"] and "无效" in result["error"]
        capture(http, "different", {"b": 2})
        action(http, "different", state="rejected")


def test_action_dedupes_across_runs_and_cannot_use_a_disconnected_signal(tmp_path):
    with app(tmp_path / "test.db", simulate=success) as http:
        setup_action(http)
        first, _ = action(http)
        second, run2 = action(http)
        assert http.post(first + "/confirm").json()["status"] == "applied"
        assert http.post(second + "/confirm").status_code == 409
        assert http.get("/api/runs/" + run2["id"]).json()["actions"][0]["status"] == "rejected"
        publish(http, [source("a"), step("k", "constant", value=1),
                       step("act", "action", {"setting": "k"}, operation="set_output")], version=1)
        action(http, state="rejected")


def test_older_capture_cannot_overwrite_more_recent_output(client):
    initialize(client)
    session(client)
    capture(client, "first", {"a": 1}, stamp=10)
    capture(client, "second", {"a": 2}, stamp=11)
    publish(client, [source("a"), step("save", "write", {"x": "a"}, node_id="out")])
    result = run(client, capture_id="second")
    assert result["trace"]["published"]["out"]["source_at"] == 11
    assert "更新" in run(client, capture_id="first", status="failed")["error"]
    assert client.get("/api/tree").json()["latest"]["out"]["value"] == 2


@pytest.mark.parametrize("reply,status", [(dict(applied=False, reason="不允许"), "failed"),
                                          (None, "unknown"), (dict(applied=True), "unknown"),
                                          (dict(applied=True, readback={"x": 1},
                                                verification=dict(readback_matches=False)), "unknown")])
def test_uncertain_receipt_is_terminal(tmp_path, reply, status):
    with app(tmp_path / "test.db", simulate=lambda *_: reply) as http:
        setup_action(http)
        route, _ = action(http)
        assert http.post(route + "/confirm").json()["status"] == status
        assert http.post(route + "/confirm").status_code == 409
        unknown = http.get("/api/runs?unknown_only=1").raise_for_status().json()["items"]
        assert len(unknown) == (1 if status == "unknown" else 0)


@pytest.mark.parametrize("gate", [True, False])
def test_auto_simulation_requires_gate_and_live_mode(tmp_path, gate):
    calls = []

    def simulate(*args):
        calls.append(args)
        return success(*args)

    with app(tmp_path / "test.db", simulate=simulate) as http:
        nodes = setup_action(http, auto=True, gate=gate)
        for mode in ("history", "replay"):
            assert run(http, mode=mode, session_id="session")["actions"] == []
        http.post("/api/pipelines/preview", json=dict(pipeline=draft(nodes), options=dict(
            capture_id="frame"))).raise_for_status()
        assert calls == []
        result = run(http, capture_id="frame")
        state = "applied" if gate else "rejected"
        eventually(lambda: http.get("/api/runs/" + result["id"]).json()["actions"][0]["status"] == state)
        assert len(calls) == int(gate)


def test_unknown_receipts_are_filtered_before_paging(tmp_path):
    with app(tmp_path / "receipts.db", simulate=lambda *_: None) as http:
        setup_action(http)
        expected = []
        for i in range(3):
            frame = f"input{i}"
            capture(http, frame, dict(a=i))
            route, result = action(http, frame)
            assert http.post(route + "/confirm").json()["status"] == "unknown"
            expected.append(result["id"])
            run(http, mode="replay", session_id="session")

        def page(index, **cursor):
            params = dict(pipeline_id="example", limit=1, unknown_only=True, **cursor)
            data = http.get("/api/runs", params=params).raise_for_status().json()
            assert [r["id"] for r in data["items"]] == [expected[index]]
            assert data["items"][0]["has_unknown_action"] is True
            return data

        head = page(2)
        mid = page(1, before_id=head["older"])
        last = page(0, before_id=mid["older"])
        assert last["older"] is None and head["newer"] is None
        mid = page(1, after_id=last["newer"])
        assert page(2, after_id=mid["newer"]) == head


def test_restart_never_resubmits_pending_or_uncertain(tmp_path):
    path = tmp_path / "test.db"
    with app(path, simulate=success) as http:
        setup_action(http)
        _, pending = action(http)
        route, executing = action(http)
        service = http.app.state.service
        service.claim_action(executing["actions"][0]["id"], approve=True)
        queued = dict(id="incomplete", pipeline_id="example", status="running", created_at=1)
        service._flows.create_run(queued, {})
    with app(path, simulate=success) as http:
        assert http.get("/api/runs/" + pending["id"]).json()["actions"][0]["status"] == "rejected"
        assert http.get("/api/runs/" + executing["id"]).json()["actions"][0]["status"] == "unknown"
        assert http.post(route + "/confirm").status_code == 409
        assert http.get("/api/runs/incomplete").json()["status"] == "interrupted"
        # 计算已成功也可能需要核对动作。拒绝的建议与中断计算都不能混进未知清单。
        [found] = http.get("/api/runs?unknown_only=true").raise_for_status().json()["items"]
        assert found["id"] == executing["id"] and found["status"] == "succeeded"
        assert found["has_unknown_action"] is True
        flags = {r["id"]: r["has_unknown_action"] for r in http.get("/api/runs").json()["items"]}
        assert flags == {pending["id"]: False, executing["id"]: True, "incomplete": False}
        http.delete("/api/pipelines/example?version=1").raise_for_status()
        assert http.get("/api/runs?unknown_only=1&pipeline_id=example").json()["items"] == [found]
        assert http.get("/api/runs?unknown_only=1&pipeline_id=other").json()["items"] == []


def test_scheduler_consumes_new_matching_captures_once(tmp_path):
    path = tmp_path / "test.db"
    with app(path) as http:
        initialize(http)
        session(http)
        capture(http, "old", dict(a=1))
        publish(http, [source("a")], trigger=dict(kind="capture", source_id="lab", capture_kind="fast"))
        switch = "/api/pipelines/example/enabled"
        http.post(switch, json=dict(enabled=True, version=1)).raise_for_status()
        capture(http, "wrong", dict(a=2), kind="slow")
        stamp = time.time()
        for _ in range(2):
            capture(http, "new", dict(a=3), stamp=stamp)
        first = eventually(lambda: http.get("/api/runs").json()["items"])
        assert first[0]["trigger"] == "capture"
        result = wait(http, first[0]["id"])
        assert result["rows"][0][1] == 3
        http.post(switch, json=dict(enabled=False, version=1)).raise_for_status()
        capture(http, "paused", dict(a=4))
        http.post(switch, json=dict(enabled=True, version=1)).raise_for_status()
        publish(http, [source("a")], key="clock", trigger=dict(kind="interval", seconds=10))
        http.post("/api/pipelines/clock/enabled", json=dict(enabled=True, version=1)).raise_for_status()
        eventually(lambda: http.get("/api/runs?pipeline_id=clock").json()["items"])
        assert len(http.get("/api/runs?pipeline_id=example").json()["items"]) == 1
    with app(path) as http:
        assert not any(p["enabled"] for p in http.get("/api/pipelines").json()["items"])


@pytest.mark.parametrize("cancel", [True, False])
def test_cancel_or_republish_while_model_in_flight(tmp_path, cancel):
    entered = threading.Event()
    release = threading.Event()

    def infer(*args):
        entered.set()
        assert release.wait(4)
        return dict(outputs=dict(y=1))

    with app(tmp_path / "test.db", infer=infer) as http:
        initialize(http)
        ingest(http, time.time(), dict(a=0.8))
        http.post("/api/algorithms", json=algorithm()).raise_for_status()
        nodes = [source("a"), step("predict", "model", dict(x="a"), model_id="predict", version="1.0"),
                 step("output", "write", dict(x="predict.y"), node_id="out")]
        publish(http, nodes)
        key = http.post("/api/pipelines/example/runs", json={}).json()["id"]
        try:
            assert entered.wait(3)
            if cancel:
                second = http.post("/api/pipelines/example/runs", json={}).json()["id"]
                for job in (key, second):
                    http.post("/api/runs/" + job + "/cancel").raise_for_status()
            else:
                publish(http, nodes, version=1)
            ingest(http, time.time(), dict(b=0.9))
        finally:
            release.set()
        if cancel:
            assert wait(http, second)["status"] == "cancelled"
            assert wait(http, key)["status"] == "cancelled"
            assert http.post("/api/runs/" + key + "/cancel").status_code == 409
        else:
            assert wait(http, key)["status"] == "failed"
        assert http.get("/api/signals/out/history").json() == []


@pytest.mark.parametrize("dataset", [True, False])
def test_result_persistence_failure_rolls_back_files_and_readings(tmp_path, monkeypatch, dataset):
    with app(tmp_path / "test.db") as http:
        initialize(http)
        ingest(http, time.time(), dict(a=1))
        target = (step("table", "dataset", dict(a="a"), name="表") if dataset
                  else step("output", "write", dict(x="a"), node_id="out"))
        publish(http, [source("a"), target])
        service = http.app.state.service
        original = service._flows.store_result

        def fail_once(summary, detail, **options):
            if summary["status"] == "succeeded":
                raise sqlite3.OperationalError("模拟归档故障")
            original(summary, detail, **options)

        monkeypatch.setattr(service._flows, "store_result", fail_once)
        opts = dict(mode="history", start=0, end=time.time() + 1) if dataset else {}
        result = run(http, status="failed", **opts)
        assert not result["dataset_id"] and result["actions"] == []
        assert not http.get("/api/datasets").json()["items"]
        assert "out" not in service.snapshot()["latest"]
        assert "published" not in result["trace"]
        assert not list(http.app.state.execution.files.root.glob("*"))
