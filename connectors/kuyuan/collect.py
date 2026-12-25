"""只写运行数据，发现目录变化时报告差异，不导入或重建模型。"""

from datetime import datetime
import math
import time

import httpx

from .client import KuyuanClient
from .mapping import Mapping, directory, parser, request, token
from .protocol import IncompleteResponse, SignalMismatch, checked_items, scalar_quality, signal_spec


def source_seconds(raw):
    """解析带时区的 ISO 时间及 Unix 秒、毫秒，缺失或含糊的时间交由平台回退。"""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        text = str(raw).strip()
        if isinstance(raw, (int, float)) or text.replace(".", "", 1).isdigit():
            seconds = float(text)
            if 1e12 <= seconds < 1e13:
                seconds /= 1000
            return seconds if 0 <= seconds < 253402300800 else None
        stamp = datetime.fromisoformat(text)
        if not stamp.tzinfo:
            return None
        seconds = stamp.timestamp()
        return seconds if -62135596800 <= seconds < 253402300800 else None
    except (ValueError, OverflowError, OSError):
        return None


def read_samples(upstream, signals, missing, *, specifications=None, unique_source_time=False):
    """目录消失或明确单点失败才报告不可用。读数携带的元数据每轮独立核对。"""
    requested = [key for key in signals if key not in missing]
    items = checked_items(requested, upstream.get_signals(requested)) if requested else {}
    samples = {}
    now = time.time()
    for key, uid in signals.items():
        item = items.get(key)
        if item is None or not item["ok"]:
            samples[uid] = dict(value=None, quality="unavailable", collected_at=now,
                                source_at=None, observation_id=None)
            continue
        quality = scalar_quality(item, specifications[uid] if specifications is not None else None)
        at = source_seconds(item.get("at"))
        # 只在上游承诺同点时间戳唯一时使用时间作为观测标识。
        raw_id = item.get("sampleId")
        identity = str(raw_id).strip() if type(raw_id) in (str, int) else ""
        identity = f"id:{identity}" if identity and len(identity) <= 117 else None
        if identity is None and unique_source_time and at is not None:
            identity = f"time:{at}"
        samples[uid] = dict(value=item.get("value"), quality=quality,
                            collected_at=now, source_at=at,
                            observation_id=identity)
    return samples


class Collector:
    def __init__(self, http, upstream, options):
        """缓存上游目录，来源与库由当前工作台核实。"""
        self.http, self.upstream, self.options = http, upstream, options
        self.source = options.source
        self.directory_scope = None
        self.next_refresh = 0
        self.previous = None

    def step(self):
        """每轮重新比对可写 ID，用户删除或切换来源后立即停止写入。"""
        targets = request(self.http, "GET", f"sources/{self.source}/targets?include_specs=true")
        mapping = Mapping(self.options, targets["model_id"])
        if not mapping.ids:
            raise ValueError("当前库没有映射，请先导入模型")
        keys = mapping.directory_keys()
        scope = (mapping.model_id, keys)
        # 旧目录不能证明新导入的设备已消失。只有新目录校验通过，才更新缓存归属。
        if scope != self.directory_scope or time.monotonic() >= self.next_refresh:
            self.rows = directory(self.upstream.get_twin_tree())
            self.directory_scope = scope
            self.next_refresh = time.monotonic() + self.options.refresh
        diff = (self.rows.keys() - keys, keys - self.rows.keys())
        if diff != self.previous:
            print(f"目录新增 {len(diff[0])}，缺失 {len(diff[1])}。用导入命令预览详情。")
            self.previous = diff

        points, devices = set(targets["signals"]), set(targets["connections"])
        specs = targets.get("specifications")
        if not isinstance(specs, dict) or points - specs.keys():
            raise ValueError("工作台未返回完整测点定义，请检查工作台版本")
        signals, states, missing = {}, {}, set()
        for key, uid in mapping.ids.items():
            row = self.rows.get(key)
            if uid in devices and key.startswith("device:"):
                states[uid] = bool(row and row["raw"]["connectionState"] == "running")
            if uid in specs and key.startswith("signal:"):
                if row:
                    signal_spec(row["raw"], specs[uid])
                if uid not in points:
                    continue
                external = key.split(":", 1)[1]
                signals[external] = uid
                if not row:
                    missing.add(external)
        # 整轮读完且校验成功后才更新连接，避免残缺响应产生虚假离线告警。
        samples = read_samples(self.upstream, signals, missing, specifications=specs,
                               unique_source_time=getattr(self.options, "unique_source_time", False))
        if states:
            request(self.http, "POST", "connections/batch", dict(source_id=self.source, states=states))
        return request(self.http, "POST", "samples/batch", dict(source_id=self.source, samples=samples))

    def poll(self):
        """只向工作台报告错误类别，终端保留具体诊断，下一轮重新发现目录。"""
        try:
            result = self.step()
            error = None
        except Exception as exc:
            self.next_refresh = 0
            print("采集失败", exc)
            category = exc.report if isinstance(exc, (IncompleteResponse, SignalMismatch)) else type(exc).__name__
            error = f"采集失败 · {category}"
            result = None
        try:
            request(self.http, "PUT", f"sources/{self.source}/status", {
                "error": error, "timeout_seconds": getattr(self.options, "heartbeat_timeout", None)
            })
        except (httpx.HTTPError, ValueError) as exc:
            print("状态上报失败", exc)
        return result


def main():
    """--once 用于单次联调，否则循环采集直至 Ctrl+C。"""
    cli = parser(__doc__)
    cli.add_argument("--unique-source-time", action="store_true",
                     help="仅当上游保证单测点的测量时间唯一时启用时间戳去重")
    cli.add_argument("--once", action="store_true")
    cli.add_argument("--interval", type=float, default=2)
    cli.add_argument("--refresh", type=float, default=30)
    cli.add_argument("--heartbeat-timeout", type=float, help="连续采集允许的最长报告间隔（秒）")
    options = cli.parse_args()
    if options.heartbeat_timeout is not None and not (
        math.isfinite(options.heartbeat_timeout) and options.heartbeat_timeout > 0
    ):
        cli.error("心跳超时必须为正且有限")
    # 一轮包括目录、多批上游请求和工作台写入，为慢请求留余量。
    options.heartbeat_timeout = None if options.once else (
        options.heartbeat_timeout or max(120, 3 * options.interval)
    )
    if not (math.isfinite(options.interval) and options.interval > 0 and options.refresh >= 0):
        cli.error("采集周期须为正，目录刷新周期不能为负")
    with httpx.Client(base_url=options.workbench, timeout=30) as http, KuyuanClient(options.upstream, token()) as upstream:
        collector = Collector(http, upstream, options)
        try:
            while True:
                result = collector.poll()
                if options.once:
                    if result is None:
                        raise SystemExit(1)
                    print(result)
                    return
                time.sleep(options.interval)
        except KeyboardInterrupt:
            print("采集已停止")


if __name__ == "__main__":
    main()
