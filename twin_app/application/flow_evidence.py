"""从实际连线和已消费的窗口成员计算证据，不让其他分支的时间或批次成为操作依据。"""

import json

from .flow_time import deadline, observed_at


def input_reference(node_id, event):
    sample = event["sample"]
    resource = sample["value"] if isinstance(sample["value"], dict) else {}
    ref = dict(node_id=node_id, archive_seq=event["seq"] if event.get("archived") else None,
               sample_seq=None if event.get("archived") else event["seq"],
               source_id=sample["source_id"], origin=sample.get("origin"),
               resource_id=resource.get("resource_id"),
               capture_id=sample.get("capture_id"), observation_id=sample.get("observation_id"),
               source_at=sample.get("source_at"), collected_at=sample["collected_at"],
               recorded_at=event.get("recorded_at"), quality=sample["quality"],
               session_id=event.get("session_id"), kind=event.get("kind"), ended_at=event.get("ended_at"))
    if "first_collected_at" in sample:
        ref["first_collected_at"] = sample["first_collected_at"]
    if event.get("derivation"):
        ref["derivation"] = event["derivation"]
    return ref


class RowEvidence:
    """训练包按计算行流式落地。无训练包时只解释预览行，避免窗口展开压垮运行记录。"""

    def __init__(self, plan, writer, trace):
        self.has_windows = any(node.op == "window" for node in plan.steps)
        self.writer, self.trace = writer, trace
        self.remaining_refs = 10_000
        self.remaining_bytes = 8 * 1024 * 1024

    def record(self, index, stamp, refs, times, *, dropped):
        windows = {key: dict(start=t[0], end=t[-1], count=len(t)) for key, t in times.items() if t}
        if self.writer:
            if self.has_windows:
                # drop 只删除输出行，不能抹去后续窗口依赖的观测。
                self.writer.evidence(index, stamp, refs, windows)
            return windows
        self.remaining_refs -= max(1, sum(len(ref.get("observations", (ref,))) for ref in refs.values()))
        if self.remaining_refs >= 0 and self.remaining_bytes > 0:
            entry = dict(index=index, timestamp=stamp, inputs=refs, windows=windows, dropped=dropped)
            self.remaining_bytes -= len(json.dumps(entry, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if self.remaining_bytes >= 0:
                self.trace.setdefault("evidence", []).append(entry)
                return
        self.trace["evidence_truncated"] = True


def branch_inputs(plan, target, rows):
    for step in plan.ancestors(target):
        if step.op == "signal":
            yield step.id, rows.live_refs[step.id], True
        if step.op == "window":
            for point in rows.trace.get("warmup", {}).get(step.id, ()):
                for key, ref in point.items():
                    yield key, ref, False


def future(ref, now):
    return (observed_at(ref) > now or ref["collected_at"] > now
            or ref["ended_at"] is not None and ref["ended_at"] > now)


def derivation(plan, node, rows, now):
    """派生读数保留支撑批次，绝不写成任一原始批次的成员。"""
    sessions, support = set(), set()
    first = measured = last = latest_seq = expiry = None
    if rows.capture and rows.capture["ended_at"] > now:
        raise ValueError("采集批次时间超前，不能发布实时结果")
    for key, ref, _ in branch_inputs(plan, node, rows):
        if future(ref, now):
            raise ValueError(f"输入 {key} 时间超前，不能发布实时结果")
        if not rows.sources[key].independent:
            sessions.add(ref["session_id"])
        if ref["capture_id"]:
            support.add(ref["capture_id"])
        upstream = ref.get("derivation", {})
        support.update(upstream.get("support_capture_ids", ()))
        stamp = upstream.get("measured_at", observed_at(ref))
        earliest = upstream.get("oldest_at", stamp)
        first = earliest if first is None else min(first, earliest)
        measured = stamp if measured is None else max(measured, stamp)
        # 归档按批次结束时刻对齐。不同帧可复用同一测量时刻，重算旧帧不能覆盖新帧。
        event_at = ref["ended_at"] if ref["ended_at"] is not None else observed_at(ref)
        seq = upstream.get("latest_capture_seq", ref["archive_seq"])
        if last is None or event_at > last:
            last, latest_seq = event_at, seq
        elif event_at == last and seq is not None and (latest_seq is None or seq > latest_seq):
            latest_seq = seq
        limit = rows.age_limit(key)
        own = deadline(stamp, limit) if limit is not None else None
        expiry = min((t for t in (expiry, own, upstream.get("expires_at")) if t is not None), default=None)
    if len(sessions) > 1:
        raise ValueError("写入分支包含不同会话的输入")
    if last is None:
        # 纯常量或属性没有测量时间。沿用显式批次的时间，其他情况记录本次计算时间。
        first = measured = last = rows.capture["ended_at"] if rows.capture else now
    if expiry is not None and expiry < last:
        raise ValueError("部分输入在结果对应时刻已超出时效，不能发布计算读数")
    return dict(session_id=next(iter(sessions), None), support_capture_ids=sorted(support),
                source_at=last, latest_capture_seq=latest_seq, measured_at=measured, oldest_at=first,
                expires_at=expiry)
