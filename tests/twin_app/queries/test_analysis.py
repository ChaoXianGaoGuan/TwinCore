import json

import pytest

TRENDS = "/api/history/trends"
RECORDS = "/api/history/records"


def seed(db, key, times, source="manual"):
    with db:
        db.executemany("INSERT INTO samples(node,body,late) VALUES(?,?,?)", (
            (key, json.dumps(dict(source_id=source, collected_at=t, quality="bad" if i == 1 else "good",
                                  value=10002-i)), int(i == 0))
            for i, t in enumerate(times)))


def test_budget_and_full_extrema(client):
    db = client.app.state.service.store.db
    seed(db, "p", range(10001))
    seed(db, "q", [1, 2, 3])
    req = dict(node_ids=["p", "q"], start=0, end=10001)
    result = client.post(TRENDS, json=req).json()
    assert result["p"]["over_limit"] and not result["p"]["items"]
    assert result["p"]["stats"] == dict(total=10001, good=10000, abnormal=1,
        min=dict(value=2, at=10000), max=dict(value=10002, at=0))
    assert len(result["q"]["items"]) == 3
    exact = client.post(TRENDS, json=req | dict(end=10000)).json()["p"]
    assert len(exact["items"]) == 10000 and not exact["over_limit"]
    assert exact["items"][0]["late"]
    assert client.post(TRENDS, json=req | dict(end=0)).status_code == 422
    assert client.post(TRENDS, json=req | dict(node_ids=["p"]*7)).status_code == 422


def test_stable_pages(client):
    db = client.app.state.service.store.db
    seed(db, "p", [2, 2, 2, 4, 5])
    req = dict(node_id="p", start=1, end=5, limit=2)
    first = client.post(RECORDS, json=req).json()
    assert [r["value"] for r in first["items"]] == [9999, 10000]
    seed(db, "p", [1, 2])
    req.update(cursor=first["next_cursor"])
    last = client.post(RECORDS, json=req).json()
    assert [r["value"] for r in last["items"]] == [10001, 10002]
    assert last["next_cursor"] is None
    assert client.post(RECORDS, json=req | dict(start=0)).status_code == 422
    assert client.post(RECORDS, json=req | dict(cursor="invalid")).status_code == 422


def test_deep_page_keeps_the_last_timestamp_and_rejects_an_unrelated_cursor(client):
    db = client.app.state.service.store.db
    seed(db, "p", [1, 2, 2, 2, 3, *range(4, 3004)])
    seed(db, "q", [1])
    upper = db.execute("SELECT max(seq) FROM samples").fetchone()[0]
    filters = ["p", 1, 4000]
    req = dict(node_id="p", start=1, end=4000, limit=3)
    seed(db, "p", [1.5])
    cursor = json.dumps([upper, 4, filters])
    page = client.post(RECORDS, json=req | dict(cursor=cursor)).raise_for_status().json()
    assert [item["value"] for item in page["items"]] == [10000, 10001, 10002]
    assert page["next_cursor"] is None
    wrong_node = json.dumps([upper, upper, filters])
    assert client.post(RECORDS, json=req | dict(cursor=wrong_node)).status_code == 422


@pytest.mark.parametrize("mode", ["all", "interval", "on_change", "disabled"])
def test_source_overlap_and_policy(client, mode):
    db = client.app.state.service.store.db
    seed(db, "p", [1, 2, 3, 4, 5, 6, 20, 21], "lab")
    with db:
        db.execute("INSERT INTO signal_configs VALUES('p',?)", (json.dumps(
            dict(source_id="lab", history=dict(mode=mode, interval_seconds=1 if mode == "interval" else None))),))
        db.execute("INSERT INTO incidents(topic,created,recovered_at,active) VALUES('source/lab',-2,1,0)")
        db.execute("INSERT INTO incidents(topic,created) VALUES('source/lab',21.5)")
    def gaps():
        return client.post(TRENDS, json=dict(node_ids=["p"], start=0, end=22)).json()["p"]["gaps"]
    expected = [dict(start=0, end=1, kind="source"), dict(start=21.5, end=22, kind="source")]
    if mode in ("all", "interval"):
        expected.insert(1, dict(start=6, end=20, kind="suspected"))
    assert gaps() == expected
    with db:
        db.execute("DELETE FROM signal_configs")
    assert len(gaps()) == 2


def test_boolean_and_invalid_are_not_extrema(client):
    db = client.app.state.service.store.db
    with db:
        for v, quality in [(True, "good"), (70, "stale"), (False, "good")]:
            db.execute("INSERT INTO samples(node,body) VALUES('b',?)", (json.dumps(
                dict(source_id="manual", collected_at=1, quality=quality, value=v)),))
    stats = client.post(TRENDS, json=dict(node_ids=["b"], start=1, end=2)).json()["b"]["stats"]
    assert stats == dict(total=3, good=2, abnormal=1, min=None, max=None)
