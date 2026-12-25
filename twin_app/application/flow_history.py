"""历史批处理按事件时间选样，回放额外核实每个基准帧当时可见的输入。"""

import heapq
import math

from ..domain.operators import summarize
from .flow_evidence import input_reference
from .flow_inputs import InputRows
from .flow_time import ReplayFrame, age, bins, timely


def _records(key, series):
    for event in series:
        yield event["at"], key, event


def _advance(latest, key, event):
    """到达决定何时可见，事件时刻和提交序号决定读数能否推进。"""
    prior = latest.get(key)
    if prior and (event["event_at"], event["seq"]) < (prior["event_at"], prior["seq"]):
        return False
    latest[key] = event
    return True


class HistoryInputs(InputRows):
    def _reset_windows(self, source=None):
        """基准缺测会中断整行，单路观测失效只中断依赖它的窗口。"""
        if source is None:
            self.windows.clear()
            self.window_times.clear()
            return
        for key in self.dependent_windows[source]:
            self.windows.pop(key, None)
            self.window_times.pop(key, None)

    def _history_range(self, latest):
        replay = self.opts.mode == "replay"
        start, end = self.opts.start, self.opts.end
        if start is None:
            first, last = self.reads.flow.session_bounds(self.session_id, self.upper, replay=replay)
            if last is None:
                raise ValueError("会话中没有可供计算的采集批次")
            start = first if replay else self.session["started_at"]
            closed = self.session["ended_at"]
            end = math.nextafter(last if replay or closed is None else closed, math.inf)
            # 整场回放可沿用首帧到达前的独立读数，但不得越过会话的测量起点。
            if replay and self.opts.fill == "forward":
                for key, src in self.sources.items():
                    if not src.independent or src.role == "label" or key == self.opts.anchor:
                        continue
                    self.check()
                    prior = self.reads.flow.series(src.node_id, self.session["started_at"], start, self.upper,
                                                   **self._scope(key), replay=True, recent=1)
                    event = next(prior, None)
                    # 先保留候选，再按主帧提交游标判断当时是否看得见这次质量变化。
                    if event:
                        latest[key] = event
        self.trace["range"] = [start, end]
        return start, end

    def _frame_baseline(self, latest, frame):
        """只回退本帧不可见的前值。同刻的全部成员稍后由事件流逐条加入，不能只倒查末值。"""
        start = self.opts.start
        if start is None and self.session:
            start = self.session["started_at"]
        end = min(frame.at, math.nextafter(frame.cutoff, math.inf))
        baseline = {}
        for key, prior in latest.items():
            if frame.visible(prior):
                baseline[key] = prior
                continue
            scope = self._scope(key)
            available = min(frame.available_by(prior["archived"]), math.nextafter(frame.at, -math.inf))
            series = self.reads.flow.series(self.sources[key].node_id, start, end, frame.upper,
                                            **scope, recent=1, available_by=available)
            previous = next(series, None)
            if previous and (scope["independent"] or previous["session_id"] == frame.session_id):
                baseline[key] = previous
        return baseline

    def _history_row(self, buckets, latest, stamp, stop, frame):
        anchor = self.opts.anchor
        if anchor:
            if anchor not in buckets:
                return
            event = buckets[anchor][0]
            if not timely(event, stop, self.age_limit(anchor)):
                self.quality[anchor]["invalid"] += 1
                self._reset_windows()
                return
        values, refs = {}, {}
        for key, src in self.sources.items():
            quality = self.quality[key]
            quality["total"] += 1
            bucket = buckets.get(key)
            prior = latest.get(key)
            filled = not bucket
            if (filled and self.opts.fill == "forward" and src.role != "label"
                    and prior and self._valid(key, prior)):
                bucket = [prior]
            if bucket:
                # 平均值等聚合也必须逐项检查，最新一份证据不能替旧样本续期。
                limit = self.age_limit(key)
                eligible = [v for v in bucket if timely(v, stop, limit) and
                            (frame or not v["assigned"] or v["assigned"][1] > stop)]
                # 按区间选样时，首个锚点之前还不知道会话。不能把会话开始前测得的温度沿用进来。
                if src.independent and self.infer_session and self.sensor_session:
                    start, end = self.sensor_session["started_at"], self.sensor_session["ended_at"]
                    eligible = [v for v in eligible if v["event_at"] >= start
                                and (end is None or v["event_at"] <= end)]
                quality["invalid"] += len(bucket) - len(eligible)
                bucket = eligible
            if not bucket:
                quality["missing"] += 1
                values[key] = None
                continue
            if src.aggregation == "last":
                values[key] = self._value(key, bucket[-1])
                refs[key] = input_reference(src.node_id, bucket[-1])
            else:
                values[key] = summarize(src.aggregation, (self._value(key, v) for v in bucket))
                refs[key] = dict(method=src.aggregation, observations=[input_reference(src.node_id, v) for v in bucket])
            refs[key]["age_s"] = float(age(bucket[-1], stop))
            if filled:
                quality["filled"] += 1
                refs[key]["filled"] = True
        self._same_capture(refs)
        return stamp, values, refs

    def __iter__(self):
        self.dependent_windows = {key: [] for key in self.sources}
        for node in self.plan.steps:
            if node.op == "window":
                for upstream in self.plan.ancestors(node):
                    if upstream.op == "signal":
                        self.dependent_windows[upstream.id].append(node.id)
        if not self.sources:
            raise ValueError("历史运行至少需要一个测点")
        replay = self.opts.mode == "replay"
        latest = {}
        start, end = self._history_range(latest)
        series = [_records(key, self.reads.flow.series(src.node_id, start, end, self.upper,
                                                       **self._scope(key), replay=replay))
                  for key, src in self.sources.items()]
        # 同刻先读取基准，避免尚未提交的坏值或补传先改写该帧的聚合和窗口。
        anchor = self.opts.anchor if replay else None
        events = heapq.merge(*series, key=lambda item: (item[0], item[1] != anchor) if anchor else item[0])
        # None 是明确的无会话归属，和还未读到首条测点、显式独立传感器分别处理。
        unset = object()
        active_session = unset
        self.trace["excluded_invalid_times"] = 0
        for stamp, stop, group in bins(events, start, end, self.opts.step_s):
            self.check()
            buckets = {}
            frame = None
            selected = latest
            bucket_session = unset
            invalid_frame = False
            for _, key, event in group:
                src = self.sources[key]
                session = event["session_id"]
                if not src.independent:
                    if bucket_session is not unset and session != bucket_session:
                        raise ValueError("同一时间桶包含多个实验会话或未归属读数，请指定会话或缩短步长")
                    if active_session is not unset and session != active_session:
                        latest.clear()
                        self._reset_windows()
                    active_session = bucket_session = session
                    self._scope_sensors(session)
                advanced = _advance(latest, key, event)
                if frame and key != anchor:
                    # 回拨时全局最新读数可能尚未提交到本帧。分别维护本帧和后续帧的候选。
                    if not frame.visible(event) or not _advance(selected, key, event):
                        continue
                elif not advanced:
                    continue
                if not self._valid(key, event):
                    self.quality[key]["invalid"] += 1
                    invalid_frame |= not event["valid"]
                    buckets.pop(key, None)
                    if key == self.opts.anchor:
                        self._reset_windows()
                    elif not self.opts.anchor:
                        self._reset_windows(key)
                    continue
                if key == self.opts.anchor and key in buckets:
                    raise ValueError("基准测点在同一时刻有多条观测，请按会话或批次类型筛选")
                if key == anchor and event["capture_seq"] is not None:
                    frame = ReplayFrame(event, self.upper)
                    selected = self._frame_baseline(latest, frame)
                if src.aggregation == "last":
                    buckets[key] = [event]
                else:
                    buckets.setdefault(key, []).append(event)
                    if len(buckets[key]) > 100_000:
                        raise ValueError("单个时间桶的观测过多，请缩短采样间隔")
            if invalid_frame:
                self.trace["excluded_invalid_times"] += 1
                if not buckets and not self.opts.step_s:
                    continue
            row = self._history_row(buckets, selected, stamp, stop, frame)
            if row is not None:
                yield row
