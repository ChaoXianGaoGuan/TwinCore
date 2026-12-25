"""逐行执行已校验的流程。纯计算不修改服务，预览与回放不会触碰写入或操作回调。"""

import struct
import time
from collections import deque
from uuid import uuid4

from ..domain.archive import SampleInput
from ..domain.operators import at, check_value, elements, summarize, to_wire
from .flow_inputs import InputRows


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
    sources = {n.id: inputs.live_refs[n.id] for n in plan.ancestors(plan.action) if n.op == "signal"}
    now = time.time()
    context = dict(session_id=inputs.session_id, capture_id=inputs.opts.capture_id, run_id=run_id,
                   parameter_specs={key: specs[key].model_dump(mode="json") for key in parameters})
    state = "simulated"
    reason = ""
    if not args.get("allow", True) or any(v is None for v in args.values()):
        state, reason = "rejected", "许可未通过或参数缺失"
    elif simulation:
        if not capture or not inputs.session or inputs.session["status"] != "active":
            state, reason = "rejected", "模拟操作需要指定活动会话的采集批次"
        elif not sources or any(v.get("session_id") != inputs.session_id for v in sources.values()):
            state, reason = "rejected", "模拟输入须来自同一会话"
        elif not any(v.get("capture_id") == inputs.opts.capture_id for v in sources.values()):
            state, reason = "rejected", "模拟操作需要本批次的输入依据"
        else:
            state = "pending"
    max_age = 30 if p.mode == "automatic" else 300
    expires = now + max_age
    for key, value in sources.items():
        observed = value["source_at"] if value["source_at"] is not None else value["collected_at"]
        limit = min(max_age, inputs.sources[key].max_age_s or max_age, inputs.opts.max_age_s or max_age)
        expires = min(expires, observed + limit)
        if state == "pending" and observed > now:
            state, reason = "rejected", "模拟输入时间超前，请检查时钟"
    if state == "pending" and expires < now:
        state, reason = "rejected", "模拟操作输入已过期"
    return dict(id="act_" + uuid4().hex, run_id=run_id, operation=p.operation,
                parameters=parameters, status=state, mode=p.mode, created_at=now, expires_at=expires,
                result=None, error=reason, context=context)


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
    inputs = InputRows(reads, snapshot, plan, opts, check, detail)
    live = opts.mode == "live"
    stream = inputs.live() if live else inputs.history()
    specs = plan.input_specs(plan.dataset) if plan.dataset else {}
    action, writes = None, {}
    skipped = 0
    for i, (stamp, source, refs) in enumerate(stream):
        if preview and i >= 50:
            detail["logs"].append("试运行仅处理前 50 个时间点")
            break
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
        if any(v is None for v in fields.values()):
            if opts.missing == "fail" or live:
                raise ValueError(f"输出含缺失值，时间 {stamp}。请检查过滤范围、输入和窗口长度")
            if opts.missing == "drop":
                skipped += 1
                continue
        if writer:
            windows = {k: dict(start=v[0], end=v[-1], count=len(v))
                       for k, v in inputs.window_times.items() if v}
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
        raise ValueError("没有可输出的样本，请检查时间范围、会话和缺失值策略")
    check()
    if not live or preview:
        writes = {}
        detail["logs"].append("只读计算，未写入测点或执行设备操作")
    batch = {}
    now = time.time()
    for key, value in writes.items():
        if value is None:
            raise ValueError("不发布不完整的计算结果")
        # 重算指定帧时，以该帧为结果的源时间，防止把旧估计伪装成当下的新观测。
        batch[key] = SampleInput(value=to_wire(plan.writes[key].spec, value),
                                 source_at=inputs.capture["ended_at"] if inputs.capture else None, collected_at=now,
                                 observation_id=summary["id"])
    dataset = None
    if writer:
        dataset = writer.publish(plan, summary, detail, specs, check)
        summary["dataset_id"] = dataset[0]["id"]
    return batch, dataset, action
