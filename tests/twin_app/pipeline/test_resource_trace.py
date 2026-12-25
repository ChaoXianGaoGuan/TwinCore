"""资源检索限定在停机副本。直接引用、同批和同字节都不能互相替代。"""

import base64
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from zipfile import ZipFile

import pytest

from scripts import archive_references
from scripts.archive_references import ResourceTrace
from scripts.check_archive import inspect_archive, main
from .helpers import app, capture, ingest, initialize, publish, run, session, source, step

PIXELS = bytes(range(8))
UID = sha256(PIXELS).hexdigest()


def _image(data=PIXELS, dtype="uint16", shape=(2, 2)):
    return dict(dtype=dtype, shape=shape, data_b64=base64.b64encode(data).decode())


def _record(path):
    spec = dict(value_type="array", data_spec=dict(dtype="uint16", shape=[2, 2]))
    with app(path) as http:
        initialize(http, {"image": spec, "out": dict(**spec, source_id="pipeline", history={"mode": "disabled"}),
                          "aux": dict(value_type="array", data_spec=dict(dtype="uint8", shape=[8])),
                          "pd": {}})
        session(http)
        for i, data in enumerate((PIXELS, PIXELS, bytes(range(1, 9)))):
            capture(http, f"shot{i}", dict(image=_image(data), aux=_image(data, "uint8", [8]), pd=i), stamp=i+2)
        src = source("img", "image", capture_kind="fast")
        publish(http, [src, step("save", "write", dict(x="img"), node_id="out")], "copy")
        run(http, "copy", capture_id="shot1")
        window = [src, step("peak", "stats", dict(x="img"), method="max"),
                  step("smooth", "window", dict(x="peak"), method="mean", size=2)]
        publish(http, [*window, step("see", "preview", dict(x="smooth"))], "smooth")
        run(http, "smooth", capture_id="shot2")
        run(http, "smooth", mode="history", session_id="session")
        publish(http, [*window, step("table", "dataset", dict(x="smooth"), name="仅标量")], "scalar")
        historic = run(http, "scalar", mode="history", session_id="session", missing="drop")
        publish(http, [src, source("extra", "aux", capture_kind="fast"),
                       step("table", "dataset", dict(pic="img", vector="extra"), name="含原始数组")], "images")
        archived = run(http, "images", mode="history", session_id="session")
        publish(http, [source("pd"), step("show", "preview", dict(x="pd"))], "control")
        run(http, "control", capture_id="shot1")
        return archived["dataset_id"], historic["dataset_id"]


def _files(root):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def test_reference_roles_include_scalar_exports_and_distinguish_equal_npy_payloads(tmp_path, monkeypatch, capsys):
    path = tmp_path / "实验.db"
    images, scalar = _record(path)
    before = _files(tmp_path)
    trace = ResourceTrace(UID)
    assert inspect_archive(path, trace=trace, check_identities=True) == (2, 2, [])
    # 同一资源用两种规格保存，两个批次各含两个成员。只读同批 PD 的运行没有引用原图。
    assert trace.counts == {"samples": 4, "capture_samples": 4, "inputs": 1, "warmup": 1,
                            "published": 1, "evidence": 1, "datasets": 2, "lineage.jsonl": 3,
                            "evidence.jsonl": 2, "copies": 2}
    assert trace.examples["published"] == trace.examples["inputs"]
    assert set(trace.examples["datasets"]) == {images, scalar}
    assert set(trace.examples["lineage.jsonl"]) == {f"{scalar}#1", f"{images}#1", f"{images}#2"}
    assert trace.examples["evidence.jsonl"] == [f"{scalar}#1", f"{scalar}#2"]
    assert all(name.startswith(f"{images}/arrays/") and UID not in name for name in trace.examples["copies"])
    monkeypatch.setattr(sys, "argv", ["check_archive", str(path), "--trace-resource", f"{trace.number}.bin"])
    assert main() == 0
    result = capsys.readouterr().out
    assert UID in result and "shot0" in result and "直接引用的数据集 2" in result
    assert "含原始数组" not in result and "不能作为删除依据" in result
    assert _files(tmp_path) == before


def _inactive(path):
    with app(path) as http:
        initialize(http, {"img": dict(value_type="array", data_spec=dict(dtype="uint16", shape=[2, 2]),
                                      history={"mode": "disabled"})})
        ingest(http, 1, dict(img=_image()))


def test_unrecorded_image_and_incidental_ids_are_not_direct_references(tmp_path):
    path = tmp_path / "hidden.db"
    _inactive(path)
    with closing(sqlite3.connect(path)) as db, db:
        detail = dict(trace=dict(session_context=dict(resource_id=UID), inputs=dict(x={"capture_id": UID})))
        db.execute("INSERT INTO flow_runs VALUES('nonstandard','x','succeeded',1,'{}',?)", (json.dumps(detail),))
    trace = ResourceTrace(UID)
    assert inspect_archive(path, trace=trace) == (1, 0, [])
    assert not trace.counts
    assert "不能作为删除依据" in list(trace.describe(False))[-1]


def test_trace_counts_old_members_and_recovered_alarms_without_printing_values(tmp_path):
    path = tmp_path / "legacy.db"
    _inactive(path)
    sample = json.dumps(dict(value=dict(resource_id=UID), observation_id="do-not-print"))
    old = {"observations": [dict(resource_id=UID)] * 2}
    detail = dict(trace=dict(inputs=dict(camera=old)))
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany("INSERT INTO incident_samples VALUES(?,?)", [(i, sample) for i in range(1, 26)])
        db.execute("INSERT INTO flow_runs VALUES('private','x','failed',1,'{}',?)", (json.dumps(detail),))
    trace = ResourceTrace(UID)
    messages = []
    assert inspect_archive(path, trace=trace, report=messages.append) == (1, 0, [])
    assert trace.counts == {"incident_samples": 25, "inputs": 1}
    assert len(trace.examples["incident_samples"]) == 20
    assert "do-not-print" not in str(messages) and "private" not in str(messages)


def test_missing_file_or_index_cannot_turn_into_a_clean_result(tmp_path):
    path = tmp_path / "missing.db"
    _inactive(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO incident_samples VALUES(1,?)", (json.dumps(dict(value=dict(resource_id=UID))),))
    trace = ResourceTrace("1.bin")
    Path(f"{path}.objects/1.bin").unlink()
    messages = []
    assert inspect_archive(path, trace=trace, report=messages.append)[2]
    assert trace.counts["incident_samples"] == 1 and "不完整" in str(messages)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM observation_resources")
    with pytest.raises(ValueError, match="文件序号"):
        inspect_archive(path, trace=trace)
    trace = ResourceTrace(UID)
    assert inspect_archive(path, trace=trace)[2]
    assert trace.counts["incident_samples"] == 1


def test_zip_requires_digest_check_and_bounded_trace_reads(tmp_path, monkeypatch):
    path = tmp_path / "data.db"
    images, scalar = _record(path)
    trace = ResourceTrace(UID)
    with monkeypatch.context() as ctx:
        ctx.setattr(archive_references, "_MAX_LINE", 20)
        assert len(inspect_archive(path, trace=trace)[2]) == 2
        assert not trace.counts["datasets"]
        assert inspect_archive(path)[2] == []
    archive = Path(f"{path}.datasets/{images}.zip")
    with ZipFile(archive) as bundle:
        name = next(name for name in bundle.namelist() if name.endswith(".npy"))
        data = archive.read_bytes()
        offset = data.index(bundle.read(name))
    archive.write_bytes(data[:offset] + b"Z" + data[offset + 1:])
    assert len(inspect_archive(path, trace=trace)[2]) == 1
    assert trace.examples["datasets"] == [scalar] and trace.counts["copies"] == 0
    assert trace.counts["samples"] == 4


def test_file_name_never_interpreted_as_a_path(tmp_path):
    path = tmp_path / "closed.db"
    _inactive(path)
    for candidate in ("../1.bin", "0.bin", "18446744073709551615.bin", "bad", "2.BIN", "f" * 63):
        with pytest.raises(ValueError, match="资源 ID"):
            inspect_archive(path, trace=ResourceTrace(candidate))


def test_illegal_db_text_is_not_printed_by_cli(tmp_path, monkeypatch, capsys):
    path = tmp_path / "text.db"
    _inactive(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""INSERT INTO flow_datasets VALUES(?,'{}',CAST(CAST('private_context' AS BLOB)||x'80' AS TEXT))""",
                   ("ds_" + "a" * 32,))
    monkeypatch.setattr(sys, "argv", ["check_archive", str(path), "--trace-resource", "1.bin"])
    with pytest.raises(SystemExit) as stop:
        main()
    result = capsys.readouterr()
    assert stop.value.code == 2 and "核对未完成" in result.err
    assert "private_context" not in result.err and not result.out


def test_illegal_index_keys_do_not_expose_text(tmp_path):
    path = tmp_path / "keys.db"
    _inactive(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE observation_resources SET resource_id='private_source'")
        db.execute("INSERT INTO flow_datasets VALUES('private_context','{}','{}')")
    count, exports, issues = inspect_archive(path)
    assert count == exports == 1 and len(issues) == 2
    assert "private" not in str(issues) and "1.bin" in str(issues) and "flow_datasets.rowid=1" in str(issues)


def test_corrupt_compressed_member_does_not_hide_other_datasets(tmp_path):
    path = tmp_path / "bundle.db"
    images, scalar = _record(path)
    archive = Path(f"{path}.datasets/{scalar}.zip")
    data = bytearray(archive.read_bytes())
    # 中央目录中原为未压缩的 CSV 被误标为 DEFLATE。包长度与清单都未改变。
    record = data.index(b"PK\x01\x02")
    data[record + 10] = 8
    archive.write_bytes(data)
    trace = ResourceTrace(UID)
    _, total, issues = inspect_archive(path, trace=trace)
    assert total == 2 and len(issues) == 1 and scalar in issues[0]
    assert trace.examples["datasets"] == [images] and trace.counts["copies"] == 2
