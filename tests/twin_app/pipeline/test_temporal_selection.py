"""时间边界、归档可见性与训练行的可复算依据。所有时间调整只作用于临时测试库。"""

import io
import json
import math
import time
from zipfile import ZipFile

import pytest

from twin_app.application.flow_time import bins, deadline, timely
from twin_app.domain.signals import LatestValue
from .helpers import app, capture, draft, ingest, initialize, publish, run, session, source, step


def _timed_frame(client, key, ended, measured, **values):
    body = dict(capture_id=key, session_id="session", source_id="lab", kind="fast",
                started_at=ended, ended_at=ended,
                samples={k: dict(value=v, collected_at=ended, source_at=measured) for k, v in values.items()})
    client.post("/api/captures", json=body).raise_for_status()


@pytest.mark.parametrize("scope", [{}, {"session_id": "session"}, {"capture_id": "current"}])
@pytest.mark.parametrize("second", [None, 10, 10.2])
def test_parallel_live_windows_share_prior_batch_identity(client, scope, second):
    initialize(client)
    session(client)
    if second is None:
        capture(client, "both", {"a": 1, "b": 30}, stamp=10)
    else:
        capture(client, "one", {"a": 1}, stamp=10)
        capture(client, "two", {"b": 30}, stamp=second)
    capture(client, "current", {"a": 5, "b": 7}, stamp=11)
    signals = [source(k, capture_kind="fast", same_capture=True) for k in ("a", "b")]
    windows = [step("w" + k, "window", {"x": k}, size=2, method="mean") for k in ("a", "b")]
    publish(client, [*signals, *windows, step("add", "formula", {"x": "wa", "y": "wb"}, expression="x+y")])
    if second is None:
        assert run(client, **scope)["rows"][0][-1] == 21.5
    else:
        assert "同一采集批次" in run(client, status="failed", **scope)["error"]


def test_capture_backlog_bounds_count_and_returns_first_pending_receipt(client):
    db = client.app.state.service.store.db
    with db:
        db.executemany("""INSERT INTO captures(capture_id,source_id,kind,body,digest,started_at,ended_at,recorded_at)
                        VALUES(?,'lab','fast','{}','x',1,1,?)""", ((str(i), i) for i in range(1, 1002)))
    backlog = client.app.state.reads.flow.capture_backlog
    assert backlog(0, "lab", "fast") == (1000, True, 1)
    assert backlog(1, "lab", "fast") == (1000, False, 2)
    assert backlog(1001, "lab", "fast") == backlog(0, "lab", "slow") == (0, False, None)


@pytest.mark.parametrize("base,edge,end", [(0, 0.1, 0.2), (-0.2, -0.1, 0),
                                          (1700000000.1, 1700000000.2, 1700000000.3)])
def test_decimal_grid_and_age_agree_at_adjacent_instants(base, edge, end):
    before = math.nextafter(edge, -math.inf)
    after = math.nextafter(edge, math.inf)
    events = [(before,), (edge,), (after,)]
    groups = [(at, list(rows)) for at, _, rows in bins(events, base, end, 0.1)]
    assert groups == [(base, [(before,)]), (edge, [(edge,), (after,)])]
    sample = dict(sample=dict(collected_at=base))
    assert timely(sample, edge, 0.1) and not timely(sample, after, 0.1)
    assert not timely(dict(sample=dict(collected_at=after)), edge, 0.1)
    assert deadline(base, 0.1) == edge
    assert not timely(dict(sample=dict(collected_at=math.nextafter(base, -math.inf))), edge, 0.1)


def test_utc_tenths_do_not_lose_a_sample_or_add_an_empty_bin(client):
    initialize(client)
    expected = [[float(f"1700000000.{v}"), v] for v in range(2, 10)]
    for stamp, value in expected:
        ingest(client, stamp, dict(a=value))
    publish(client, [source("a", max_age_s=0.1)])
    result = run(client, mode="history", start=1700000000.2, end=1700000001, step_s=0.1)
    assert result["rows"] == expected and result["quality"]["a"]["invalid"] == 0


def test_replay_receipt_controls_visibility_but_late_slow_frame_does_not_rewind(client):
    initialize(client)
    session(client)
    capture(client, "new", {"b": 8}, stamp=8, kind="slow")
    capture(client, "late", {"b": 5}, stamp=5, kind="slow")
    capture(client, "fast", {"a": 10}, stamp=10)
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE captures SET recorded_at=CASE WHEN capture_id='late' THEN 9 ELSE ended_at END")
    publish(client, [source("a", capture_kind="fast"), source("b", capture_kind="slow")])
    assert run(client, capture_id="fast")["rows"] == [[10, 10, 8]]
    for mode in ("history", "replay"):
        result = run(client, mode=mode, session_id="session", anchor="a", fill="forward", max_age_s=60)
        assert result["rows"] == [[10, 10, 8]]
        assert result["trace"]["evidence"][0]["inputs"]["b"]["capture_id"] == "new"


@pytest.mark.parametrize("arrival", [43, 44, 44.000001])
def test_replay_respects_anchor_cursor_even_after_clock_rollback(client, arrival):
    initialize(client)
    session(client, start=39)
    ingest(client, 40, dict(b=20))
    capture(client, "f1", {"a": 6}, stamp=44)
    ingest(client, 43, dict(b=21))
    capture(client, "f2", {"a": 4}, stamp=49)
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE captures SET recorded_at=ended_at")
        db.execute("UPDATE samples SET recorded_at=CASE WHEN timeline_at=43 THEN ? ELSE timeline_at END",
                   (arrival,))
    publish(client, [source("a", capture_kind="fast"), source("b", independent=True, max_age_s=8)])
    result = run(client, mode="replay", session_id="session", anchor="a", fill="forward", max_age_s=20)
    assert result["rows"] == [[44, 6, 20], [49, 4, 21]]
    assert result["quality"]["b"]["filled"] == 2


def test_replay_excludes_measurement_from_before_session_even_if_received_after_start(client):
    initialize(client)
    session(client, start=10)
    capture(client, "f1", {"a": 1}, stamp=11)
    ingest(client, 5, dict(b=23))
    capture(client, "f2", {"a": 2}, stamp=15)
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE captures SET recorded_at=ended_at")
        db.execute("UPDATE samples SET recorded_at=12 WHERE node='b'")
    publish(client, [source("a"), source("b", independent=True, max_age_s=60)])
    replay = run(client, mode="replay", session_id="session", anchor="a", fill="forward", max_age_s=60)
    assert replay["rows"] == [[11, 1, None], [15, 2, None]]
    assert "缺失" in run(client, capture_id="f2", status="failed")["error"]


@pytest.mark.parametrize("mode", ["all", "disabled"])
def test_repoll_without_source_time_does_not_refresh_evidence_or_duplicate_warmup(client, mode):
    initialize(client, {"a": {"history": {"mode": mode}}})
    now = time.time()
    for stamp in (now - 100, now - 1):
        item = dict(value=3, collected_at=stamp, observation_id="e")
        client.post("/api/samples/batch", json=dict(source_id="lab", samples={"a": item})).raise_for_status()
    assert client.get("/api/tree").json()["latest"]["a"]["collected_at"] == now - 1
    publish(client, [source("a", max_age_s=10)], key="strict")
    assert "时效" in run(client, "strict", status="failed")["error"]
    publish(client, [source("a")], key="read")
    assert run(client, "read")["trace"]["inputs"]["a"]["collected_at"] == now - 100
    publish(client, [source("a"), step("w", "window", {"x": "a"}, size=2, method="mean")])
    assert "缺失" in run(client, status="failed")["error"]


@pytest.mark.parametrize("valid,reason", [(False, "无效"), (True, "时效")])
def test_late_attachment_restores_original_frame_before_and_after_restart(tmp_path, valid, reason):
    path = tmp_path / "late.db"
    now = time.time()
    reading = dict(collected_at=now - 1, value=20, observation_id="stable")
    with app(path) as client:
        initialize(client)
        session(client)
        client.post("/api/samples/batch", json=dict(source_id="lab", samples=dict(a=reading))).raise_for_status()
        body = dict(capture_id="old", session_id="session", source_id="lab", kind="fast", context=dict(valid=valid),
                    started_at=now - 100, ended_at=now - 100, samples=dict(a=dict(reading, collected_at=now - 100)))
        client.post("/api/captures", json=body).raise_for_status()
        publish(client, [source("a", max_age_s=30), step("save", "write", {"x": "a"}, node_id="out")])
        latest = client.get("/api/tree").json()["latest"]["a"]
        assert latest["collected_at"] == now - 1 and latest["capture_id"] == "old"
        assert reason in run(client, status="failed")["error"]
    with app(path) as client:
        assert client.get("/api/tree").json()["latest"]["a"] == latest
        assert reason in run(client, status="failed")["error"]
        assert "out" not in client.get("/api/tree").json()["latest"]


def test_identity_appended_to_archive_stops_being_independent_only_after_that_commit(client):
    initialize(client)
    session(client)
    reading = dict(source_at=40, collected_at=40, value=20, observation_id="stable")
    client.post("/api/samples/batch", json=dict(source_id="lab", samples=dict(b=reading))).raise_for_status()
    capture(client, "before", dict(a=6), stamp=44)
    body = dict(capture_id="linked", session_id="session", source_id="lab", kind="slow", started_at=45,
                ended_at=45, samples=dict(b=dict(reading, collected_at=45)))
    client.post("/api/captures", json=body).raise_for_status()
    capture(client, "after", dict(a=4), stamp=49)
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE captures SET recorded_at=ended_at")
        db.execute("UPDATE samples SET recorded_at=timeline_at")
    publish(client, [source("a", capture_kind="fast"), source("b", independent=True, max_age_s=30)])
    assert run(client, capture_id="before")["rows"] == [[44, 6, 20]]
    assert "缺失" in run(client, capture_id="after", status="failed")["error"]
    opts = dict(session_id="session", anchor="a", fill="forward", max_age_s=30)
    assert run(client, mode="replay", **opts)["rows"] == [[44, 6, 20], [49, 4, None]]
    assert run(client, mode="history", **opts)["rows"] == [[44, 6, None], [49, 4, None]]
    publish(client, [source("b")], key="original")
    result = run(client, "original", mode="history", start=39, end=50)
    assert result["rows"] == [[40, 20]]
    ref = result["trace"]["evidence"][0]["inputs"]["b"]
    assert ref["sample_seq"] == 1 and ref["capture_id"] == "linked" and ref["session_id"] == "session"


def test_refreshing_poll_time_does_not_rewrite_capture_membership_or_age(client):
    initialize(client)
    session(client)
    measurement = dict(value=20, observation_id="stable", collected_at=10)
    body = dict(capture_id="original", session_id="session", source_id="lab", kind="fast", started_at=10,
                ended_at=10, samples=dict(a=measurement))
    client.post("/api/captures", json=body).raise_for_status()
    client.post("/api/samples/batch", json=dict(source_id="lab", samples=dict(
        a=dict(measurement, collected_at=100)))).raise_for_status()
    publish(client, [source("a")])
    latest = run(client)["trace"]["inputs"]["a"]
    assert latest["capture_id"] == "original" and latest["collected_at"] == 10


@pytest.mark.parametrize("session_scope", [False, True])
@pytest.mark.parametrize("quality", ["good", "bad"])
@pytest.mark.parametrize("rollback", [False, True])
def test_replay_keeps_all_visible_tied_members_and_excludes_later_commits(client, session_scope, quality, rollback):
    initialize(client)
    session(client)
    ingest(client, 40, dict(b=1))
    ingest(client, 41, dict(b=3))
    capture(client, "f1", dict(a=4), stamp=44)
    ingest(client, 43, dict(b=50 if quality == "good" else None), quality=quality)
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE captures SET recorded_at=44")
        db.execute("UPDATE samples SET recorded_at=44")
        if rollback:
            db.execute("UPDATE samples SET recorded_at=43.5 WHERE timeline_at=43")
    # 把基准列放在最后，证据不能依赖画布节点的排列。
    publish(client, [source("b", aggregation="mean", independent=True, max_age_s=8), source("a")])
    opts = dict(session_id="session") if session_scope else dict(start=39, end=45)
    result = run(client, mode="replay", anchor="a", **opts)
    assert result["rows"] == [[44, 2, 4]]
    refs = result["trace"]["evidence"][0]["inputs"]["b"]["observations"]
    assert [r["sample_seq"] for r in refs] == [1, 2]


@pytest.mark.parametrize("late_bad", [False, True])
def test_first_frame_prefetch_uses_event_order_and_respects_rollback(client, late_bad):
    initialize(client)
    session(client)
    ingest(client, 9, dict(b=20))
    if not late_bad:
        ingest(client, 9.5, dict(b=22))
    capture(client, "f1", dict(a=1), stamp=10)
    if late_bad:
        ingest(client, 9.5, dict(b=None), quality="bad")
    capture(client, "f2", dict(a=2), stamp=11)
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE captures SET recorded_at=ended_at")
        db.execute("UPDATE samples SET recorded_at=CASE WHEN timeline_at=9 THEN 9.99 ELSE 9.95 END WHERE node='b'")
    publish(client, [source("a"), source("b", independent=True, max_age_s=5)])
    opts = dict(mode="replay", session_id="session", anchor="a", fill="forward", max_age_s=5)
    result = run(client, **opts)
    assert result["rows"] == [[10, 1, 20 if late_bad else 22], [11, 2, None if late_bad else 22]]
    assert run(client, capture_id="f1")["rows"] == result["rows"][:1]


@pytest.mark.parametrize("mode", ["history", "replay"])
@pytest.mark.parametrize("reason", ["quality", "expired"])
def test_excluded_anchor_clears_windows_even_without_an_output_row(client, mode, reason):
    initialize(client)
    session(client)
    capture(client, "first", {"a": 10}, stamp=10)
    if reason == "expired":
        _timed_frame(client, "excluded", 11, 6, a=20)
    else:
        body = dict(capture_id="excluded", session_id="session", source_id="lab", kind="fast",
                    started_at=11, ended_at=11, samples=dict(a=dict(value=None, quality="bad", collected_at=11)))
        client.post("/api/captures", json=body).raise_for_status()
    capture(client, "third", {"a": 30}, stamp=12)
    capture(client, "fourth", {"a": 50}, stamp=13)
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE captures SET recorded_at=ended_at")
    publish(client, [source("a", capture_kind="fast", max_age_s=1),
                     step("avg", "window", {"x": "a"}, method="mean", size=2)])
    result = run(client, mode=mode, session_id="session", anchor="a")
    assert result["rows"] == [[10, None], [12, None], [13, 40]]


@pytest.mark.parametrize("late", [False, True])
def test_unrelated_slow_failure_does_not_reset_an_anchored_fast_window(client, late):
    initialize(client)
    session(client)
    capture(client, "slow", dict(b=1), stamp=8, kind="slow")
    capture(client, "first", dict(a=10), stamp=10)
    if not late:
        capture(client, "bad", dict(b=9), stamp=11, kind="slow", valid=False)
    capture(client, "next", dict(a=30), stamp=12)
    if late:
        capture(client, "bad", dict(b=9), stamp=11, kind="slow", valid=False)
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE captures SET recorded_at=ended_at")
        if late:
            db.execute("UPDATE captures SET recorded_at=12 WHERE capture_id='bad'")
    publish(client, [source("a", capture_kind="fast"), source("b", capture_kind="slow"),
                     step("avg", "window", {"x": "a"}, method="mean", size=2)])
    opts = dict(mode="replay", session_id="session", anchor="a", fill="forward", max_age_s=30)
    assert run(client, **opts)["rows"] == [[10, 1, None], [12, 1 if late else None, 20]]


def test_live_warmup_uses_one_last_sample_per_distinct_time(client):
    initialize(client)
    for stamp, value in ((10, 1), (11, 2), (11, 8), (12, 12)):
        ingest(client, stamp, {"a": value})
    publish(client, [source("a"), step("w", "window", {"x": "a"}, method="mean", size=3)])
    live = run(client)
    assert live["rows"][0][-1] == 7
    assert [row["a"]["sample_seq"] for row in live["trace"]["warmup"]["w"]] == [1, 3]
    assert run(client, mode="history", start=10, end=13, missing="drop")["rows"] == [[12, 7]]


def test_live_warmup_rejects_future_measurement_inside_an_earlier_capture(client):
    initialize(client)
    session(client)
    _timed_frame(client, "f1", 10, 90, a=1000)
    capture(client, "f2", dict(a=20), stamp=11)
    publish(client, [source("a"), step("w", "window", {"x": "a"}, method="mean", size=2)])
    assert "缺失" in run(client, capture_id="f2", status="failed")["error"]
    history = run(client, mode="history", session_id="session")
    assert all(row[1] is None for row in history["rows"])


@pytest.mark.parametrize("aligned", [False, True])
def test_explicit_same_capture_rejects_mixed_training_inputs_but_default_aggregates(client, aligned):
    initialize(client)
    session(client)
    capture(client, "p1", {"b": 10} if aligned else {"a": 11, "b": 10}, stamp=10)
    capture(client, "p2", {"a": 22}, stamp=10)
    for strict in (False, True):
        params = dict(capture_kind="fast", same_capture=strict)
        key = "strict" if strict else "ordinary"
        publish(client, [source("a", **params), source("b", role="label", **params),
                         step("table", "dataset", dict(x="a", y="b"), name="时间对齐")], key=key)
        opts = dict(mode="history", session_id="session", anchor="a" if aligned else None)
        if strict:
            assert "同一采集批次" in run(client, key, status="failed", **opts)["error"]
        else:
            assert run(client, key, **opts)["rows"] == [[10, 22, 10]]


def test_same_capture_latest_checks_only_declared_kind(client):
    initialize(client, {"a": {}, "b": {}, "z": {}})
    session(client)
    capture(client, "slow", dict(z=0), stamp=8, kind="slow")
    capture(client, "p1", dict(a=1, b=10), stamp=10)
    capture(client, "p2", dict(a=22), stamp=68)
    publish(client, [source("a", capture_kind="fast", same_capture=True),
                     source("b", capture_kind="fast", same_capture=True),
                     source("z", capture_kind="slow", same_capture=True)])
    assert "同一采集批次" in run(client, status="failed")["error"]
    capture(client, "p3", dict(a=3, b=4), stamp=70)
    assert run(client)["rows"][0][1:] == [3, 4, 0]


@pytest.mark.parametrize("first,second", [("session", None), (None, "session")])
def test_known_and_unassigned_sessions_do_not_share_carry_or_window(client, first, second):
    initialize(client)
    session(client)
    capture(client, "p1", dict(a=1, b=10), stamp=10, session_id=first)
    capture(client, "p2", dict(a=33), stamp=11, session_id=second)
    publish(client, [source("a", capture_kind="fast"), source("b", capture_kind="fast"),
                     step("w", "window", {"x": "a"}, method="mean", size=2)])
    opts = dict(mode="history", start=10, end=12, fill="forward", max_age_s=60)
    assert run(client, **opts)["rows"] == [[10, 10, None], [11, None, None]]
    assert "多个实验会话" in run(client, step_s=2, status="failed", **opts)["error"]


@pytest.mark.parametrize("quality,scope", [("good", None), ("bad", None), ("good", "session")])
def test_implicit_live_warmup_sees_ordinary_readings_between_frames(client, quality, scope):
    initialize(client)
    session(client)
    capture(client, "start", dict(a=1), stamp=10, session_id=scope)
    ingest(client, 11, dict(a=200 if quality == "good" else None), quality=quality)
    capture(client, "end", dict(a=3), stamp=12, session_id=scope)
    publish(client, [source("a"), step("avg", "window", dict(x="a"), size=2, method="mean")])
    historical = run(client, mode="history", start=9, end=13)["rows"][-1][-1]
    if scope or quality != "good":
        assert historical is None
        assert "缺失" in run(client, status="failed")["error"]
    else:
        assert run(client)["rows"][0][-1] == historical == 101.5
    assert run(client, capture_id="end")["rows"][0][-1] == 2


def test_implicit_live_warmup_cannot_jump_over_an_unassigned_capture(client):
    initialize(client)
    session(client)
    capture(client, "s1", dict(a=1), stamp=10)
    capture(client, "no-session", dict(a=100), stamp=11, session_id=None)
    capture(client, "s2", dict(a=3), stamp=12)
    publish(client, [source("a"), step("avg", "window", dict(x="a"), size=2, method="mean")])
    assert "缺失" in run(client, status="failed")["error"]
    assert run(client, session_id="session")["rows"][0][-1] == 2


def test_anchor_must_be_timely_even_when_only_other_signal_is_exported(client):
    initialize(client)
    session(client)
    _timed_frame(client, "stale", 10, 1, a=4)
    capture(client, "at10", dict(b=99), stamp=10)
    publish(client, [source("a", max_age_s=2), source("b"),
                     step("table", "dataset", dict(value="b"), name="锚点")])
    opts = dict(mode="history", session_id="session", anchor="a")
    assert "基准测点" in run(client, status="failed", **opts)["error"]
    capture(client, "ok", dict(a=3, b=50), stamp=11)
    result = run(client, **opts)
    assert result["rows"] == [[11, 50]]
    assert result["quality"]["a"]["invalid"] == 1 and result["quality"]["b"]["total"] == 1


@pytest.mark.parametrize("count", [49, 50, 51])
def test_preview_stops_before_mutating_the_next_input_statistics(client, count):
    initialize(client)
    service = client.app.state.service
    for i in range(count):
        service.ingest("lab", {"a": LatestValue(value=i, collected_at=i)})
    nodes = [source("a"), step("w", "window", {"x": "a"}, method="mean", size=1)]
    options = dict(mode="history", start=0, end=100)
    result = client.post("/api/pipelines/preview", json=dict(pipeline=draft(nodes), options=options)).json()
    assert len(result["rows"]) == min(count, 50)
    assert {stat["total"] for stat in result["quality"].values()} == {min(count, 50)}


def test_dropped_warmup_rows_remain_in_window_evidence_and_readonly_replay(client):
    initialize(client)
    for stamp, v in enumerate([100, 2, 3], 1):
        ingest(client, stamp, dict(a=v))
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE samples SET recorded_at=timeline_at")
    publish(client, [source("a"), step("w", "window", {"x": "a"}, method="mean", size=3),
                     step("table", "dataset", dict(mean="w"), name="窗口")])
    opts = dict(start=1, end=4, missing="drop")
    replay = run(client, mode="replay", **opts)
    assert replay["rows"] == [[3, 35]]
    assert [row["dropped"] for row in replay["trace"]["evidence"]] == [True, True, False]
    result = run(client, mode="history", **opts)
    uri = f"/api/datasets/{result['dataset_id']}/download?format=zip"
    with ZipFile(io.BytesIO(client.get(uri).content)) as bundle:
        evidence = [json.loads(line) for line in bundle.read("evidence.jsonl").splitlines()]
        row = json.loads(bundle.read("lineage.jsonl"))
        assert row["evidence_index"] == 3
        assert row["windows"]["w"]["count"] == 3
        assert [r["inputs"]["a"]["sample_seq"] for r in evidence] == [1, 2, 3]
        assert "evidence.jsonl" in json.loads(bundle.read("manifest.json"))["files"]
