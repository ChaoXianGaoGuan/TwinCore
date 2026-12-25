"""覆盖快帧、慢环证据、无批次温度和普通标量窗口的因果对齐。"""

import io
import json
from zipfile import ZipFile

import pytest

from .helpers import capture, draft, ingest, initialize, publish, run, session, source, step


def test_fast_slow_independent_and_late_receipt(client):
    initialize(client, {"a": {}, "b": {}, "temp": {}})
    session(client)
    capture(client, "slow1", {"b": 8}, stamp=30, kind="slow")
    ingest(client, 40, {"temp": 20})
    capture(client, "frame1", {"a": 6}, stamp=44)
    # 测量时间在快帧之前，但在快帧之后才收到，不能修改当时的决策依据。
    ingest(client, 43, {"temp": 21})
    capture(client, "frame2", {"a": 4}, stamp=49)
    capture(client, "frame3", {"a": 3}, stamp=55)
    db = client.app.state.service.store.db
    with db:
        # 对同一物理时刻的落库，冻结的历史序号仍能区分哪次提交在先。
        db.execute("UPDATE samples SET recorded_at=100")
        db.execute("UPDATE captures SET recorded_at=100")
    nodes = [source("ccd", "a", capture_kind="fast"), source("rate", "b", capture_kind="slow"),
             source("T", "temp", independent=True, max_age_s=8)]
    publish(client, nodes)
    live = run(client, capture_id="frame1")
    assert live["rows"] == [[44, 6, 8, 20]]
    refs = live["trace"]["inputs"]
    assert refs["T"]["age_s"] == 4 and refs["T"]["capture_id"] is None
    assert refs["rate"]["age_s"] == 14 and refs["rate"]["capture_id"] == "slow1"
    assert "时效" in run(client, capture_id="frame1", max_age_s=3, status="failed")["error"]
    assert "时效" in run(client, capture_id="frame3", status="failed")["error"]
    selected = dict(mode="history", session_id="session", anchor="ccd", fill="forward", max_age_s=20)
    retrospective = run(client, **selected)
    assert retrospective["rows"] == [[44, 6, 8, 21], [49, 4, 8, 21], [55, 3, None, None]]
    assert retrospective["quality"]["T"]["filled"] == 2
    # 将测试库的实际入库时刻放到同一演示时钟，保留后补温度在第 46 秒到达这一事实。
    with db:
        db.execute("UPDATE samples SET recorded_at=CASE WHEN timeline_at=43 THEN 46 ELSE timeline_at END")
        db.execute("UPDATE captures SET recorded_at=ended_at")
    replay = run(client, **(selected | dict(mode="replay")))
    assert replay["rows"] == [[44, 6, 8, 20], [49, 4, 8, 21], [55, 3, None, None]]


def test_session_replay_can_carry_an_independent_reading_into_the_first_frame(client):
    initialize(client, {"a": {}, "temp": {}})
    session(client, start=39)
    ingest(client, 40, {"temp": 20})
    capture(client, "frame1", {"a": 6}, stamp=44)
    ingest(client, 43, {"temp": 21})
    capture(client, "frame2", {"a": 4}, stamp=49)
    db = client.app.state.service.store.db
    with db:
        db.execute("UPDATE samples SET recorded_at=CASE WHEN timeline_at=43 THEN 46 ELSE timeline_at END")
        db.execute("UPDATE captures SET recorded_at=ended_at")
    publish(client, [source("ccd", "a", capture_kind="fast"),
                     source("T", "temp", independent=True, max_age_s=8)])
    opts = dict(mode="replay", session_id="session", anchor="ccd", fill="forward", max_age_s=20)
    result = run(client, **opts)
    assert result["rows"] == [[44, 6, 20], [49, 4, 21]]
    assert result["trace"]["range"][0] == 44
    assert result["quality"]["T"]["filled"] == 2
    # 没有显式选择沿用、显式截断时间、超龄、会话之前的测量都不能补进首行。
    assert run(client, **(opts | dict(fill="none")))["rows"][0][-1] is None
    assert run(client, **opts, start=44, end=50)["rows"][0][-1] is None
    assert run(client, **(opts | dict(max_age_s=3)))["rows"][0][-1] is None
    with db:
        db.execute("UPDATE samples SET body=json_set(body,'$.source_at',38) WHERE timeline_at=40")
    assert run(client, **opts)["rows"][0][-1] is None


def test_group_expiration_is_checked_per_member(client):
    initialize(client)
    ingest(client, 1, {"a": 1000})
    ingest(client, 9.5, {"a": 2})
    publish(client, [source("a", aggregation="mean", max_age_s=1)])
    result = run(client, mode="history", start=0, end=10, step_s=10)
    assert result["rows"] == [[0, 2]]
    assert result["quality"]["a"]["invalid"] == 1


def test_session_mixing_without_explicit_selection_fails(client):
    initialize(client)
    session(client)
    session(client, key="other")
    capture(client, "x", {"a": 1}, stamp=10)
    capture(client, "y", {"b": 2}, stamp=11, session_id="other")
    publish(client, [source("a"), source("b"), step("total", "formula", dict(a="a", b="b"), expression="a+b")])
    assert "不同会话" in run(client, status="failed")["error"]


@pytest.mark.parametrize("replay", [False, True])
@pytest.mark.parametrize("scope", [{}, {"session_id": "s"}, {"kind": "fast"}])
def test_paging_with_tied_timestamps_respects_snapshot_and_interval(client, scope, replay):
    """直接构造跨页同刻记录，验证正反向游标、半开边界与开始时的上界。"""
    flow = client.app.state.reads.flow
    db = client.app.state.service.store.db

    def insert(begin, end):
        times = [(i, 1 if i < 10 else 3 if i >= 1550 else 2) for i in range(begin, end)]
        with db:
            if not scope:
                db.executemany("INSERT INTO samples(node,body,recorded_at) VALUES('k',?,?)", (
                    (json.dumps(dict(quality="good", collected_at=stamp)), stamp) for i, stamp in times
                ))
            else:
                db.executemany("""INSERT INTO captures(capture_id,source_id,kind,session_id,body,
                                   digest,started_at,ended_at,recorded_at)
                                   VALUES(?, 'lab','fast','s','{}','x',?,?,?)""",
                               ((str(i), t, t, t) for i, t in times))
                db.executemany("""INSERT INTO capture_samples(capture_id,node,body,signal)
                                   VALUES(?, 'k','{}','{}')""", ((str(i),) for i, _ in times))

    insert(0, 1520)
    watermark = flow.upper()
    insert(1520, 1600)
    page = flow.series("k", 2, 3, watermark, **scope, replay=replay)
    assert [row["seq"] for row in page] == list(range(11, 1521))
    reverse = flow.series("k", 2, 3, flow.upper(), **scope, replay=replay, recent=1300)
    assert [row["seq"] for row in reverse] == list(range(1550, 250, -1))


@pytest.mark.parametrize("bad", [dict(independent=True), dict(independent=True, max_age_s=3, capture_kind="fast")])
def test_independent_observations_must_be_bounded(client, bad):
    initialize(client)
    assert client.post("/api/pipelines/validate", json=draft([source("a", **bad)])).status_code == 422


def test_anchor_validation_and_session_boundary(client):
    initialize(client)
    session(client)
    session(client, key="other")
    capture(client, "first", {"a": 1, "b": 8}, stamp=10)
    capture(client, "second", {"a": 2}, stamp=11, session_id="other")
    publish(client, [source("a", capture_kind="fast"), source("b", capture_kind="fast")])
    opts = dict(mode="history", start=9, end=12, fill="forward", max_age_s=30)
    result = run(client, anchor="a", **opts)
    assert result["rows"] == [[10, 1, 8], [11, 2, None]]
    assert "多个实验" in run(client, **opts, step_s=3, status="failed")["error"]
    assert "测点" in run(client, **opts, anchor="missing", status="failed")["error"]
    url = "/api/pipelines/example/runs"
    assert client.post(url, json=dict(**opts, step_s=1, anchor="a")).status_code == 422
    assert client.post(url, json=dict(anchor="a")).status_code == 422


def test_invalid_frame_does_not_supply_a_row_or_fill_across_gap(client):
    initialize(client)
    session(client)
    capture(client, "ok", {"a": 2, "b": 4}, stamp=1)
    capture(client, "changing", {"a": 1, "b": 7}, stamp=2, valid=False)
    capture(client, "after", {"a": 3}, stamp=3)
    publish(client, [source("a"), source("b"), step("data", "dataset", dict(a="a", b="b"), name="ok")])
    result = run(client, mode="history", session_id="session", fill="forward", max_age_s=10)
    assert result["rows"] == [[1, 2, 4], [3, 3, None]]
    assert result["trace"]["excluded_invalid_times"] == 1
    assert result["quality"]["a"]["invalid"] == 1


def test_live_window_replays_transform_chain_and_breaks_on_filter(client):
    initialize(client, {"a": {"unit": "mW"}, "b": {"unit": "mW"}})
    for t in range(1, 5):
        ingest(client, t, dict(a=t * 1000, b=t * 100))
    nodes = [
        source("a"), source("b"),
        step("formula", "formula", dict(a="a", b="b"), unit="mW", expression="a-b"),
        step("w", "convert", dict(x="formula"), unit="W"),
        step("range", "filter", dict(x="w"), min=1),
        step("avg", "window", dict(x="range"), size=3, method="mean"),
    ]
    publish(client, nodes)
    live = run(client)
    assert live["rows"][0][1] == pytest.approx(2.7)
    assert len(live["trace"]["warmup"]["avg"]) == 2
    history = run(client, mode="history", start=1, end=5, missing="drop")
    assert history["rows"][0][1] == pytest.approx(live["rows"][0][1])
    ingest(client, 5, dict(a=11, b=10))
    ingest(client, 6, dict(a=2000, b=500))
    assert "缺失" in run(client, status="failed")["error"]
    publish(client, nodes + [step("table", "dataset", dict(W="avg"), name="功率"),
                             step("see", "preview", dict(x="a"))], key="table")
    output = run(client, key="table", mode="history", start=1, end=7, missing="drop")
    assert output["columns"] == ["timestamp", "W"] and output["row_count"] == 1
    with ZipFile(io.BytesIO(client.get("/api/datasets/" + output["dataset_id"] + "/download?format=zip").content)) as z:
        trace = json.loads(z.read("lineage.jsonl"))
        assert trace["windows"]["avg"] == dict(start=2, end=4, count=3)
