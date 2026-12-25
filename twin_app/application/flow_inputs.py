"""统一历史和实时的选样规则。批次保持原始关系，跨批次的拼接仅写入本次运行依据。"""

import heapq
import math
import time
from itertools import groupby

from ..domain.operators import check_value, summarize
from ..domain.signals import ResourceRef

MAX_BINS = 5_000_000


def _records(key, series):
    for event in series:
        yield event["at"], key, event


def _bins(events, start, end, step):
    if not step:
        for stamp, group in groupby(events, lambda item: item[0]):
            yield stamp, stamp, group
        return
    # 训练表时间为桶起点，计算要等到右边界才能完成，不把桶内未来样本当成起点已知量。
    count = math.ceil((end - start) / step)
    if count > MAX_BINS or start + step <= start:
        raise ValueError("时间网格过密，请缩小区间或增大步长")
    iterator = iter(events)
    current = next(iterator, None)

    def take(stop):
        nonlocal current
        while current is not None and current[0] < stop:
            yield current
            current = next(iterator, None)
    for i in range(count):
        left = start + i * step
        stop = min(end, start + (i + 1) * step)
        if left < end:
            yield left, stop, take(stop)


def _ref(event):
    sample = event["sample"]
    resource = sample["value"] if isinstance(sample["value"], dict) else {}
    return dict(archive_seq=event["seq"] if event.get("archived") else None,
                sample_seq=None if event.get("archived") else event["seq"],
                source_id=sample["source_id"], origin=sample.get("origin"),
                resource_id=resource.get("resource_id"),
                capture_id=sample.get("capture_id"), observation_id=sample.get("observation_id"),
                source_at=sample.get("source_at"), collected_at=sample["collected_at"],
                recorded_at=event.get("recorded_at"), quality=sample["quality"],
                session_id=event.get("session_id"), kind=event.get("kind"))


def _measured_at(event):
    sample = event["sample"]
    stamp = sample.get("source_at")
    return sample["collected_at"] if stamp is None else stamp


def _age(event, now):
    return now - _measured_at(event)


class InputRows:
    def __init__(self, reads, snapshot, plan, options, check, detail):
        self.reads, self.snapshot, self.plan, self.opts = reads, snapshot, plan, options
        self.check, self.trace = check, detail["trace"]
        self.upper = reads.flow.upper()
        self.trace["upper"] = self.upper
        self.quality = detail["quality"]
        self.sources = {n.id: plan.params[n.id] for n in plan.steps if n.op == "signal"}
        if options.anchor and (options.anchor not in self.sources or options.anchor in plan.labels):
            raise ValueError("对齐基准必须是非标签的测点输入节点")
        self.capture = self._capture(options.capture_id) if options.capture_id else None
        self.session_id = options.session_id
        if self.capture:
            if self.session_id and self.session_id != self.capture["session_id"]:
                raise ValueError("指定采集不属于该会话")
            self.session_id = self.capture["session_id"]
            self.trace["capture_id"] = options.capture_id
            # 批次与普通观测分表计序。记录本批次提交前已存在的历史上界，
            # 即使时钟回拨或精度相同，也不能把之后收到的温度补进之前的判断。
            cursor = self.capture.get("sample_cursor")
            self.upper = (min(self.upper[0], cursor) if cursor is not None else self.upper[0],
                          min(self.upper[1], self.capture["seq"]))
            self.trace["upper"] = self.upper
        self.session = None
        if self.session_id:
            try:
                self.session = reads.archive.get_session(self.session_id)
            except KeyError:
                raise ValueError("实验会话不存在") from None
            self.trace["session_id"] = self.session_id
            self.trace["session_context"] = self.session["context"]
        self.windows = {}
        self.window_times = {}
        self.live_refs = {}
        self.live_events = {}

    def _capture(self, key):
        try:
            return self.reads.archive.get_capture(key)
        except KeyError:
            raise ValueError("采集批次不存在") from None

    def _valid(self, key, event):
        sample = event["sample"]
        config = self.plan.sources[self.sources[key].node_id]
        if sample.get("origin") == "truth" and key not in self.plan.labels:
            raise ValueError("历史真值不得进入在线输入或训练特征")
        return (event["valid"] and sample["quality"] == "good" and sample["value"] is not None
                and sample["source_id"] == config.source_id)

    def _value(self, key, event):
        value = event["sample"]["value"]
        spec = self.plan.sources[self.sources[key].node_id].spec
        if spec.shape:
            ref = ResourceRef.model_validate(value)
            if (ref.dtype, ref.shape) != (spec.dtype, spec.shape):
                raise ValueError(f"{key} 采样形状已改变")
            try:
                value = self.reads.archive.resource_bytes(ref.resource_id)
            except KeyError:
                raise ValueError("观测关联的二进制资源缺失") from None
        check_value(spec, value)
        return value

    def _live_source(self, key, src, now):
        # 明确指定的批次具有优先权，不用后续的最新采样悄悄替换本批数据。
        capture = self.capture
        if src.independent:
            available = capture["recorded_at"] if capture else None
            if capture and capture.get("sample_cursor") is None:
                available = math.nextafter(available, -math.inf)
            series = self.reads.flow.series(src.node_id, None, math.nextafter(now, math.inf), self.upper,
                                           independent=True, recent=1, available_by=available)
            return next(series, None)
        if capture and (not src.capture_kind or src.capture_kind == capture["kind"]):
            sample = capture["samples"].get(src.node_id)
            if not sample:
                return None
            return dict(sample=sample, seq=capture["seq"], recorded_at=capture["recorded_at"],
                        archived=True, session_id=capture["session_id"], kind=capture["kind"],
                        valid=capture["context"].get("valid", True) is True, at=capture["ended_at"])
        if self.session_id or src.capture_kind:
            series = self.reads.flow.series(src.node_id, None, math.nextafter(now, math.inf), self.upper,
                                            session_id=self.session_id, kind=src.capture_kind, recent=1,
                                            available_by=capture["recorded_at"] if capture else None)
            return next(series, None)
        item = self.snapshot["latest"].get(src.node_id)
        if not item:
            return None
        if item.capture_id:
            capture = self._capture(item.capture_id)
            return dict(sample=item.model_dump(mode="json"), seq=capture["seq"], archived=True,
                        session_id=capture["session_id"], kind=capture["kind"],
                        recorded_at=capture["recorded_at"], at=capture["ended_at"],
                        valid=capture["context"].get("valid", True) is True)
        return dict(sample=item.model_dump(mode="json"), seq=None, valid=True, at=item.observed_at)

    def _previous(self, key, count):
        src = self.sources[key]
        event = self.live_events[key]
        session_id = event.get("session_id")
        previous = self.reads.flow.series(src.node_id, None, event["at"], self.upper,
                                          session_id=session_id, kind=src.capture_kind, recent=count,
                                          independent=src.independent, available_by=event.get("recorded_at"))
        for row in previous:
            self.check()
            if row.get("session_id") != session_id or not self._valid(key, row):
                break
            yield row

    def previous(self, keys, count):
        """多输入窗口只在原始时刻逐行对齐时预热。遇缺项即断开，不擅自插值。"""
        if not keys or len({self.live_events[key]["at"] for key in keys}) != 1:
            raise ValueError("在线窗口需要时刻一致的测点输入，异步数据请用历史对齐")
        for group in zip(*(self._previous(key, count) for key in keys)):
            if len({event["at"] for event in group}) != 1:
                break
            yield ({k: self._value(k, event) for k, event in zip(keys, group)},
                   {k: _ref(event) for k, event in zip(keys, group)})

    def live(self):
        if self.plan.labels or self.plan.dataset:
            raise ValueError("数据集或标签需要历史模式")
        if self.capture and self.capture["context"].get("valid", True) is not True:
            raise ValueError("指定采集批次无效，不能作为运行依据")
        now = self.capture["ended_at"] if self.capture else time.time()
        values, refs = {}, {}
        sessions = {self.session_id} if self.capture or self.session_id else set()
        for key, src in self.sources.items():
            event = self._live_source(key, src, now)
            if not event or not self._valid(key, event):
                raise ValueError(f"输入 {key} 缺失、质量异常或采集无效")
            if self.capture and (event["at"] > now or event.get("archived") and event["seq"] > self.capture["seq"]):
                raise ValueError(f"输入 {key} 晚于指定批次")
            if not src.independent:
                sessions.add(event.get("session_id"))
                if len(sessions) > 1:
                    raise ValueError("实时输入来自不同会话，请选择会话或明确标记独立观测")
            age = _age(event, now)
            limits = [t for t in (src.max_age_s, self.opts.max_age_s) if t is not None]
            if age < 0 or limits and age > min(limits):
                raise ValueError(f"输入 {key} 超出时效")
            source = self.plan.sources[src.node_id].source_id
            if self.snapshot["source_errors"].get(source):
                raise ValueError(f"来源 {source} 状态异常")
            values[key], refs[key] = self._value(key, event), _ref(event)
            refs[key]["age_s"] = age
            self.quality[key]["total"] += 1
            self.live_events[key] = event
        self.live_refs = refs
        yield now, values, refs

    def history(self):
        if not self.sources:
            raise ValueError("历史运行至少需要一个测点")
        replay = self.opts.mode == "replay"
        start, end = self.opts.start, self.opts.end
        carry = {}
        if start is None:
            first, last = self.reads.flow.session_bounds(self.session_id, self.upper, replay=replay)
            if last is None:
                raise ValueError("会话中没有可供计算的采集批次")
            start = first if replay else self.session["started_at"]
            end = math.nextafter(last if replay else self.session["ended_at"] or last, math.inf)
            # 自动回放从首批可用时刻开始。会话开始后已到达的独立观测（如温度）
            # 可作为首帧的沿用值，不为它单独生成一行。显式区间仍严格按用户边界读取。
            if replay and self.opts.fill == "forward":
                for key, src in self.sources.items():
                    if not src.independent or src.role == "label" or key == self.opts.anchor:
                        continue
                    self.check()
                    prior = self.reads.flow.series(src.node_id, self.session["started_at"], start,
                                                   self.upper, independent=True, replay=True, recent=1)
                    event = next(prior, None)
                    if event and self._valid(key, event) and _measured_at(event) >= self.session["started_at"]:
                        carry[key] = event
        self.trace["range"] = [start, end]
        series = [_records(key, self.reads.flow.series(src.node_id, start, end, self.upper,
                           session_id=self.session_id, kind=src.capture_kind, replay=replay,
                           independent=src.independent))
                  for key, src in self.sources.items()]
        events = heapq.merge(*series, key=lambda item: item[0])
        active_session = None
        excluded = 0
        for stamp, stop, group in _bins(events, start, end, self.opts.step_s):
            self.check()
            buckets = {}
            bucket_session = None
            invalid_frame = False
            for _, key, event in group:
                src = self.sources[key]
                session = event.get("session_id")
                if session and session != active_session:
                    if bucket_session and session != bucket_session:
                        raise ValueError("同一时间桶包含多个实验会话，请指定会话或缩短步长")
                    if active_session is not None:
                        carry.clear()
                        self.windows.clear()
                        self.window_times.clear()
                    active_session = session
                if session:
                    bucket_session = session
                ok = self._valid(key, event)
                if not ok:
                    self.quality[key]["invalid"] += 1
                    invalid_frame |= not event["valid"]
                    carry.pop(key, None)
                    buckets.pop(key, None)
                    continue
                prior = carry.get(key)
                if prior and prior.get("session_id") != event.get("session_id"):
                    buckets.pop(key, None)
                carry[key] = event
                if key == self.opts.anchor and key in buckets:
                    raise ValueError("基准测点在同一时刻有多条观测，请按会话或批次类型筛选")
                if src.aggregation == "last":
                    buckets[key] = [event]
                else:
                    buckets.setdefault(key, []).append(event)
                    if len(buckets[key]) > 100_000:
                        raise ValueError("单个时间桶的观测过多，请缩短采样间隔")
            if invalid_frame:
                self.windows.clear()
                self.window_times.clear()
                excluded += 1
                if not buckets and not self.opts.step_s:
                    continue
            if self.opts.anchor and self.opts.anchor not in buckets:
                continue
            values, refs = {}, {}
            for key, src in self.sources.items():
                quality = self.quality[key]
                quality["total"] += 1
                bucket = buckets.get(key)
                filled = not bucket
                if not bucket and self.opts.fill == "forward" and key in carry and src.role != "label":
                    bucket = [carry[key]]
                if bucket:
                    # 平均值等聚合也必须逐项检查，最新一份证据不能替旧样本续期。
                    limit = min(self.opts.max_age_s or math.inf, src.max_age_s or math.inf)
                    eligible = [v for v in bucket if 0 <= _age(v, stop) <= limit]
                    quality["invalid"] += len(bucket) - len(eligible)
                    bucket = eligible
                if not bucket:
                    quality["missing"] += 1
                    values[key] = None
                    continue
                if filled:
                    quality["filled"] += 1
                if src.aggregation == "last":
                    values[key] = self._value(key, bucket[-1])
                    refs[key] = _ref(bucket[-1])
                else:
                    values[key] = summarize(src.aggregation, (self._value(key, v) for v in bucket))
                    refs[key] = dict(method=src.aggregation, observations=[_ref(v) for v in bucket])
                refs[key]["age_s"] = _age(bucket[-1], stop)
                if filled:
                    refs[key]["filled"] = True
            yield stamp, values, refs
        self.trace["excluded_invalid_times"] = excluded
