"""酷原四级目录适配。优先按标准类型标识映射；外部标识带来源和层级前缀。"""

import time
from uuid import NAMESPACE_URL, uuid5

from ..alerts import AlarmRule
from ..core import TwinNode
from ..signals import LatestValue, SignalConfig
from ..state import ConnectionState, Discovery, ExternalBinding
from ..ontology import EntityType, TwinSchema
from .kuyuan_client import KuyuanClient

SOURCE = "kuyuan"
DEFAULT = TwinSchema(
    name="酷原设备模型",
    levels=(
        EntityType(type_id="system", name="系统", capabilities=("run_operation",)),
        EntityType(type_id="module", name="模块"),
        EntityType(type_id="device", name="设备", capabilities=("connection_status",)),
        EntityType(type_id="signal", name="测点", capabilities=("timeseries_signal",)),
    ),
)


def check_schema(schema: TwinSchema):
    """检查模板是否满足酷原四级目录及设备、测点的能力要求。"""
    standard = ("system", "module", "device", "signal")
    types = {level.type_id: level for level in schema.levels}
    # 旧库可能使用自定义的四级名称，仍按原顺序兼容。
    levels = [types[k] for k in standard] if set(standard) <= types.keys() else schema.levels[:4]
    if (len(levels) != 4 or any(t.capabilities.external_binding == "disabled" for t in levels)
            or levels[2].capabilities.connection_status == "disabled"
            or levels[3].capabilities.timeseries_signal == "disabled"):
        raise ValueError("酷原采集暂停，请检查目录类型、外部绑定、设备连接与测点时序能力")
    return levels


def translate(tree: dict, schema: TwinSchema) -> list[Discovery]:
    """把酷原目录转换成发现记录列表。必需字段缺失时拒绝整批，避免误判节点消失。"""
    levels = check_schema(schema)
    result = []
    branches = (
        ("systems", "system"),
        ("modules", "module"),
        ("devices", "device"),
        ("signals", "signal"),
    )

    def visit(parent: dict, parent_id: str | None, depth: int):
        """逐层转换目录条目，把父节点标识传给下一层并收集发现结果。"""
        children, kind = branches[depth]
        for raw in parent[children]:
            external = raw[kind + "Id"]
            key = f"{SOURCE}:{kind}:{external}"
            label = ("name", "name", "displayName", "label")[depth]
            node = TwinNode(
                node_id=key,
                parent_id=parent_id,
                type_id=levels[depth].type_id,
                name=raw.get(label) or external,
            )
            signal = None
            if depth == 3:
                signal = SignalConfig(unit=raw.get("unit") or "",
                                      value_type=raw.get("valueType") or "number")
            rules = ()
            if depth == 3 and raw.get("signal") == "is_lock":
                rule = AlarmRule(
                    rule_id="r" + uuid5(NAMESPACE_URL, key + "/lock").hex,
                    node_id=key, name="失锁", operator="eq", threshold=False,
                )
                rules = (rule,)
            result.append(Discovery(
                node=node,
                binding=ExternalBinding(source=SOURCE, external_id=external),
                signal=signal,
                connection=ConnectionState(online=raw["connectionState"] == "running")
                if depth == 2 else None,
                initial_rules=rules,
            ))
            if depth < 3:
                visit(raw, key, depth + 1)

    visit(tree, None, 0)
    return result


def collect(client: KuyuanClient, nodes: list[Discovery]) -> dict[str, LatestValue]:
    """按外部标识批量读取非波形测点，返回节点到观测值的映射，缺失的读数标为不可用。"""
    ids = {
        n.binding.external_id: n.node.node_id
        for n in nodes
        if n.signal and n.signal.value_type != "waveform"
    }
    items = {p["signalId"]: p for p in client.get_signals(list(ids))}
    now = time.time()
    result = {}
    for external, key in ids.items():
        p = items.get(external, {})
        quality = p.get("quality", "good")
        if not p.get("ok"):
            quality = "unavailable"
        elif p.get("stale"):
            quality = "stale"
        result[key] = LatestValue(
            value=p.get("value"),
            quality=quality,
            collected_at=now,
            source_at=str(p["at"]) if p.get("at") is not None else None,
        )
    return result
