"""由草稿构造可执行计算图。发布时和执行前都校验，禁止隐式写入或跨管道反馈。"""

from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter

from .operators import check_value, conversion, formula
from .pipeline import Algorithm, PARAMETERS, Pipeline, Source, Step, Write
from .signals import DataSpec


@dataclass
class Plan:
    flow: Pipeline
    steps: list[Step] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    ports: dict[str, dict[str, DataSpec]] = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    writes: dict = field(default_factory=dict)
    algorithms: dict[str, Algorithm] = field(default_factory=dict)
    constants: dict = field(default_factory=dict)
    functions: dict = field(default_factory=dict)
    dataset: Step | None = None
    action: Step | None = None
    leaves: list[str] = field(default_factory=list)
    labels: set = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)

    @property
    def order(self):
        return [step.id for step in self.steps]

    def input_specs(self, node):
        try:
            return {k: self.ports[link.node][link.port] for k, link in node.inputs.items()}
        except KeyError:
            raise ValueError("连线的上游输出端口不存在") from None

    def ancestors(self, node):
        """只跟随实际连入该节点的端口，不让旁支读数成为操作的授权依据。"""
        required = {link.node for link in node.inputs.values()}
        for step in reversed(self.steps):
            if step.id in required:
                required.update(link.node for link in step.inputs.values())
        return [step for step in self.steps if step.id in required]

    def bindings(self):
        """固定实际输入输出的声明。改名不影响流程，来源、类型及单位变化须重新发布。"""
        return {
            "ports": {k: {name: s.model_dump(mode="json") for name, s in ports.items()}
                      for k, ports in self.ports.items()},
            "signals": {key: dict(source_id=config.source_id, origin=config.origin,
                                  data_spec=config.spec.model_dump(mode="json"))
                        for key, config in (self.sources | self.writes).items()},
        }


def _match(source, target, port):
    # 标量可以无损提升精度。数组必须明确转换编码，不能原样重解释字节。
    wider = (not source.shape and source.value_type == "number" and target.dtype == "float64")
    if source.shape != target.shape or (source.dtype != target.dtype and not wider):
        raise ValueError(f"端口 {port} 的类型或形状不匹配，需要 {target.dtype}{list(target.shape)}")
    if target.unit != source.unit:
        raise ValueError(f"端口 {port} 单位不一致（{source.unit or '未定义'} → {target.unit or '未定义'}），请显式转换")
    if target.dimensions and target.dimensions != source.dimensions:
        raise ValueError(f"端口 {port} 维度顺序不一致")
    if target.semantic and target.semantic != source.semantic:
        raise ValueError(f"端口 {port} 数据语义不一致")


def _numeric(spec):
    if spec.value_type != "number":
        raise ValueError("需要数值标量")


def _number(unit):
    return DataSpec(dtype="float64", unit=unit)


def _signal(snapshot, key):
    config = snapshot["signals"].get(key)
    if not config or config.value_type == "waveform":
        raise ValueError(f"测点 {key} 不存在或不支持采样")
    return config


def _property(snapshot, params):
    node = next((n for n in snapshot["nodes"] if n.node_id == params.node_id), None)
    values = snapshot["property_values"].get(params.node_id, {})
    if not node or params.property_id not in values:
        raise ValueError("属性不存在或未填写")
    owner = snapshot["template"].get_type(node.type_id)
    definition = next(p for p in owner.properties if p.property_id == params.property_id)
    dtype = {"number": "float64", "boolean": "bool"}.get(definition.value_type, "string")
    return values[params.property_id], DataSpec(dtype=dtype, unit=definition.unit)


def _step(plan, node, snapshot, algorithms):
    p = plan.params[node.id] = PARAMETERS[node.op].model_validate(node.params)
    ports = plan.input_specs(node)
    op = node.op
    if any(link.node in plan.labels for link in node.inputs.values()) and op != "dataset":
        raise ValueError("标签仅允许直接连接到数据集，不能进入特征、算法或操作")
    if op in {"signal", "constant", "property"}:
        if ports:
            raise ValueError("输入源不能连接上游节点")
    elif op not in {"model", "formula", "dataset", "action"} and set(ports) != {"x"}:
        raise ValueError("请连接输入端口 x")
    x = ports.get("x")

    if op == "signal":
        config = _signal(snapshot, p.node_id)
        if config.origin == "truth" and p.role != "label":
            raise ValueError("仿真真值只能标记为历史标签")
        if p.role == "label":
            plan.labels.add(node.id)
        plan.sources[p.node_id] = config
        if p.aggregation != "last":
            _numeric(config.spec)
            return _number(config.spec.unit)
        return config.spec
    if op == "constant":
        dtype = {bool: "bool", str: "string"}.get(type(p.value), "float64")
        spec = p.data_spec or DataSpec(dtype=dtype, unit=p.unit)
        if spec.shape or spec.unit != p.unit:
            raise ValueError("常量需要与单位一致的标量定义")
        check_value(spec, p.value)
        plan.constants[node.id] = p.value
        return spec
    if op == "property":
        plan.constants[node.id], spec = _property(snapshot, p)
        return spec
    if op == "convert":
        _numeric(x)
        plan.functions[node.id] = conversion(x.unit, p.unit)
        return _number(p.unit)
    if op == "filter":
        _numeric(x)
        if p.min is None and p.max is None or p.min is not None and p.max is not None and p.min > p.max:
            raise ValueError("请指定有效过滤范围")
        return x
    if op == "formula":
        if not ports:
            raise ValueError("请连接至少一个公式变量")
        for port in ports.values():
            _numeric(port)
        plan.functions[node.id], dtype = formula(p.expression, ports)
        return DataSpec(dtype=dtype, unit=p.unit if dtype != "bool" else "")
    if op == "index":
        if not x.shape or len(x.shape) != len(p.indices) or any(i >= d for i, d in zip(p.indices, x.shape)):
            raise ValueError("索引须与数组维度数量相同且不能越界")
        return DataSpec(dtype=x.dtype, unit=x.unit)
    if op == "stats":
        if not x.shape:
            raise ValueError("统计输入必须是数组")
        return _number(x.unit)
    if op == "window":
        _numeric(x)
        if p.method == "stack":
            return DataSpec(dtype="float64", shape=(p.size,), unit=x.unit, dimensions=("time",))
        return _number(x.unit)
    if op == "model":
        algorithm = algorithms.get((p.model_id, p.version))
        if not algorithm:
            raise ValueError("算法版本不存在")
        if set(ports) != set(algorithm.inputs):
            raise ValueError("需要连接算法端口 " + "、".join(algorithm.inputs))
        for name, spec in algorithm.inputs.items():
            _match(ports[name], spec, name)
        plan.algorithms[node.id] = algorithm
        return algorithm.outputs
    if op == "write":
        target = _signal(snapshot, p.node_id)
        if target.source_id != "pipeline" or target.origin == "truth":
            raise ValueError("只能写入计算来源的非真值测点")
        if p.node_id in plan.writes:
            raise ValueError("不能重复写入同一个测点")
        _match(x, target.spec, p.node_id)
        plan.writes[p.node_id] = target
    if op == "dataset":
        if plan.dataset is not None or not ports or "timestamp" in ports:
            raise ValueError("每个流程只允许一个有输入的数据集，timestamp 为保留列")
        if p.columns is not None and (set(p.columns) != set(ports) or len(p.columns) != len(ports)):
            raise ValueError("列顺序必须恰好包含全部输入端口")
        plan.dataset = node
    if op == "action":
        if plan.action or not ports.keys() - {"allow"}:
            raise ValueError("每条流程仅允许一组设备操作，须至少一个操作参数")
        if "allow" in ports and ports["allow"].value_type != "boolean":
            raise ValueError("许可端口 allow 需要布尔量")
        if p.mode == "automatic" and "allow" not in ports:
            raise ValueError("自动模拟需要连接布尔许可端口 allow")
        plan.action = node
    return {}


def compile_plan(flow: Pipeline, snapshot, algorithms, *, operations=None) -> Plan:
    if not flow.nodes:
        raise ValueError("请至少添加一个流程节点")
    if flow.trigger.kind == "interval" and not flow.trigger.seconds:
        raise ValueError("请指定运行周期")
    if flow.trigger.kind == "capture" and not (flow.trigger.source_id and flow.trigger.capture_kind):
        raise ValueError("采集触发需指定采集来源和批次类型")
    nodes = {n.id: n for n in flow.nodes}
    dag = TopologicalSorter()
    used = set()
    for node in flow.nodes:
        parents = {item.node for item in node.inputs.values()}
        if parents - nodes.keys():
            raise ValueError(f"{node.id} 引用了已删除的节点")
        dag.add(node.id, *sorted(parents))
        used.update(parents)
    try:
        order = list(dag.static_order())
    except CycleError:
        raise ValueError("计算依赖存在循环，请检查连线") from None
    plan = Plan(flow)
    for key in order:
        node = nodes[key]
        plan.steps.append(node)
        try:
            spec = _step(plan, node, snapshot, algorithms)
            plan.ports[key] = {"value": spec} if isinstance(spec, DataSpec) else spec
        except (ValueError, OverflowError) as exc:
            raise ValueError(f"节点 {node.name or key}（{key}）：{exc}") from exc
    plan.leaves = [key for key in order if key not in used]
    if plan.labels - used:
        raise ValueError("标签必须连接到数据集")
    if plan.dataset and (plan.writes or plan.action or flow.trigger.kind != "manual"):
        raise ValueError("训练集流程应为手动运行，不允许写入测点或下发操作")
    if plan.writes.keys() & plan.sources.keys():
        raise ValueError("同一流程不能读写同一测点")
    if plan.action and operations is not None:
        operation = plan.params[plan.action.id].operation
        if operation not in operations:
            raise ValueError(f"当前仿真台不支持操作 {operation}")
        # 未声明或被窗口、公式消除的语义不能自动获得执行资格。
        for key, spec in plan.input_specs(plan.action).items():
            if key != "allow" and operations[operation].get(key) != spec:
                raise ValueError(f"操作 {operation} 的参数 {key} 须匹配声明的类型、形状、单位与语义")
    if plan.dataset and plan.labels:
        plan.warnings = _label_warnings(plan)
    return plan


def _label_warnings(plan):
    """可证明类别不相交时无需告警。普通同源标签还可能用于自监督任务。"""
    candidates = [plan.params[n.id] for n in plan.ancestors(plan.dataset)
                  if n.op == "signal" and n.id not in plan.labels]
    overlap = set()
    for key in plan.labels:
        label = plan.params[key]
        for feature in candidates:
            if feature.node_id != label.node_id:
                continue
            if feature.capture_kind and label.capture_kind and feature.capture_kind != label.capture_kind:
                continue
            if (feature.independent and label.capture_kind) or (label.independent and feature.capture_kind):
                continue
            overlap.add(label.node_id)
    return [f"测点 {k} 同时用于特征和标签，可能泄漏目标值，请核对采集批次与预测时刻" for k in sorted(overlap)]


def validate_publish(plan: Plan, others):
    """暂停仍占写权。只检查本图参与的冲突，旧库中的异常图可逐个修复。"""
    targets = plan.writes.keys()
    dependencies = {}
    for other in others:
        writes = [Write.model_validate(n.params).node_id for n in other.nodes if n.op == "write"]
        if not writes:
            continue
        inputs = {Source.model_validate(n.params).node_id for n in other.nodes if n.op == "signal"}
        for target in writes:
            if target in targets:
                raise ValueError(f"计算测点 {target} 已由另一已发布流程写入")
            dependencies.setdefault(target, set()).update(inputs)
    pending = set(plan.sources)
    visited = set()
    while pending:
        key = pending.pop()
        if key in targets:
            raise ValueError("流程之间存在循环计算依赖")
        visited.add(key)
        pending.update(dependencies.get(key, set()) - visited)
