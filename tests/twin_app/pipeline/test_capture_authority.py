"""独立传感器按测量时刻归入会话范围，慢帧的提交时刻不能替代许可本身的时钟。"""

import time

import pytest

from .helpers import app, capture, ingest, initialize, publish, run, session, source, step


def _combine():
    return [source("b", independent=True, max_age_s=300), source("a", capture_kind="fast"),
            step("total", "formula", dict(x="a", y="b"), expression="x + y"),
            step("save", "write", dict(x="total"), node_id="out")]


def test_closed_session_cannot_borrow_newer_independent_measurements(client):
    now = time.time()
    initialize(client)
    session(client, key="old", start=now - 100)
    capture(client, "older", dict(a=1), stamp=now - 90, session_id="old")
    client.post("/api/sessions/old/close", json=dict(ended_at=now - 89)).raise_for_status()
    session(client, key="new", start=now - 88)
    ingest(client, now - 3, dict(b=9))
    capture(client, "newer", dict(a=1000), stamp=now - 2, session_id="new")
    publish(client, _combine())
    assert run(client, session_id="new")["trace"]["published"]["out"]["value"] == 1009
    ingest(client, now - 1, dict(b=10))
    assert "缺失" in run(client, session_id="old", status="failed")["error"]
    assert client.get("/api/tree").json()["latest"]["out"]["value"] == 1009
    rows = run(client, mode="history", session_id="old", start=now - 100, end=now,
               fill="forward", max_age_s=300)["rows"]
    assert [r[0] for r in rows] == [now - 90]


@pytest.mark.parametrize("mode", ["history", "replay"])
def test_independent_boundary_uses_measurement_not_insertion_time(client, mode):
    initialize(client)
    session(client, start=10)
    capture(client, "first", dict(a=7), stamp=19)
    client.post("/api/sessions/session/close", json=dict(ended_at=20)).raise_for_status()
    for stamp in (9, 10, 20, 21):
        ingest(client, stamp, dict(b=stamp))
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE samples SET recorded_at=timeline_at+50")
    publish(client, [source("b", independent=True, max_age_s=300)])
    rows = run(client, mode=mode, session_id="session", start=0, end=100)["rows"]
    assert [row[1] for row in rows] == [10, 20]


@pytest.mark.parametrize("independent_first", [False, True])
def test_implicit_session_limits_independent_sensor_and_its_window(client, independent_first):
    now = time.time()
    initialize(client)
    session(client, start=now - 10)
    ingest(client, now - 15, dict(b=2))
    capture(client, "frame", dict(a=12), stamp=now - 5)
    ingest(client, now - 4, dict(b=4))
    client.post("/api/sessions/session/close", json=dict(ended_at=now - 3)).raise_for_status()
    ingest(client, now - 1, dict(b=9))
    nodes = _combine()
    if not independent_first:
        nodes[0], nodes[1] = nodes[1], nodes[0]
    publish(client, nodes)
    assert run(client)["trace"]["published"]["out"]["value"] == 16
    publish(client, nodes[:2] + [step("avg", "window", dict(x="b"), size=2, method="mean")], key="window")
    assert "缺失" in run(client, "window", status="failed")["error"]


def _permit(client, now, *, offset, mode, history):
    initialize(client, dict(a={}, gate=dict(value_type="boolean", history=dict(mode=history))))
    session(client, start=now - 7)
    capture(client, "revoked", dict(gate=False), stamp=now - 4, kind="slow")
    permission = dict(value=True, source_at=now - offset, collected_at=now - 3)
    client.post("/api/captures", json=dict(capture_id="cached", kind="slow", source_id="lab",
                session_id="session", started_at=now - 3, ended_at=now - 3,
                samples=dict(gate=permission))).raise_for_status()
    capture(client, "fast", dict(a=5), stamp=now - 1)
    publish(client, [source("a", capture_kind="fast"), source("gate", capture_kind="slow"),
                     step("act", "action", dict(setting="a", allow="gate"), operation="set", mode=mode)])


@pytest.mark.parametrize("mode", ["review", "automatic"])
@pytest.mark.parametrize("history", ["all", "disabled"])
@pytest.mark.parametrize("restart", [False, True])
def test_new_batch_cannot_reinstate_an_older_permission(tmp_path, mode, history, restart):
    calls = []
    path = tmp_path / "gate.db"

    def verify(http):
        result = run(http, capture_id="fast")
        item, = result["actions"]
        url = "/api/actions/" + item["id"] + "/confirm"
        assert http.post(url).status_code == 409
        action = http.get("/api/runs/" + result["id"]).json()["actions"][0]
        assert action["status"] == "rejected" and "更新" in action["error"]
        assert not calls

    with app(path, simulate=lambda *args: calls.append(args)) as client:
        _permit(client, time.time(), offset=5, mode=mode, history=history)
        assert client.get("/api/tree").json()["latest"]["gate"]["value"] is False
        if not restart:
            verify(client)
    if restart:
        with app(path, simulate=lambda *args: calls.append(args)) as client:
            verify(client)


def test_new_permit_is_valid_after_a_disabled_history_restart(tmp_path):
    path = tmp_path / "gate.db"
    with app(path, simulate=lambda *args: None) as client:
        _permit(client, time.time(), offset=3, mode="review", history="disabled")

    def simulate(op, params, key, context):
        return dict(applied=True, readback=params, verification=dict(readback_matches=True))

    with app(path, simulate=simulate) as client:
        item, = run(client, capture_id="fast")["actions"]
        reply = client.post("/api/actions/" + item["id"] + "/confirm").raise_for_status().json()
        assert reply["status"] == "applied"


def _attach(http, now, mode):
    initialize(http, {"a": dict(history=dict(mode=mode)), "out": dict(source_id="pipeline")})
    session(http, start=now - 700)
    item = dict(value=123, observation_id="hold", collected_at=now - 601)
    for stamp in (now - 601, now - 2):
        http.post("/api/samples/batch", json=dict(
            source_id="lab", samples=dict(a=dict(item, collected_at=stamp)))).raise_for_status()
    request = dict(capture_id="later", source_id="lab", session_id="session", kind="fast",
                   started_at=now - 1, ended_at=now - 1, samples=dict(a=dict(item, collected_at=now - 1)))
    for _ in range(2):
        http.post("/api/captures", json=request).raise_for_status()


@pytest.mark.parametrize("mode", ["all", "disabled", "legacy"])
def test_attaching_a_known_poll_does_not_buy_another_validity_period(tmp_path, mode):
    now = time.time()
    path = tmp_path / "original.db"
    sent = []

    def check(http):
        assert "时效" in run(http, "write", capture_id="later", status="failed")["error"]
        assert "out" not in http.get("/api/tree").json()["latest"]
        for flow in ("review", "automatic"):
            item, = run(http, flow, capture_id="later")["actions"]
            assert item["status"] == "rejected" and "过期" in item["error"]
            assert http.post("/api/actions/" + item["id"] + "/confirm").status_code == 409
        assert not sent
        data = run(http, "read", mode="history", session_id="session")
        assert data["rows"] == [[now - 1, 123]]
        ref = data["trace"]["evidence"][0]["inputs"]["a"]
        assert ref["source_at"] is None and ref["collected_at"] == now - 1
        assert ref["first_collected_at"] == now - 601 and ref["age_s"] == pytest.approx(600)
        assert run(http, "write", mode="history", session_id="session")["rows"] == [[now - 1, None]]

    with app(path, simulate=lambda *args: sent.append(args)) as http:
        _attach(http, now, "all" if mode == "legacy" else mode)
        if mode == "legacy":
            # 旧包没有记录最初的采集时刻，但同一观测的普通历史仍在。
            db = http.app.state.service.store.db
            with db:
                db.execute("UPDATE captures SET body=json_remove(body,'$.first_collected_at')")
        publish(http, [source("a")], key="read")
        publish(http, [source("a", max_age_s=5),
                       step("save", "write", dict(x="a"), node_id="out")], key="write")
        for flow in ("review", "automatic"):
            publish(http, [source("a"), step("gate", "constant", value=True),
                           step("act", "action", dict(setting="a", allow="gate"), operation="set", mode=flow)],
                    key=flow)
        assert "时效" in run(http, "write", status="failed")["error"]
        check(http)
    with app(path, simulate=lambda *args: sent.append(args)) as http:
        check(http)


@pytest.mark.parametrize("mode", ["history", "replay"])
@pytest.mark.parametrize("stamp", [9, 10])
def test_inferred_anchor_session_checks_independent_measurement(client, mode, stamp):
    initialize(client)
    session(client, start=10)
    ingest(client, stamp, dict(b=2))
    capture(client, "first", dict(a=7), stamp=19)
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE samples SET recorded_at=12 WHERE node='b'")
        db.execute("UPDATE captures SET recorded_at=19")
    publish(client, _combine()[:2])
    rows = run(client, mode=mode, anchor="a", start=0, end=30, fill="forward", max_age_s=300)["rows"]
    assert rows == [[19, 2 if stamp == 10 else None, 7]]


def test_session_can_close_while_an_external_calculation_is_running(client, monkeypatch):
    from twin_app.domain.archive import CloseSession

    initialize(client)
    session(client, start=10)
    now = time.time()
    capture(client, "first", dict(a=1), stamp=now - 5)
    ingest(client, now - 1, dict(b=2))
    publish(client, _combine())
    service = client.app.state.service
    original = service.publish_computations

    def close_before_commit(*args, **kwargs):
        service.close_session("session", CloseSession(ended_at=now - 4))
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "publish_computations", close_before_commit)
    result = run(client, session_id="session", status="failed")
    assert "会话" in result["error"]
    assert not service.history("out", 1)
    assert "out" not in service.snapshot()["latest"]


def _slow(http, key, stamp, gate):
    item = dict(collected_at=stamp) | gate
    http.post("/api/captures", json=dict(capture_id=key, kind="slow", source_id="lab",
              session_id="session", started_at=stamp, ended_at=stamp, samples=dict(gate=item))).raise_for_status()


def _publish_review(http, now):
    capture(http, "frame", dict(a=5), stamp=now - 1)
    publish(http, [source("a"), source("gate", capture_kind="slow"),
                   step("act", "action", dict(setting="a", allow="gate"), operation="set", mode="review")])


def _confirm_after_restart(path, *, accepted):
    calls = []

    def simulate(op, params, key, context):
        calls.append(params)
        return dict(applied=True, readback=params, verification=dict(readback_matches=True))

    with app(path, simulate=simulate) as http:
        item, = run(http, capture_id="frame")["actions"]
        result = http.post("/api/actions/" + item["id"] + "/confirm")
        assert result.status_code == (200 if accepted else 409)
        assert calls == ([dict(setting=5)] if accepted else [])
        if accepted:
            assert result.json()["status"] == "applied"


@pytest.mark.parametrize("history", ["all", "disabled", "legacy"])
def test_real_permission_supersedes_a_revocation_attached_to_a_later_frame(tmp_path, history):
    path = tmp_path / "valid.db"
    now = time.time()
    with app(path) as http:
        policy = dict(mode="all" if history == "legacy" else history)
        initialize(http, dict(a={}, gate=dict(value_type="boolean", history=policy)))
        session(http, start=now - 20)
        old = dict(value=False, observation_id="old")
        http.post("/api/samples/batch", json=dict(source_id="lab", samples=dict(
            gate=dict(old, collected_at=now - 10)))).raise_for_status()
        _slow(http, "revoked", now - 4, old)
        _slow(http, "new", now - 3, dict(value=True, source_at=now - 5))
        if history == "legacy":
            db = http.app.state.service.store.db
            with db:
                db.execute("UPDATE captures SET body=json_remove(body,'$.first_collected_at')")
        assert http.get("/api/tree").json()["latest"]["gate"]["value"] is True
        _publish_review(http, now)
    _confirm_after_restart(path, accepted=True)


@pytest.mark.parametrize("bad", [False, True])
def test_revocation_reported_after_its_frame_still_blocks_a_cached_permit(tmp_path, bad):
    path = tmp_path / "late-quality.db"
    now = time.time()
    with app(path) as http:
        initialize(http, dict(a={}, gate=dict(value_type="boolean", history=dict(mode="disabled"))))
        session(http, start=now - 10)
        old = dict(value=None if bad else False, quality="bad" if bad else "good", collected_at=now - 4)
        _slow(http, "revoked", now - 6, old)
        _slow(http, "cached", now - 3, dict(value=True, source_at=now - 5))
        _publish_review(http, now)
    _confirm_after_restart(path, accepted=False)


@pytest.mark.parametrize("history,ordinary,attached", [("disabled", 10, 16), ("all", 16, 10)])
def test_repoll_after_restart_keeps_the_earliest_known_basis(tmp_path, history, ordinary, attached):
    path = tmp_path / "recovered.db"
    old = dict(value=1, observation_id="old")
    with app(path) as http:
        initialize(http, dict(a=dict(history=dict(mode=history))))
        http.post("/api/samples/batch", json=dict(source_id="lab", samples=dict(
            a=dict(old, collected_at=ordinary)))).raise_for_status()
        http.post("/api/captures", json=dict(capture_id="later", source_id="lab", kind="fast",
                  started_at=attached, ended_at=attached, samples=dict(
                      a=dict(old, collected_at=attached)))).raise_for_status()
    with app(path) as http:
        http.post("/api/samples/batch", json=dict(source_id="lab", samples=dict(
            a=dict(old, collected_at=17)))).raise_for_status()
        ingest(http, 15, dict(a=2))
        assert http.get("/api/tree").json()["latest"]["a"]["value"] == 2


@pytest.mark.parametrize("mode", ["interval", "on_change", "all"])
@pytest.mark.parametrize("old", [True, False])
@pytest.mark.parametrize("same_value", [True, False])
def test_equal_clocks_follow_original_submission_order_after_filtered_restart(tmp_path, mode, old, same_value):
    path = tmp_path / "order.db"
    policy = {"mode": mode}
    if mode == "interval":
        policy["interval_seconds"] = 30.0
    now = time.time()
    gate = dict(value=True, source_at=now - 5, observation_id="held")
    with app(path) as http:
        initialize(http, dict(a={}, gate=dict(value_type="boolean", history=policy)))
        session(http, start=now - 9)
        if old:
            http.post("/api/samples/batch", json=dict(source_id="lab", samples=dict(
                gate=dict(gate, collected_at=now - 5)))).raise_for_status()
        first = dict(gate, value=same_value, observation_id="other")
        _slow(http, "first", now - 4, first)
        _slow(http, "last", now - 3, gate)
        # 即使旧版没有记录被取代的成员，已有的历史序号与批次游标也能区分首报和后附。
        db = http.app.state.service.store.db
        with db:
            db.execute("UPDATE captures SET body=json_remove(body,'$.superseded_nodes')")
        _publish_review(http, now)
    _confirm_after_restart(path, accepted=not old)


def test_displaced_observation_remains_ineligible_when_revocation_was_filtered(tmp_path):
    path = tmp_path / "filtered.db"
    now = time.time()
    with app(path) as http:
        policy = dict(mode="interval", interval_seconds=30)
        initialize(http, dict(a={}, gate=dict(value_type="boolean", history=policy)))
        session(http, start=now - 10)
        stamp = now - 5
        held = dict(value=True, observation_id="old", source_at=stamp)
        for gate in (held, dict(held, value=False, observation_id="revoked")):
            http.post("/api/samples/batch", json=dict(source_id="lab", samples=dict(
                gate=dict(gate, collected_at=stamp)))).raise_for_status()
        assert [s.value for s in http.app.state.service.history("gate", 5)] == [True]
        _slow(http, "later", now - 2, held)
        assert http.get("/api/captures/later").json()["superseded_nodes"] == ["gate"]
        _publish_review(http, now)
    _confirm_after_restart(path, accepted=False)


@pytest.mark.parametrize("restart_before_last", [False, True])
@pytest.mark.parametrize("advance", [False, True])
def test_equal_clock_cannot_resolve_a_missing_first_report(tmp_path, restart_before_last, advance):
    path = tmp_path / "missing-first.db"
    now = time.time()
    held = dict(value=True, source_at=now - 5, observation_id="forgotten")

    def submit(http):
        # 第二批要么重复已经无从核对的身份，要么来自一次明确更新的测量。
        new = dict(value=True, source_at=now - 3, observation_id="fresh") if advance else held
        _slow(http, "last", now - 3, new)
        _publish_review(http, now)

    with app(path) as http:
        initialize(http, dict(a={}, gate=dict(value_type="boolean", history=dict(mode="disabled"))))
        session(http, start=now - 9)
        http.post("/api/samples/batch", json=dict(source_id="lab", samples=dict(
            gate=dict(held, collected_at=now - 5)))).raise_for_status()
        _slow(http, "revoked", now - 4, dict(held, value=False, observation_id="other"))
        assert not http.app.state.service.history("gate", 1)
        assert "forgotten" not in http.get("/api/captures/revoked").text
        if not restart_before_last:
            submit(http)
    if restart_before_last:
        with app(path) as http:
            submit(http)
    _confirm_after_restart(path, accepted=advance)


def test_confirming_tied_frames_does_not_issue_a_lookup_per_predecessor(tmp_path):
    with app(tmp_path / "many.db", simulate=lambda *args: None) as http:
        now = time.time()
        initialize(http, dict(a={}, gate=dict(value_type="boolean")))
        session(http, start=now - 20)
        for i in range(32):
            _slow(http, f"tie{i}", now - 4, dict(value=True, source_at=now - 5, observation_id=f"g{i}"))
        _publish_review(http, now)
        ref = run(http, capture_id="frame")["trace"]["inputs"]["gate"]
        service = http.app.state.service
        statements = []
        with service._lock:
            db = service.store.db
            db.set_trace_callback(statements.append)
            try:
                assert not service._action_evidence.superseded(ref, now - 5, service._order["gate"])
            finally:
                db.set_trace_callback(None)
        assert 0 < len(statements) <= 4
