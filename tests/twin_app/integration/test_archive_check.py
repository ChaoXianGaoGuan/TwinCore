"""停机检查只读本地副本，不打开服务，不修复、不删除文件。"""

from contextlib import closing
from hashlib import sha256
import json
import sqlite3
import sys
from zipfile import ZipFile

import pytest

from scripts.check_archive import inspect_archive, main


@pytest.fixture
def copy(tmp_path_factory):
    base = tmp_path_factory.mktemp("chk")
    db = base / "a.db"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executescript("""
            CREATE TABLE observation_resources(object_no INTEGER PRIMARY KEY,resource_id TEXT,nbytes INTEGER);
            CREATE TABLE flow_datasets(id TEXT PRIMARY KEY,summary TEXT,detail TEXT);
        """)
        conn.execute("INSERT INTO observation_resources VALUES(1,?,3)", (sha256(b"abc").hexdigest(),))
    objects = base / "a.db.objects"
    objects.mkdir()
    (objects / "1.bin").write_bytes(b"abc")
    return db


def test_checker_is_read_only_and_treats_stale_files_as_evidence(copy):
    assert inspect_archive(copy) == (1, 0, [])
    objects = copy.parent / "a.db.objects"
    (objects / "1.bin").write_bytes(b"def")
    (objects / "2.bin").write_bytes(b"x")
    (objects / "x.part").write_bytes(b"abc")
    files = {p: p.read_bytes() for p in copy.parent.rglob("*") if p.is_file()}
    assert len(inspect_archive(copy)[2]) == 3
    assert files == {p: p.read_bytes() for p in copy.parent.rglob("*") if p.is_file()}
    unknown = copy.parent / "new.db"
    with pytest.raises(ValueError):
        inspect_archive(unknown)
    assert not unknown.exists()
    (copy.parent / "a.db-wal").write_bytes(b"x")
    with pytest.raises(ValueError, match="停机"):
        inspect_archive(copy)


@pytest.mark.parametrize("fault", ["", "legacy", "csv", "array", "index", "lineage", "manifest"])
def test_check_dataset_content_matches_database_and_zip(copy, fault):
    folder = copy.parent / "a.db.datasets"
    folder.mkdir()
    key = "ds_" + "f" * 32
    array = b"NPY"
    member = f"arrays/{sha256(array).hexdigest()}.npy"
    names = {member: array, "data.csv": b"time,img", "lineage.jsonl": b"{}"}
    manifest = dict(dataset_id=key, files={n: sha256(b).hexdigest() for n, b in names.items() if n != member})
    if fault != "legacy":
        index = (member + "\n").encode("ascii")
        manifest.update(array_count=1, array_index_sha256=sha256(index).hexdigest())
    (folder / f"{key}.csv").write_bytes(b"broken" if fault == "csv" else names["data.csv"])
    path = folder / f"{key}.zip"
    with ZipFile(path, "w") as bundle:
        if fault == "array":
            names[member] = b"NpY"
        elif fault == "index":
            names.pop(member)
        elif fault == "lineage":
            names["lineage.jsonl"] = b"[]"
        for name, data in names.items():
            bundle.writestr(name, data)
        bundle.writestr("manifest.json", json.dumps({} if fault == "manifest" else manifest))
    meta = dict(id=key, size_bytes=path.stat().st_size, has_arrays=True)
    with closing(sqlite3.connect(copy)) as conn, conn:
        conn.execute("INSERT INTO flow_datasets VALUES(?,?,?)", (
            key, json.dumps(meta), json.dumps(dict(manifest=manifest))))
    files = {p: p.read_bytes() for p in copy.parent.rglob("*") if p.is_file()}
    count, exports, issues = inspect_archive(copy)
    assert count == exports == 1
    assert bool(issues) == (fault not in ("", "legacy"))
    assert files == {p: p.read_bytes() for p in copy.parent.rglob("*") if p.is_file()}


def _legacy_observations(path, pairs):
    # 旧版允许普通历史与追加入档内容冲突。直接构造留存记录，不通过新版采集入口。
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE samples(seq INTEGER PRIMARY KEY,node TEXT,body TEXT);
            CREATE TABLE capture_samples(capture_id TEXT,node TEXT,body TEXT);
        """)
        for i, (ordinary, archived) in enumerate(pairs, 1):
            base = dict(source_id="privateSource", observation_id=f"privateId{i}", quality="good",
                        collected_at=11, source_at=10, value=3)
            db.execute("INSERT INTO samples(node,body) VALUES(?,?)",
                       ("privateNode", json.dumps(base | ordinary)))
            capture = f"privateCapture{i}"
            member = dict(base, collected_at=12, capture_id=capture) | archived
            db.execute("INSERT INTO capture_samples VALUES(?,?,?)",
                       (capture, "privateNode", json.dumps(member)))


_ARRAY = dict(dtype="uint8", shape=[3], nbytes=3, resource_id=sha256(b"abc").hexdigest())


@pytest.mark.parametrize("ordinary, archived, mismatch", [
    ({}, {"value": 3.0}, False),
    ({"source_at": None}, {"source_at": None}, False),
    ({"value": True}, {"value": True}, False),
    ({"value": _ARRAY}, {"value": _ARRAY}, False),
    ({}, {"value": 999}, True),
    ({}, {"source_at": 11}, True),
    ({"source_at": None}, {}, True),
    ({"value": True}, {"value": 1}, True),
    ({"value": _ARRAY}, {"value": dict(_ARRAY, shape=[1, 3])}, True),
    ({"value": _ARRAY}, {"value": dict(_ARRAY, resource_id="0" * 64)}, True),
])
def test_opt_in_identity_check_matches_ingestion_and_is_read_only(copy, ordinary, archived, mismatch):
    _legacy_observations(copy, [(ordinary, archived)])
    files = {p: p.read_bytes() for p in copy.parent.rglob("*") if p.is_file()}
    assert inspect_archive(copy) == (1, 0, [])
    report = []
    items, datasets, issues = inspect_archive(copy, check_identities=True, report=report.append)
    assert (items, datasets, len(issues)) == (1, 0, int(mismatch))
    assert "匹配 1 对" in report[0]
    if mismatch:
        assert "冲突" in issues[0] and "samples.seq=1" in issues[0] and "capture_samples.rowid=1" in issues[0]
    assert files == {p: p.read_bytes() for p in copy.parent.rglob("*") if p.is_file()}


def test_identity_check_only_joins_retained_good_pairs(copy, capsys, monkeypatch):
    _legacy_observations(copy, [
        ({"value": 1}, {"quality": "stale"}),
        ({"quality": "bad"}, {"value": 5}),
        ({}, {"source_id": "other", "value": 6}),
        ({}, {"observation_id": "another", "value": 7}),
        ({"observation_id": None}, {"observation_id": None, "value": 8}),
        ({}, {"value": 9}),
    ])
    with closing(sqlite3.connect(copy)) as db, db:
        db.execute("UPDATE samples SET node='other' WHERE seq=6")
    monkeypatch.setattr(sys, "argv", ["check_archive", "--check-identities", str(copy)])
    assert main() == 0
    assert "匹配 0 对" in capsys.readouterr().out


def test_identity_check_counts_all_conflicts_and_limits_private_diagnostics(copy, capsys, monkeypatch):
    pairs = [({}, {"collected_at": "privateMalformed"})] + [({}, {"value": "privateValue"})] * 24
    _legacy_observations(copy, pairs)
    monkeypatch.setattr(sys, "argv", ["check_archive", str(copy), "--check-identities"])
    assert main() == 1
    output = capsys.readouterr().out
    assert "匹配 25 对" in output and "25 对异常" in output and "另有 5 对" in output
    assert output.count("samples.seq=") == 20 and "格式无法核对" in output and "private" not in output
    (copy.parent / "a.db-journal").write_bytes(b"journal")
    with pytest.raises(ValueError, match="停机"):
        inspect_archive(copy, check_identities=True)


def test_old_file_only_archive_remains_readable_but_has_no_identity_tables(copy, monkeypatch):
    assert inspect_archive(copy) == (1, 0, [])
    monkeypatch.setattr(sys, "argv", ["check_archive", str(copy), "--check-identities"])
    with pytest.raises(SystemExit) as stop:
        main()
    assert stop.value.code == 2


def test_unreadable_identity_record_never_reports_a_clean_scan(copy, capsys, monkeypatch):
    _legacy_observations(copy, [({}, {})])
    with closing(sqlite3.connect(copy)) as db, db:
        db.execute("UPDATE samples SET body='privateBrokenJSON'")
    monkeypatch.setattr(sys, "argv", ["check_archive", str(copy), "--check-identities"])
    with pytest.raises(SystemExit) as stop:
        main()
    assert stop.value.code == 2
    log = capsys.readouterr()
    assert "核对未完成" in log.err and "private" not in log.err and not log.out
