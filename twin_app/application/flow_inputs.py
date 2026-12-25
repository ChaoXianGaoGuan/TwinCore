"""统一历史和实时的选样规则。批次保持原始关系，跨批次的拼接仅写入本次运行依据。"""

import math
import time
from itertools import groupby

from ..domain.operators import check_value
from ..domain.signals import ResourceRef
from .flow_evidence import input_reference
from .flow_time import age, observed_at, timely


def _member(capture, node):
    sample = capture["samples"][node]
    if (first := capture.get("first_collected_at", {}).get(node)) is not None:
        sample = dict(sample, first_collected_at=first)
    return dict(sample=sample, seq=capture["seq"], recorded_at=capture["recorded_at"],
                archived=True, session_id=capture["session_id"], kind=capture["kind"],
                valid=capture["context"].get("valid", True) is True, at=capture["ended_at"],
                ended_at=capture["ended_at"])


class InputRows:
    def __init__(self, reads, snapshot, plan, options, check, detail):
        self.reads, self.snapshot, self.plan, self.opts = reads, snapshot, plan, options
        self.check, self.trace = check, detail["trace"]
        self.upper = reads.flow.upper()
        self.trace["upper"] = self.upper
        self.quality = detail["quality"]
        self.sources = {n.id: plan.params[n.id] for n in plan.steps if n.op == "signal"}
        self.derived = {k for k, src in self.sources.items() if plan.sources[src.node_id].source_id == "pipeline"}
        if any(self.sources[k].independent or self.sources[k].capture_kind for k in self.derived):
            raise ValueError("计算测点须按实际来源会话读取，不能指定为独立观测或原始批次成员")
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
        self.sensor_session = self.session
        self.infer_session = not self.session and any(src.independent for src in self.sources.values())
        self.windows = {}
        self.window_times = {}

    def _scope_sensors(self, session_id):
        """隐含会话只限定独立读数的测量区间，不替原始输入选择或扩展批次。"""
        if self.infer_session and (self.sensor_session or {}).get("session_id") != session_id:
            self.sensor_session = self.reads.archive.get_session(session_id) if session_id else None

    def _scope(self, key):
        src = self.sources[key]
        session = self.sensor_session if src.independent else None
        return dict(session_id=self.session_id, kind=src.capture_kind, independent=src.independent,
                    measured_from=session["started_at"] if session else None,
                    measured_until=session["ended_at"] if session else None,
                    derived=key in self.derived)

    def age_limit(self, key):
        return min((v for v in (self.sources[key].max_age_s, self.opts.max_age_s) if v is not None),
                   default=None)

    def _same_capture(self, refs, selected=None):
        if selected is None:
            selected = {}
        for key, ref in refs.items():
            src = self.sources[key]
            if src.same_capture:
                group = ref["source_id"], src.capture_kind
                capture = ref.get("capture_id")
                if not capture or selected.setdefault(group, capture) != capture:
                    raise ValueError(f"输入 {key} 要求同一采集批次，实际批次不一致，请核对同批条件")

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
        if key in self.derived and not event.get("derivation"):
            raise ValueError(f"计算测点 {key} 缺少可验证的运行来源，请用原始观测重新计算")
        return (event["valid"] and sample["quality"] == "good" and sample["value"] is not None
                and sample["source_id"] == config.source_id
                and (event.get("ended_at") is None or observed_at(sample) <= event["ended_at"]))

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


class LiveInputs(InputRows):
    """指定批次或最新观测，窗口按同一输入范围反向预热。"""

    def _live_source(self, key, src, now):
        # 明确指定的批次具有优先权，不用后续的最新采样悄悄替换本批数据。
        capture = self.capture
        if src.independent or (key in self.derived and self.session_id):
            available = capture["recorded_at"] if capture else None
            if capture and capture.get("sample_cursor") is None:
                available = math.nextafter(available, -math.inf)
            series = self.reads.flow.series(src.node_id, None, math.nextafter(now, math.inf), self.upper,
                                           **self._scope(key), recent=1, available_by=available)
            return next(series, None)
        if capture and (not src.capture_kind or src.capture_kind == capture["kind"]):
            if src.node_id not in capture["samples"]:
                return None
            return _member(capture, src.node_id)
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
            # 轮询重采可刷新最新值的 collected_at，不能据此改写归档成员的实际测量时刻。
            event = _member(capture, src.node_id)
            # 未选会话、批次或类别时，预热必须和普通历史走同一时间轴。
            event["at"] = observed_at(event["sample"])
            event["sample_cursor"] = capture.get("sample_cursor")
            return event
        event = dict(sample=item.model_dump(mode="json"), seq=None, valid=True, at=item.observed_at)
        if key in self.derived:
            info = self.reads.flow.derivation(src.node_id, item.observation_id)
            if info:
                event.update(derivation=info, session_id=info["session_id"])
        return event

    def _previous(self, key, count):
        src = self.sources[key]
        event = self.live_events[key]
        session_id = event.get("session_id")
        # 未显式限定会话时，不可用当前会话过滤掉中间的会话边界。遇到别的会话立即停止预热。
        upper = self.upper
        if event.get("archived"):
            upper = (upper[0], min(upper[1], event["seq"]))
            if event.get("sample_cursor") is not None:
                upper = (min(upper[0], event["sample_cursor"]), upper[1])
        previous = self.reads.flow.series(src.node_id, None, event["at"], upper, **self._scope(key),
                                          archive_only=self.capture is not None, reverse=True,
                                          available_by=event.get("recorded_at"))
        # 倒序时每个事件时刻的第一条就是 last。先按时刻去重，再计窗口长度。
        for stamp, group in groupby(previous, lambda row: row["at"]):
            self.check()
            row = next(group)
            # 先上报后归档的同一观测在普通历史中可能还有一个更早的首报时刻。
            if row["sample"].get("capture_id") and row["sample"]["capture_id"] == event["sample"].get("capture_id"):
                continue
            if (row.get("session_id") != session_id or not self._valid(key, row)
                    or not timely(row, stamp, self.age_limit(key))):
                break
            yield row
            count -= 1
            if not count:
                break

    def previous(self, keys, count):
        """多输入窗口只在原始时刻逐行对齐时预热。遇缺项即断开，不擅自插值。"""
        if not keys or len({self.live_events[key]["at"] for key in keys}) != 1:
            raise ValueError("在线窗口需要时刻一致的测点输入，异步数据请用历史对齐")
        previous = zip(*(self._previous(key, count) for key in keys))
        for offset, group in enumerate(previous, 1):
            if len({event["at"] for event in group}) != 1:
                break
            refs = {k: input_reference(self.sources[k].node_id, event) for k, event in zip(keys, group)}
            # 并行窗口各自取数。同一倒序行距的严格同批输入，跨分支也要来自同一帧。
            self._same_capture(refs, self.prior_batches.setdefault(offset, {}))
            yield {k: self._value(k, event) for k, event in zip(keys, group)}, refs

    def __iter__(self):
        self.live_events = {}
        self.prior_batches = {}
        if self.plan.labels or self.plan.dataset:
            raise ValueError("数据集或标签需要历史模式")
        if self.capture and self.capture["context"].get("valid", True) is not True:
            raise ValueError("指定采集批次无效，不能作为运行依据")
        now = self.capture["ended_at"] if self.capture else time.time()
        values, refs = {}, {}
        sessions = {self.session_id} if self.capture or self.session_id else set()
        # 先从普通输入辨认隐含会话，再选独立传感器及其窗口。不改变原始批次的归属。
        for key, src in sorted(self.sources.items(), key=lambda pair: pair[1].independent):
            if src.independent and sessions:
                self._scope_sensors(next(iter(sessions)))
            event = self._live_source(key, src, now)
            if not event or not self._valid(key, event):
                raise ValueError(f"输入 {key} 缺失、质量异常或采集无效")
            if event["at"] > now:
                raise ValueError(f"输入 {key} 时间超前，请检查时钟")
            if self.capture and event.get("archived") and event["seq"] > self.capture["seq"]:
                raise ValueError(f"输入 {key} 晚于指定批次")
            if not src.independent:
                sessions.add(event.get("session_id"))
                if len(sessions) > 1:
                    raise ValueError("实时输入来自不同会话，请选择会话或明确标记独立观测")
            if not timely(event, now, self.age_limit(key)):
                raise ValueError(f"输入 {key} 超出时效")
            source = self.plan.sources[src.node_id].source_id
            if self.snapshot["source_errors"].get(source):
                raise ValueError(f"来源 {source} 状态异常")
            values[key], refs[key] = self._value(key, event), input_reference(src.node_id, event)
            refs[key]["age_s"] = float(age(event, now))
            self.quality[key]["total"] += 1
            self.live_events[key] = event
        self._same_capture(refs)
        self.live_refs = refs
        yield now, values, refs
