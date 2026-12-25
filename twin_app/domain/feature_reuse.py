"""从数据集中的历史流程版本提取特征，不依赖后来保存的草稿或当前发布版本。"""

from collections import defaultdict

from .operators import check_value
from .pipeline import Algorithm, Derive, Link, Pipeline, Source, Step
from .signals import DataSpec


def _constant(key, name, value, spec):
    if spec.shape:
        raise ValueError(f"端口 {name} 是数组，请连接数据集特征")
    try:
        check_value(spec, value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"端口 {name} 的常量不符合 {spec.dtype} 声明") from exc
    params = dict(value=value, unit=spec.unit)
    if spec.dtype not in ("float64", "bool", "string") or spec.semantic:
        params["data_spec"] = spec.model_dump(mode="json")
    return Step(id=key, name=name, op="constant", params=params)


def _layout(nodes):
    """从最终模型向上游分层，短支路与长支路的末端对齐，按输入端口顺序排布。"""
    by_id = {node.id: node for node in nodes}
    distance = defaultdict(int)
    for node in reversed(nodes):
        for link in node.inputs.values():
            distance[link.node] = max(distance[link.node], distance[node.id] + 1)
    right = max(distance.values(), default=0)
    positions, bottom = {}, defaultdict(lambda: 32)
    next_leaf = 32

    def place(key):
        nonlocal next_leaf
        if key in positions:
            return positions[key]["y"]
        node = by_id[key]
        column = right - distance[key]
        parents = [place(v.node) for v in node.inputs.values()]
        if parents:
            y = (min(parents) + max(parents)) / 2 - 12 * (len(parents) - 1)
        else:
            y = next_leaf
            next_leaf += 140
        y = max(y, bottom[column])
        positions[key] = dict(x=40 + column * 252, y=y)
        bottom[column] = y + 110 + 24 * max(1, len(parents))
        return y

    place(nodes[-1].id)
    return [node.model_copy(update=positions[node.id]) for node in nodes]


def _input_warnings(manifest, nodes):
    """老包可继续读，不能把曾经碰巧同批视为以后始终同批。"""
    if "warnings" not in manifest and manifest.get("labels"):
        yield "旧数据集未记录同源标签检查，请核对训练特征和标签来源"
    bindings = manifest["trace"]["bindings"]["signals"]
    groups = defaultdict(list)
    for node in nodes:
        if node.op == "signal":
            source = Source.model_validate(node.params)
            if source.capture_kind:
                group = bindings[source.node_id]["source_id"], source.capture_kind
                groups[group].append(source)
    for (origin, kind), sources in groups.items():
        if len({src.node_id for src in sources}) > 1 and not all(src.same_capture for src in sources):
            yield (f"{origin} 的 {kind} 输入没有全部要求同批，实时取最新值可能跨批。"
                   "若需要同批，请指定采集批次或为相关测点勾选要求同批采集")


def derive(manifest: dict, algorithm: Algorithm, selection: Derive, flow_id: str):
    graph = Pipeline.model_validate(manifest["pipeline"])
    dataset = next(node for node in graph.nodes if node.op == "dataset")
    original = {node.id: node for node in graph.nodes}
    assigned = selection.mapping.keys() | selection.constants.keys()
    if assigned - algorithm.inputs.keys() or selection.mapping.keys() & selection.constants.keys():
        raise ValueError("端口名不存在或重复指定了特征和常量")
    if not algorithm.inputs.keys() - selection.constants.keys():
        raise ValueError("请至少复用一个数据集特征")
    used = set(original)
    inputs, constants, warnings = {}, [], []

    def next_key(prefix):
        key = prefix
        suffix = 0
        while key in used:
            suffix += 1
            key = f"{prefix}_{suffix}"
        used.add(key)
        return key

    for port, spec in algorithm.inputs.items():
        name = selection.mapping.get(port, port)
        if port in manifest.get("features", []) and (port in selection.constants or name != port):
            choice = "常量" if port in selection.constants else f"特征 {name}"
            warnings.append(f"端口 {port} 已改用{choice}，请核对与训练时同名特征的含义是否一致")
        if port in selection.constants:
            item = _constant(next_key("setting"), port, selection.constants[port], spec)
            constants.append(item)
            inputs[port] = Link(node=item.id)
            continue
        link = dataset.inputs.get(name)
        if not link:
            raise ValueError(f"请为算法输入 {port} 选择特征或指定标量常量")
        if (name in manifest.get("labels", []) or original[link.node].params.get("role") == "label"):
            raise ValueError(f"训练标签 {name} 不能接入推理端口")
        inputs[port] = link

    keep = {v.node for v in inputs.values() if v.node in original}
    order = manifest["trace"]["order"]
    for key in reversed(order):
        if key in keep:
            keep.update(link.node for link in original[key].inputs.values())
    source_nodes = []
    opts = manifest["options"]
    for key in order:
        if key not in keep:
            continue
        item = original[key]
        if item.op == "property":
            # 训练时的静态量必须复用原值，不能悄悄变成实例当前的配置。
            spec = DataSpec.model_validate(manifest["trace"]["bindings"]["ports"][key]["value"])
            item = _constant(key, item.name or key, manifest["trace"]["constants"][key], spec)
            warnings.append(f"{item.name} 已转换为导出当时的常量，请核对是否继续使用")
        if item.op == "signal" and opts.get("max_age_s") is not None:
            age = Source.model_validate(item.params).max_age_s
            limit = min(age, opts["max_age_s"]) if age is not None else opts["max_age_s"]
            item = item.model_copy(update={"params": dict(item.params, max_age_s=limit)})
        source_nodes.append(item)
    warnings.extend(_input_warnings(manifest, source_nodes))
    if opts.get("step_s") or opts.get("anchor") or opts.get("fill") == "forward":
        warnings.append("已复用特征变换。训练时的时间网格、基准测点及填充依赖历史区间，实时运行前请核对时钟和触发方式")
    if any(node.op == "signal" and node.params.get("aggregation", "last") != "last" for node in source_nodes):
        warnings.append("实时模式取实际观测，不会重复历史时间桶内的聚合，请核对采样频率和特征定义")
    model = Step(id=next_key("inference"), name=algorithm.name, op="model", inputs=inputs,
                 params=dict(model_id=algorithm.id, version=algorithm.version))
    draft = Pipeline(id=flow_id, name=f"{algorithm.name} · 推理"[:120],
                     description=f"特征来自数据集 {manifest['dataset_id']}，训练流程 {graph.id} v{graph.version}",
                     nodes=_layout([*source_nodes, *constants, model]))
    return draft, warnings
