"""停机检查只读本地副本，不打开服务，不修复、不删除文件。"""

from contextlib import closing
from hashlib import sha256
import json
import sqlite3
from zipfile import ZipFile

import pytest

from scripts.check_archive import inspect_archive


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
