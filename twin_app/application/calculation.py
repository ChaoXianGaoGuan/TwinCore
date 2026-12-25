"""逐行执行已校验的流程。纯计算不修改服务，预览与回放不会触碰写入或操作回调。"""

import struct
import time
from collections import deque
from itertools import islice
from uuid import uuid4

from ..domain.archive import SampleInput
from ..domain.operators import at, check_value, elements, summarize, to_wire
from .flow_evidence import RowEvidence, branch_inputs, derivation, future
from .flow_history import HistoryInputs
from .flow_inputs import LiveInputs
from .flow_time import deadline, observed_at


def _display(spec, value):
    if isinstance(value, bytes):
        return dict(dtype=spec.dtype, shape=list(spec.shape), nbytes=len(value))
    return value


def _warm_window(plan, node, rows, size):
    """按相同的纯变换重算实存样本，预热过程不重复调用外部服务。"""
    upstream = plan.ancestors(node)
    if any(item.op in ("model", "window") for item in upstream):
        raise ValueError("外部算法或另一窗口之后的多行窗口需要历史模式")
    keys = [item.id for item in upstream if item.op == "signal"]
    values, refs = [], []
    for output, point in rows.previous(keys, size - 1):
        for item in upstream:
            if item.op == "signal":
                continue
            args = {k: output[link.node] for k, link in item.inputs.items()}
            output[item.id] = _compute(plan, item, args, rows, None, None)
        value = output[node.inputs["x"].node]
        if value is None:
            break
        values.append(value)
        refs.append(point)
    rows.windows[node.id] = deque(reversed(values), maxlen=size)
    rows.trace.setdefault("warmup", {})[node.id] = refs[::-1]


def _compute(plan, node, args, rows, infer, context):
    params = plan.params[node.id]
    op = node.op
    x = args.get("x")
    if op == "window":
        if context["mode"] == "live" and params.size > 1:
            _warm_window(plan, node, rows, params.size)
        queue = rows.windows.setdefault(node.id, deque(maxlen=params.size))
        times = rows.window_times.setdefault(node.id, deque(maxlen=params.size))
        if x is None:
            queue.clear()
            times.clear()
        else:
            queue.append(x)
            times.append(context["timestamp"])
        if len(queue) < params.size:
            return None
        if params.method == "stack":
            return struct.pack(f"<{len(queue)}d", *queue)
        return summarize(params.method, queue)
    if any(v is None for v in args.values()):
        return None
    if op in ("property", "constant"):
        return plan.constants[node.id]
    if op == "convert":
        scale, offset = plan.functions[node.id]
        return x * scale + offset
    if op == "filter":
        if (params.min is not None and x < params.min) or (params.max is not None and x > params.max):
            return None
        return x
    if op == "formula":
        return plan.functions[node.id](args)
    if op == "index":
        return at(plan.input_specs(node)["x"], x, params.indices)
    if op == "stats":
        return summarize(params.method, elements(plan.input_specs(node)["x"], x))
    if op == "model":
        return infer.call(plan.algorithms[node.id], args, context)
    raise ValueError("未知的计算类型")


def _row(plan, source_values, rows, infer, context):
    outputs, fields, display, writes, operation = {}, {}, {}, {}, None
    for node in plan.steps:
        key, op = node.id, node.op
        rows.check()
        args = {name: outputs[link.node][link.port] for name, link in node.inputs.items()}
        ports = plan.ports[key]
        if not ports:
            if op == "dataset":
                fields = {name: args[name] for name in (plan.params[key].columns or args)}
            elif op == "write":
                writes[plan.params[key].node_id] = args["x"]
            elif op == "action":
                operation = args
            if not plan.dataset:
                for name, val in args.items():
                    if name != "allow":
                        fields[key if name == "x" else f"{key}.{name}"] = val
            display[key] = {k: _display(spec, args[k]) for k, spec in plan.input_specs(node).items()}
            continue
        try:
            if op == "signal":
                result = source_values[key]
            else:
                result = _compute(plan, node, args, rows, infer, context)
            values = result if op == "model" and result is not None else dict.fromkeys(ports, result)
            if op != "signal":
                stat = rows.quality[key]
                stat["total"] += 1
                stat["missing"] += int(result is None)
                stat["invalid"] += int(op == "filter" and result is None and args["x"] is not None)
            for port, spec in ports.items():
                if values[port] is not None:
                    check_value(spec, values[port])
            outputs[key] = values
            display[key] = {port: _display(ports[port], v) for port, v in values.items()}
            if not plan.dataset and key in plan.leaves:
                for port, value in values.items():
                    fields[key if port == "value" else f"{key}.{port}"] = value
        except (ArithmeticError, ValueError, TypeError) as exc:
            raise ValueError(f"节点 {node.name or key}（{key}）计算失败：{exc}") from exc
    return fields, display, writes, operation


def _action(plan, args, inputs, run_id, simulation):
    p = plan.params[plan.action.id]
    specs = plan.input_specs(plan.action)
    parameters = {k: to_wire(specs[k], v) for k, v in args.items() if k != "allow"}
    capture = inputs.capture
    tick = time.monotonic()
    now = time.time()
    max_age = 30 if p.mode == "automatic" else 300
    expires = deadline(now, max_age)
    captures = set()
    same_session = True
    ahead = capture is not None and capture["ended_at"] > now
    for key, ref, current in branch_inputs(plan, plan.action, inputs):
        # 所有预热样本都消耗有效期；只有各路当前证据需要在确认时复核仍是最新批次。
        if current and ref["capture_id"]:
            captures.add(ref["capture_id"])
        if ref["session_id"] != inputs.session_id or key in inputs.derived:
            same_session = False
        ahead = ahead or future(ref, now)
        limit = min(max_age, inputs.age_limit(key) or max_age)
        expires = min(expires, deadline(observed_at(ref), limit))
    context = dict(session_id=inputs.session_id, capture_id=inputs.opts.capture_id, run_id=run_id,
                   evidence_capture_ids=sorted(captures),
                   parameter_specs={key: specs[key].model_dump(mode="json") for key in parameters})
    state = "simulated"
    reason = ""
    if not args.get("allow", True) or any(v is None for v in args.values()):
        state, reason = "rejected", "许可未通过或参数缺失"
    elif simulation:
        if not capture or not inputs.session or inputs.session["status"] != "active":
            state, reason = "rejected", "模拟操作需要指定活动会话的采集批次"
        elif not same_session:
            state, reason = "rejected", "模拟输入须为同一会话的原始证据"
        elif inputs.opts.capture_id not in captures:
            state, reason = "rejected", "模拟操作需要本批次的输入依据"
        elif ahead:
            state, reason = "rejected", "模拟输入时间超前，请检查时钟"
        elif expires < now:
            state, reason = "rejected", "模拟操作输入已过期"
        else:
            state = "pending"
    item = dict(id="act_" + uuid4().hex, run_id=run_id, operation=p.operation,
                parameters=parameters, status=state, mode=p.mode, created_at=now, expires_at=expires,
                result=None, error=reason, context=context)
    if state == "pending":
        # 只在本进程等待确认期间有效，墙钟回拨不能延长这段时间。
        item["_deadline"] = tick + (expires - now)
    return item


def evaluate(plan, opts, summary, detail, *, snapshot, reads, inference, writer,
             simulate, preview, check):
    if any(node.op == "property" for node in plan.steps):
        if opts.mode == "replay":
            raise ValueError("静态属性没有历史版本，回放请用有观测时间的测点或指定常量")
        if opts.mode == "history":
            detail["logs"].append("实例属性采用本次运行开始时的快照，实际值见计算依据")
    trace = detail["trace"]
    trace.update(order=plan.order, bindings=plan.bindings(), constants=plan.constants,
                 algorithms={k: {"id": a.id, "version": a.version} for k, a in plan.algorithms.items()})
    detail["quality"] = {key: dict(total=0, missing=0, invalid=0, filled=0)
                         for key, ports in plan.ports.items() if ports}
    live = opts.mode == "live"
    input_type = LiveInputs if live else HistoryInputs
    inputs = input_type(reads, snapshot, plan, opts, check, detail)
    # 取到下一行时选样统计已发生变化，因此必须在迭代器外限流。
    stream = islice(inputs, 50) if preview else inputs
    specs = plan.input_specs(plan.dataset) if plan.dataset else {}
    action, writes = None, {}
    evidence = RowEvidence(plan, writer, trace)
    skipped = 0
    for i, (stamp, source, refs) in enumerate(stream):
        if preview and i == 49:
            detail["logs"].append("试运行最多处理前 50 个时间点")
        if plan.algorithms and i >= 10000:
            raise ValueError("单次模型回放最多 10000 个时间点，请分段执行")
        check()
        context = dict(timestamp=stamp, mode=opts.mode, preview=preview, run_id=summary["id"])
        if live:
            trace["inputs"] = refs
        fields, display, writes, operation = _row(plan, source, inputs, inference, context)
        detail["outputs"] = display
        if not detail["columns"]:
            detail["columns"] = ["timestamp", *fields.keys()]
            if writer:
                writer.writer.writerow(detail["columns"])
        incomplete = any(v is None for v in fields.values())
        if writer or (not live and len(detail["rows"]) < 50):
            windows = evidence.record(i + 1, stamp, refs, inputs.window_times,
                                      dropped=incomplete and opts.missing == "drop")
        if incomplete:
            if opts.missing == "fail" or live:
                raise ValueError(f"输出含缺失值，时间 {stamp}。请检查过滤范围、输入和窗口长度")
            if opts.missing == "drop":
                skipped += 1
                continue
        if writer:
            line = writer.write(stamp, fields, specs, refs, windows)
        else:
            line = [stamp, *[_display(specs.get(name), value) if name in specs else
                              (dict(nbytes=len(value)) if isinstance(value, bytes) else value)
                              for name, value in fields.items()]]
        if len(detail["rows"]) < 50:
            detail["rows"].append(line)
        summary["row_count"] += 1
        if operation is not None and live:
            action = _action(plan, operation, inputs, summary["id"], simulate and not preview)
    if skipped:
        detail["logs"].append(f"已丢弃 {skipped} 行不完整数据")
    trace["dropped_rows"] = skipped
    if not summary["row_count"]:
        if opts.anchor and not skipped:
            raise ValueError("没有有效的基准测点观测，请检查时间范围、会话和输入时效")
        raise ValueError("没有可输出的样本，请检查时间范围、会话和缺失值策略")
    check()
    if not live or preview:
        writes = {}
        detail["logs"].append("只读计算，未写入测点或执行设备操作")
    batch = {}
    now = time.time()
    for node in plan.steps:
        if node.op != "write" or not writes:
            continue
        key = plan.params[node.id].node_id
        value = writes[key]
        if value is None:
            raise ValueError("不发布不完整的计算结果")
        info = derivation(plan, node, inputs, now)
        trace.setdefault("derivations", {})[key] = info
        batch[key] = SampleInput(value=to_wire(plan.writes[key].spec, value),
                                 source_at=info["source_at"], collected_at=now,
                                 observation_id=summary["id"])
    dataset = None
    if writer:
        dataset = writer.publish(plan, summary, detail, specs, check)
        summary["dataset_id"] = dataset[0]["id"]
    return batch, dataset, action
