"""运行列表使用可重开的运行 ID 翻页。创建时刻不是唯一键。"""

from .helpers import app, initialize, publish, source, step


def _add(http, key, stamp, flow="example"):
    # 固定入队时刻以构造并列和墙钟回拨，避免依赖机器速度。
    summary = dict(id=key, pipeline_id=flow, trigger="manual", version=1, created_at=stamp, status="succeeded")
    http.app.state.service.create_run(summary, {})


def _page(http, expected, **params):
    page = http.get("/api/runs", params={"limit": 2, **params}).raise_for_status().json()
    assert [item["id"] for item in page["items"]] == expected
    return page


def _setup(http):
    initialize(http)
    for name in ("example", "another"):
        publish(http, [source("a"), step("display", "preview", dict(x="a"))], key=name)


def test_cursor_uses_time_and_submission_order_with_insertions_and_restart(tmp_path):
    path = tmp_path / "pages.db"
    with app(path) as http:
        _setup(http)
        for n, stamp in enumerate((10, 11, 10, 12, 12, 12)):
            _add(http, f"run{n}", stamp)
        _add(http, "other", 12, "another")
        assert _page(http, ["other", "run5"])["older"] == "run5"
        filters = dict(pipeline_id="example")
        head = _page(http, ["run5", "run4"], **filters)
        assert head["newer"] is None and head["older"] == "run4"
        _add(http, "arrived", 12)
        mid = _page(http, ["run3", "run1"], before_id=head["older"], **filters)
        assert mid["newer"] == "run3" and mid["older"] == "run1"
    with app(path) as http:
        last = _page(http, ["run2", "run0"], before_id=mid["older"], **filters)
        assert last["older"] is None
        mid = _page(http, ["run3", "run1"], after_id=last["newer"], **filters)
        head = _page(http, ["run5", "run4"], after_id=mid["newer"], **filters)
        latest = _page(http, ["arrived"], after_id=head["newer"], **filters)
        assert latest["newer"] is None and latest["older"] == "arrived"


def test_invalid_cursor_cannot_reset_or_switch_filter_silently(tmp_path):
    with app(tmp_path / "invalid.db") as http:
        _setup(http)
        _add(http, "run1", 10)
        assert _page(http, ["run1"])["older"] is None
        assert _page(http, [], before_id="run1")["newer"] is None
        assert _page(http, [], after_id="run1")["older"] is None
        for params in (dict(before_id="missing"), dict(before_id="run1", after_id="run1"),
                       dict(after_id="run1", pipeline_id="another"), dict(before_id="run1", unknown_only=True)):
            assert http.get("/api/runs", params=params).status_code == 422


def test_list_can_reach_beyond_maximum_page_size(tmp_path):
    with app(tmp_path / "archive.db") as http:
        _setup(http)
        for i in range(501):
            _add(http, f"run{i}", 1)
        http.delete("/api/pipelines/example?version=1").raise_for_status()
        assert len(http.get("/api/runs").json()["items"]) == 50
        assert http.get("/api/runs?limit=501").status_code == 422
        page = _page(http, [f"run{i}" for i in range(500, 0, -1)], limit=500)
        end = _page(http, ["run0"], before_id=page["older"])
        assert end["older"] is None and end["newer"] == "run0"
