"""只在测试创建的子进程里模拟突然退出，让 SQLite 自行恢复，覆盖异常捕获到不了的边界。"""

import multiprocessing
import os

import pytest

from scripts.check_archive import inspect_archive
from twin_app.application.datasets import DatasetWriter
from twin_app.application.service import TwinService
from twin_app.persistence.archive import ArchiveStore

from .helpers import app, capture, ingest, initialize, publish, run, session, source, step

_EXIT = 69


def _interrupt_child(path, stage):
    def stop(*_):
        os._exit(_EXIT)

    def after_publish(method):
        def publish_and_stop(*args, **kwargs):
            method(*args, **kwargs)
            stop()

        return publish_and_stop

    with app(path, simulate=stop) as http:
        if stage == "array":
            initialize(http, {"a": {}, "out": dict(source_id="pipeline", value_type="array",
                                                    data_spec=dict(shape=[1], dtype="float64", dimensions=["time"]))})
            ingest(http, 10, {"a": 1})
            publish(http, [source("a"), step("w", "window", {"x": "a"}, size=1, method="stack"),
                           step("save", "write", {"x": "w"}, node_id="out")])
            ArchiveStore._publish_file = after_publish(ArchiveStore._publish_file)
            run(http)
        elif stage == "action":
            initialize(http)
            session(http)
            capture(http, "first", {"a": 2})
            publish(http, [source("a"), step("act", "action", {"v": "a"}, operation="demo")])
            action = run(http, capture_id="first")["actions"][0]
            http.post(f"/api/actions/{action['id']}/confirm")
        else:
            initialize(http)
            ingest(http, 10, {"a": 1})
            publish(http, [source("a"), step("csv", "dataset", {"v": "a"}, name="表")])
            if stage == "dataset":
                DatasetWriter.publish = after_publish(DatasetWriter.publish)
            else:
                store = TwinService.store_run

                def after_commit(service, summary, *args, **kwargs):
                    store(service, summary, *args, **kwargs)
                    if summary["status"] == "succeeded":
                        stop()

                TwinService.store_run = after_commit
            run(http, mode="history", start=10, end=11)
    raise AssertionError("未经过预定的中断位置")


@pytest.mark.parametrize("stage,remnants", [("array", 1), ("dataset", 3), ("committed", 1), ("action", 0)])
def test_reopen_after_abrupt_process_exit(tmp_path, stage, remnants):
    path = tmp_path / "crash.db"
    child = multiprocessing.get_context("spawn").Process(target=_interrupt_child, args=(path, stage))
    child.start()
    child.join(30)
    if child.is_alive():
        child.terminate()
        child.join()
        pytest.fail("测试子进程未按预期中断")
    assert child.exitcode == _EXIT
    child.close()

    callbacks = []
    with app(path, simulate=lambda *args: callbacks.append(args)) as http:
        [item] = http.get("/api/runs").raise_for_status().json()["items"]
        result = http.get("/api/runs/" + item["id"]).raise_for_status().json()
        assert result["status"] == ("succeeded" if stage in ("committed", "action") else "interrupted")
        assert "out" not in http.get("/api/tree").json()["latest"]
        assert http.get("/api/datasets").json()["total"] == int(stage == "committed")
        if stage == "committed":
            assert http.get(f"/api/datasets/{result['dataset_id']}/download?format=zip").is_success
        else:
            assert result["dataset_id"] is None
        if stage == "action":
            [action] = result["actions"]
            assert action["status"] == "unknown"
            assert http.post(f"/api/actions/{action['id']}/confirm").status_code == 409
    assert not callbacks
    # 诊断文件残留，不能把它们当作已登记的产物，也不擅自覆盖或删除。
    resources, datasets, issues = inspect_archive(path)
    assert (resources, datasets) == (0, int(stage == "committed"))
    assert len(issues) == remnants and all("未登记" in issue for issue in issues)
