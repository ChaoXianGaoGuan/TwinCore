"""隔离混载复测。运行 python -m tests.twin_app.pipeline.workload，不接收数据库地址。"""

import argparse
import ast
import base64
import csv
import io
import json
import shutil
import statistics
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from scripts.check_archive import inspect_archive
from twin_app.domain.signals import LatestValue
from .helpers import app, capture, initialize, publish, session, source, step, wait


def _setup(http, keys):
    initialize(http, {
        "ccd": dict(value_type="array", data_spec=dict(dtype="uint16", shape=[512, 512]),
                    history={"mode": "disabled"}),
        "pulse": {}, "out": dict(source_id="pipeline"),
    })
    tree = http.get("/api/tree").raise_for_status().json()
    entries = [dict(node=dict(node_id=k, name=k, type_id="point"), signal=dict(source_id="lab")) for k in keys]
    rules = [dict(node_id=k, rule_id=k, name=k, operator="gt", threshold=1e6) for k in keys]
    http.post("/api/model/batch", json=dict(model_id=tree["model_id"], revision=tree["structure_revision"],
                                            entries=entries, rules=rules)).raise_for_status()
    session(http)
    publish(http, [source("pulse"), step("save", "write", {"x": "pulse"}, node_id="out")], "live",
            trigger=dict(kind="capture", source_id="lab", capture_kind="fast"))
    http.post("/api/pipelines/live/enabled", json=dict(version=1, enabled=True)).raise_for_status()
    columns = {f"v{i}": k for i, k in enumerate(keys[:6])}
    publish(http, [*(source(k) for k in columns.values()), step("csv", "dataset", columns, name="混载")], "table")
    publish(http, [source(k, capture_kind="fast", same_capture=True) for k in ("ccd", "pulse")] +
            [step("zip", "dataset", dict(ccd="ccd", pulse="pulse"), name="图像")], "images")


def _stats(latencies):
    values = [1000 * x for x in latencies]
    percentiles = statistics.quantiles(values, n=100, method="inclusive") if len(values) > 1 else values * 99
    return dict(n=len(values), p50_ms=round(statistics.median(values), 2),
                p95_ms=round(percentiles[94], 2), p99_ms=round(percentiles[98], 2),
                max_ms=round(max(values), 2))


def _export(http, flow, **options):
    url = f"/api/pipelines/{flow}/runs"
    task = http.post(url, json=dict(mode="history", **options)).raise_for_status().json()
    done = wait(http, task["id"], timeout=600)
    assert done["status"] == "succeeded", done["error"]
    return done


def _check_table(http, job, count, period, offsets):
    assert job["row_count"] == count
    data = http.get(f"/api/datasets/{job['dataset_id']}/download").raise_for_status().content
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig")))
    assert next(rows) == ["timestamp", *(f"v{i}" for i in range(6))]
    for i in range(1, count + 1):
        assert list(map(float, next(rows))) == [i * period, *(i + offset for offset in offsets)]
    assert next(rows, None) is None


def _check_images(path, dataset_id, frames, period, frame_every):
    """逐帧读取已归档的 ZIP，避免把整天的原图一次性装入测试进程。"""
    with zipfile.ZipFile(Path(f"{path}.datasets") / f"{dataset_id}.zip") as bundle:
        assert json.loads(bundle.read("manifest.json"))["array_count"] == frames
        rows = csv.reader(io.StringIO(bundle.read("data.csv").decode("utf-8-sig")))
        assert next(rows) == ["timestamp", "ccd", "pulse"]
        with bundle.open("lineage.jsonl") as lineage:
            for frame in range(1, frames + 1):
                i = frame * frame_every
                stamp, filename, pulse = next(rows)
                assert (float(stamp), float(pulse)) == (i * period, i)
                inputs = json.loads(next(lineage))["inputs"]
                assert all(inputs[key]["capture_id"] == f"frame{i}" for key in ("ccd", "pulse"))
                raw = bundle.read(filename)
                assert filename == f"arrays/{sha256(raw).hexdigest()}.npy"
                assert raw[:8] == b"\x93NUMPY\x01\x00"
                start = 10 + int.from_bytes(raw[8:10], "little")
                assert ast.literal_eval(raw[10:start].decode().strip()) == dict(
                    descr="<u2", fortran_order=False, shape=(512, 512))
                assert raw[start:] == i.to_bytes(2, "little") * (512 * 512)
            assert next(rows, None) is None and next(lineage, None) is None


def _check_runs(http, frames, exports):
    """在冷启动后按工作台的页长遍历，任何一次计算或导出都应能追溯。"""
    remaining = {"live": frames, "table": exports, "images": 1}
    seen = set()
    params = {"limit": 50}
    while True:
        page = http.get("/api/runs", params=params).raise_for_status().json()
        for row in page["items"]:
            assert row["id"] not in seen
            assert row["status"] == "succeeded" and not row["has_unknown_action"]
            remaining[row["pipeline_id"]] -= 1
            seen.add(row["id"])
        if not page["older"]:
            break
        assert len(page["items"]) == 50 and page["older"] == page["items"][-1]["id"]
        params["before_id"] = page["older"]
    assert not any(remaining.values()), remaining
    return len(seen)


def _rss_mib():
    try:
        import psutil
    except ImportError:
        return None
    return round(psutil.Process().memory_info().rss / 1024**2, 2)


def _free_space(path):
    if shutil.disk_usage(path.parent).free < 5 * 1024**3:
        raise RuntimeError("临时盘剩余不足 5 GiB，已中止混载复测")


def _compare(http, keys, count, period, window, offsets):
    first = max(1, count - window + 1)
    params = dict(node_ids=keys[:6], start=first * period, end=count * period + 1)
    started = time.perf_counter()
    result = http.post("/api/history/trends", json=params).raise_for_status().json()
    elapsed = time.perf_counter() - started
    for key, offset in zip(keys[:6], offsets, strict=True):
        stats = result[key]["stats"]
        assert stats["good"] == count - first + 1
        assert stats["min"]["value"] == first + offset and stats["max"]["value"] == count + offset
        assert result[key]["over_limit"] == (count - first + 1 > 10000)
    return elapsed


def measure(path, points, batches, *, paced=False, accelerated=False):
    _free_space(path)
    keys = [f"p{i:031d}" for i in range(points)]
    # 加速验证给不同列加上可精确表示的小数偏移，列互换也能被断言发现。
    offsets = [i / 1024 if accelerated else 0 for i in range(points)]
    long_run = paced or accelerated
    period, frame_every = (2, 30) if long_run else (1, 10)
    # 长测每 5 分钟核对最近一小时，每小时和收尾时完整导出。短测保留原有四个检查点。
    interval = 150 if long_run else batches // 5
    checkpoints = range(interval, batches + int(long_run), interval)
    milestones = {n: threading.Event() for n in checkpoints}
    latency, trends, exports = [], [], []
    stop = threading.Event()
    behind = 0
    with app(path) as http:
        _setup(http, keys)
        service = http.app.state.service

        def produce():
            nonlocal behind
            for i in range(1, batches + 1):
                target = start + i * period
                if paced and stop.wait(max(0, target - time.perf_counter())):
                    return
                if stop.is_set():
                    return
                stamp = i * period
                samples = {key: LatestValue(value=i + offset, collected_at=stamp, observation_id=f"row{i}")
                           for key, offset in zip(keys, offsets, strict=True)}
                started = time.perf_counter()
                if paced and started >= target + period:
                    behind += 1
                skipped = service.ingest("lab", samples)
                latency.append(time.perf_counter() - started)
                assert skipped == 0
                if i % frame_every == 0:
                    pixels = i.to_bytes(2, "little") * (512 * 512)
                    image = dict(dtype="uint16", shape=[512, 512], data_b64=base64.b64encode(pixels).decode())
                    capture(http, f"frame{i}", dict(ccd=image, pulse=i), stamp=stamp)
                if i in milestones:
                    milestones[i].set()

        start = time.perf_counter()
        with ThreadPoolExecutor(1) as pool:
            writer = pool.submit(produce)
            try:
                for n, milestone in milestones.items():
                    while not milestone.wait(0.5):
                        if writer.done():
                            writer.result()
                            raise AssertionError("写入未抵达查询检查点")
                    _free_space(path)
                    # 只查已确认的前缀。最后一次也检查跨过 10000 行的统计路径。
                    trends.append(_compare(http, keys, n, period, 10001 if n == batches else 1800, offsets[:6]))
                    if not long_run or n % 1800 == 0 or n == batches:
                        job = _export(http, "table", start=period, end=n * period + 1)
                        _check_table(http, job, n, period, offsets[:6])
                        exports.append(n)
                    if paced or (accelerated and (n % 1800 == 0 or n == batches)):
                        queue = http.get("/api/status/workload").raise_for_status().json()["queue"]
                        print(json.dumps(dict(batch=n, rss_mib=_rss_mib(), ingest=_stats(latency[n-interval:n]),
                                              behind=behind if paced else None,
                                              pending=queue["captures"][0]["pending"])), flush=True)
                writer.result()
            finally:
                stop.set()
        frames = batches // frame_every
        images = _export(http, "images", session_id="session")
        assert images["row_count"] == frames
        for _ in range(600):
            state = http.get("/api/status/workload").raise_for_status().json()
            queue = state["queue"]
            if not queue["live"] and not queue["history"] and not queue["captures"][0]["pending"]:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("运行积压未排空")
        elapsed = time.perf_counter() - start
        assert all(s["failure_count"] == 0 for s in service.status()["subscribers"].values())
        assert [s.value for s in service.history("out", frames + 1)] == list(range(frame_every, batches + 1, frame_every))
        assert all(len(service.history(k, batches + 1)) == batches for k in keys)
    _check_images(path, images["dataset_id"], frames, period, frame_every)
    archive = inspect_archive(path, check_identities=True)
    assert archive == (frames, len(exports) + 1, []), archive
    with app(path) as http:
        latest = http.app.state.service.snapshot()["latest"]
        assert all(latest[k].value == batches + v for k, v in zip(keys, offsets, strict=True))
        assert latest["out"].value == batches
        assert http.get("/api/datasets").raise_for_status().json()["total"] == len(exports) + 1
        runs = _check_runs(http, frames, len(exports))
    return dict(points=points, batches=batches, runs=runs, seconds=round(elapsed, 3), ingest=_stats(latency),
                trends=_stats(trends), frames=frames, csv_rows=exports, accelerated=accelerated,
                behind=behind if paced else None, files=state["files"])


def main():
    if not __debug__:
        raise RuntimeError("复测需要开启断言，请去掉 Python 的 -O 选项")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--points", type=int, choices=(100, 1000), default=100)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--batches", type=int, choices=(50, 100, 200, 500), default=200)
    mode.add_argument("--minutes", type=int, choices=(5, 60, 360, 1440), help="100 点，每两秒一批，按实际时长运行")
    parser.add_argument("--accelerate", action="store_true", help="配合 --minutes 跳过等待，使用各列不同的值")
    args = parser.parse_args()
    if args.accelerate and not args.minutes:
        parser.error("加速验证需要指定 --minutes")
    if args.minutes and args.points != 100:
        parser.error("按时长复测只使用 100 个测点")
    batches = args.minutes * 30 if args.minutes else args.batches
    with tempfile.TemporaryDirectory(prefix="twin-load-") as folder:
        result = measure(Path(folder) / "load.db", args.points, batches,
                         paced=bool(args.minutes) and not args.accelerate, accelerated=args.accelerate)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
