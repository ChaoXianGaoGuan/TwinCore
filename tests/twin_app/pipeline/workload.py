"""隔离混载复测。运行 python -m tests.twin_app.pipeline.workload，不接收数据库地址。"""

import argparse
import base64
import csv
import io
import json
import shutil
import statistics
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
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


def _check_table(http, job, count, period):
    assert job["row_count"] == count
    data = http.get(f"/api/datasets/{job['dataset_id']}/download").raise_for_status().content
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig")))
    assert next(rows) == ["timestamp", *(f"v{i}" for i in range(6))]
    for i in range(1, count + 1):
        assert list(map(float, next(rows))) == [i * period] + [i] * 6
    assert next(rows, None) is None


def _rss_mib():
    try:
        import psutil
    except ImportError:
        return None
    return round(psutil.Process().memory_info().rss / 1024**2, 2)


def _free_space(path):
    if shutil.disk_usage(path.parent).free < 5 * 1024**3:
        raise RuntimeError("临时盘剩余不足 5 GiB，已中止混载复测")


def _compare(http, keys, count, period, window):
    first = max(1, count - window + 1)
    params = dict(node_ids=keys[:6], start=first * period, end=count * period + 1)
    started = time.perf_counter()
    result = http.post("/api/history/trends", json=params).raise_for_status().json()
    elapsed = time.perf_counter() - started
    for key in keys[:6]:
        stats = result[key]["stats"]
        assert stats["good"] == count - first + 1
        assert stats["min"]["value"] == first and stats["max"]["value"] == count
        assert result[key]["over_limit"] == (count - first + 1 > 10000)
    return elapsed


def measure(path, points, batches, *, paced=False):
    _free_space(path)
    keys = [f"p{i:031d}" for i in range(points)]
    period, frame_every = (2, 30) if paced else (1, 10)
    # 长测每 5 分钟核对最近一小时，每小时和收尾时完整导出。短测保留原有四个检查点。
    interval = 150 if paced else batches // 5
    checkpoints = range(interval, batches + int(paced), interval)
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
                samples = {k: LatestValue(value=i, collected_at=stamp, observation_id=f"row{i}") for k in keys}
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
                    trends.append(_compare(http, keys, n, period, 10001 if n == batches else 1800))
                    if not paced or n % 1800 == 0 or n == batches:
                        job = _export(http, "table", start=period, end=n * period + 1)
                        _check_table(http, job, n, period)
                        exports.append(n)
                    if paced:
                        queue = http.get("/api/status/workload").raise_for_status().json()["queue"]
                        print(json.dumps(dict(batch=n, rss_mib=_rss_mib(), ingest=_stats(latency[n-interval:n]),
                                              behind=behind, pending=queue["captures"][0]["pending"])), flush=True)
                writer.result()
            finally:
                stop.set()
        frames = batches // frame_every
        assert _export(http, "images", session_id="session")["row_count"] == frames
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
    archive = inspect_archive(path, check_identities=True)
    assert archive == (frames, len(exports) + 1, []), archive
    with app(path) as http:
        latest = http.app.state.service.snapshot()["latest"]
        assert all(latest[k].value == batches for k in [*keys, "out"])
        assert http.get("/api/datasets").raise_for_status().json()["total"] == len(exports) + 1
    return dict(points=points, batches=batches, seconds=round(elapsed, 3), ingest=_stats(latency),
                trends=_stats(trends), frames=frames, csv_rows=exports, behind=behind, files=state["files"])


def main():
    if not __debug__:
        raise RuntimeError("复测需要开启断言，请去掉 Python 的 -O 选项")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--points", type=int, choices=(100, 1000), default=100)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--batches", type=int, choices=(50, 100, 200, 500), default=200)
    mode.add_argument("--minutes", type=int, choices=(5, 60, 360, 1440), help="100 点，每两秒一批，按实际时长运行")
    args = parser.parse_args()
    if args.minutes and args.points != 100:
        parser.error("按时长复测只使用 100 个测点")
    batches = args.minutes * 30 if args.minutes else args.batches
    with tempfile.TemporaryDirectory(prefix="twin-load-") as folder:
        result = measure(Path(folder) / "load.db", args.points, batches, paced=bool(args.minutes))
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
