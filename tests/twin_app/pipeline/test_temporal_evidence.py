"""实时副作用只接受可验证的实际依据。模拟执行器仅记录回调，不连接设备。"""

import time

import pytest

from .helpers import app, capture, initialize, publish, run, session, source, step


def _write(src, target):
    return step("save_" + target, "write", {"x": src}, node_id=target)


def _operation(setting, *, mode="review"):
    return step("operation", "action", dict(setting=setting, allow="gate"), operation="set_output", mode=mode)


@pytest.mark.parametrize("mode", ["review", "automatic"])
def test_expired_member_cannot_authorize_even_when_latest_frame_is_fresh(tmp_path, mode):
    sent = []
    with app(tmp_path / "age.db", simulate=lambda *args: sent.append(args)) as client:
        initialize(client)
        session(client)
        now = time.time()
        capture(client, "old", dict(a=1.06), stamp=now - 601)
        capture(client, "new", dict(a=1), stamp=now - 1)
        publish(client, [source("a", max_age_s=5), step("avg", "window", dict(x="a"), size=2, method="mean"),
                         step("gate", "constant", value=True), _operation("avg", mode=mode)])
        result = run(client, capture_id="new")
        item, = result["actions"]
        assert item["status"] == "rejected" and "过期" in item["error"]
        assert abs(item["expires_at"] - (now - 596)) < 0.000001
        assert client.post("/api/actions/" + item["id"] + "/confirm").status_code == 409
        assert not sent


@pytest.mark.parametrize("replace_gate", [False, True])
def test_only_current_branch_captures_need_revalidation_but_warmup_limits_expiry(tmp_path, replace_gate):
    sent = []

    def simulate(operation, params, key, context):
        sent.append(params)
        return dict(applied=True, readback=params, verification=dict(readback_matches=True))

    with app(tmp_path / "branches.db", simulate=simulate) as client:
        initialize(client, dict(a={}, b={}, gate=dict(value_type="boolean")))
        session(client)
        now = time.time()
        capture(client, "unrelated", dict(b=10), stamp=now - 600, kind="other")
        capture(client, "prev", dict(a=1), stamp=now - 5)
        capture(client, "permit", dict(gate=True), stamp=now - 2, kind="slow")
        capture(client, "current", dict(a=3), stamp=now - 1)
        publish(client, [source("a", max_age_s=30), source("gate", capture_kind="slow"),
                         source("b", capture_kind="other"), step("avg", "window", dict(x="a"), size=2,
                                                                 method="mean"), _operation("avg")])
        item, = run(client, capture_id="current")["actions"]
        assert item["status"] == "pending"
        assert abs(item["expires_at"] - (now + 25)) < 0.000001
        assert item["context"]["evidence_capture_ids"] == ["current", "permit"]
        if replace_gate:
            capture(client, "revoked", dict(gate=False), kind="slow")
        reply = client.post("/api/actions/" + item["id"] + "/confirm")
        assert reply.status_code == (409 if replace_gate else 200)
        assert sent == ([] if replace_gate else [dict(setting=2)])


@pytest.mark.parametrize("closed", [False, True])
def test_session_and_latest_results_inherit_branch_event_time(client, closed):
    initialize(client)
    session(client, key="old")
    capture(client, "older", dict(a=10), stamp=10, session_id="old")
    if closed:
        client.post("/api/sessions/old/close", json=dict(ended_at=10)).raise_for_status()
    session(client, key="new")
    capture(client, "newer", dict(a=100), stamp=100, session_id="new")
    publish(client, [source("a"), _write("a", "out")])
    assert run(client)["trace"]["published"]["out"]["source_at"] == 100
    assert "更新" in run(client, session_id="old", status="failed")["error"]
    latest = client.get("/api/tree").json()["latest"]["out"]
    assert latest["value"] == latest["source_at"] == 100


def test_two_writes_in_one_run_do_not_borrow_other_branch_time_or_support(client):
    initialize(client, dict(a={}, b={}, p=dict(source_id="pipeline"), q=dict(source_id="pipeline")))
    session(client)
    capture(client, "one", dict(a=2), stamp=10)
    capture(client, "two", dict(b=4), stamp=20)
    publish(client, [source("a"), source("b"), _write("a", "p"), _write("b", "q")])
    trace = run(client, session_id="session")["trace"]
    assert trace["published"]["p"]["source_at"] == 10
    assert trace["published"]["q"]["source_at"] == 20
    assert trace["derivations"]["p"]["support_capture_ids"] == ["one"]
    assert trace["derivations"]["q"]["support_capture_ids"] == ["two"]


@pytest.mark.parametrize("second_measurement", [9, 8.5])
def test_fast_loop_frame_order_and_measurement_age_survive_a_second_write(client, second_measurement):
    calc = dict(source_id="pipeline")
    initialize(client, dict(a={}, p=calc, q=calc))
    session(client)
    for key, end, observed, value in [("old", 10, 9, 1), ("new", 11, second_measurement, 2)]:
        payload = dict(capture_id=key, session_id="session", source_id="lab", kind="fast_loop",
                       started_at=end, ended_at=end,
                       samples=dict(a=dict(value=value, source_at=observed, collected_at=end)))
        client.post("/api/captures", json=payload).raise_for_status()
    publish(client, [source("a", capture_kind="fast_loop"), _write("a", "p")], key="first")
    publish(client, [source("p"), _write("p", "q")], key="second")
    publish(client, [source("a", capture_kind="fast_loop"), source("q")], key="inspect")
    first = run(client, "first", session_id="session")
    second = run(client, "second", session_id="session")
    for result, target in [(first, "p"), (second, "q")]:
        ref = result["trace"]["derivations"][target]
        assert result["trace"]["published"][target]["source_at"] == ref["source_at"] == 11
        assert ref["measured_at"] == second_measurement and ref["latest_capture_seq"] == 2
        assert ref["support_capture_ids"] == ["new"]
    assert "更新" in run(client, "first", capture_id="old", status="failed")["error"]
    history = run(client, "inspect", mode="history", session_id="session")
    assert history["rows"] == [[10, 1, None], [11, 2, 2]]
    assert history["trace"]["evidence"][-1]["inputs"]["q"]["age_s"] == 11 - second_measurement
    assert run(client, "inspect", mode="history", session_id="session", max_age_s=1)["rows"][-1][-1] is None


def test_downstream_cannot_extend_an_expired_upstream_deadline(client):
    initialize(client, dict(a={}, p=dict(source_id="pipeline"), q=dict(source_id="pipeline")))
    session(client)
    stamp = int(time.time()) - 10
    capture(client, "first", dict(a=7), stamp=stamp)
    publish(client, [source("a", max_age_s=1), _write("a", "p")], key="up")
    publish(client, [source("p", max_age_s=30), _write("p", "q")], key="down")
    result = run(client, "up", capture_id="first")
    assert result["trace"]["derivations"]["p"]["expires_at"] == stamp + 1
    assert "时效" in run(client, "down", status="failed")["error"]
    assert "q" not in client.get("/api/tree").json()["latest"]
    # 历史按当时的时刻判断。恰好到期仍可用，之后不可继续前向填充。
    publish(client, [source("p")], key="inspect")
    history = run(client, "inspect", mode="history", step_s=1, start=stamp, end=stamp + 2,
                  fill="forward", max_age_s=30)
    assert history["rows"] == [[stamp, 7], [stamp + 1, None]]


@pytest.mark.parametrize("gap", [5, 5.01, 600])
def test_window_statistic_expired_at_output_time_is_read_only(client, gap):
    initialize(client)
    session(client)
    capture(client, "prior", {"a": 100}, stamp=10)
    capture(client, "current", {"a": 10}, stamp=10 + gap)
    publish(client, [source("a", max_age_s=5), step("w", "window", {"x": "a"}, size=2, method="mean"),
                     _write("w", "out")])
    assert run(client, mode="history", session_id="session")["rows"][-1] == [10 + gap, 55]
    result = run(client, capture_id="current", status="failed" if gap > 5 else "succeeded")
    latest = client.get("/api/tree").json()["latest"]
    if gap > 5:
        assert "时效" in result["error"] and "out" not in latest
    else:
        assert result["trace"]["derivations"]["out"]["expires_at"] == 15
        assert latest["out"]["value"] == 55


def test_derived_session_survives_multiple_hops_restart_and_history_queries(tmp_path):
    path = tmp_path / "sources.db"
    calc = dict(source_id="pipeline")
    with app(path) as client:
        initialize(client, dict(a={}, b={}, p=calc, q=calc, r=calc))
        session(client, key="A")
        session(client, key="B")
        capture(client, "frameA", dict(a=9), stamp=10, session_id="A")
        capture(client, "frameB", dict(b=4), stamp=10, session_id="B")
        for key, src, target in [("p1", "a", "p"), ("q1", "b", "q"), ("r2", "p", "r")]:
            publish(client, [source(src), _write(src, target)], key=key)
            run(client, key)
        publish(client, [source("q"), source("r")], key="mix")
        publish(client, [source("r")], key="one")
        publish(client, [source("q"), source("r", independent=True, max_age_s=30)], key="independent")
    with app(path) as client:
        ref = run(client, "one")["trace"]["inputs"]["r"]
        assert ref["session_id"] == "A" and ref["source_at"] == 10
        assert ref["capture_id"] is None and ref["derivation"]["support_capture_ids"] == ["frameA"]
        assert run(client, "one", session_id="A")["rows"][0][-1] == 9
        assert "不同会话" in run(client, "mix", status="failed")["error"]
        assert "独立" in run(client, "independent", status="failed")["error"]
        opts = dict(mode="history", start=9, end=11)
        assert "多个实验会话" in run(client, "mix", status="failed", **opts)["error"]
        assert "独立" in run(client, "independent", status="failed", **opts)["error"]
        selected = run(client, "mix", session_id="A", **opts)
        assert selected["rows"] == [[10, None, 9]]
        evidence = selected["trace"]["evidence"][0]["inputs"]["r"]
        assert evidence["session_id"] == "A" and evidence["archive_seq"] is None
        assert evidence["sample_seq"] is not None and evidence["capture_id"] is None


def test_derived_reading_is_not_raw_authorization_even_in_matching_session(tmp_path):
    sent = []
    with app(tmp_path / "raw.db", simulate=lambda *args: sent.append(args)) as client:
        initialize(client, dict(a={}, gate=dict(value_type="boolean"), p=dict(source_id="pipeline")))
        session(client)
        capture(client, "seed", dict(a=3))
        publish(client, [source("a"), _write("a", "p")], key="seed")
        run(client, "seed", capture_id="seed")
        capture(client, "permission", dict(gate=True))
        publish(client, [source("p"), source("gate"), _operation("p")])
        item, = run(client, capture_id="permission")["actions"]
        assert item["status"] == "rejected" and not sent
        db = client.app.state.service.store.db
        with db:
            db.execute("UPDATE flow_runs SET detail=json_remove(detail,'$.trace.derivations') WHERE flow='seed'")
        result = run(client, capture_id="permission", status="failed")
        assert not result["actions"] and not sent


def test_future_frame_cannot_authorize_or_publish_even_if_member_is_current(tmp_path):
    sent = []
    with app(tmp_path / "future.db", simulate=lambda *args: sent.append(args)) as client:
        initialize(client)
        session(client)
        now = time.time()
        body = dict(capture_id="future", session_id="session", source_id="lab", kind="fast",
                    started_at=now, ended_at=now + 3600, samples=dict(a=dict(value=9, collected_at=now)))
        client.post("/api/captures", json=body).raise_for_status()
        publish(client, [source("a"), step("gate", "constant", value=True), _operation("a")])
        item, = run(client, capture_id="future")["actions"]
        assert item["status"] == "rejected" and "超前" in item["error"]
        publish(client, [source("a"), _write("a", "out")], key="write")
        assert "超前" in run(client, "write", capture_id="future", status="failed")["error"]
        assert not sent and "out" not in client.get("/api/tree").json()["latest"]
        assert run(client, "write", mode="history", session_id="session")["rows"] == [[now + 3600, 9]]
