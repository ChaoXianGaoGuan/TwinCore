"""酷原四级目录适配。仅按位置映射层级；外部标识带来源和层级前缀。"""

import time

from ..core import LatestValue, TwinNode
from ..ontology import EntityType, TwinSchema
from .kuyuan_client import KuyuanClient

SOURCE = "kuyuan"
DEFAULT = TwinSchema(
    name="酷原标准四级结构",
    levels=(
        EntityType(type_id="system", name="系统", capabilities=("run_operation",)),
        EntityType(type_id="module", name="模块"),
        EntityType(type_id="device", name="设备", capabilities=("connection_status",)),
        EntityType(type_id="signal", name="测点", capabilities=("timeseries_signal",)),
    ),
)


def check_schema(schema: TwinSchema):
    levels = schema.levels
    if (
        len(levels) != 4
        or "connection_status" not in levels[2].capabilities
        or "timeseries_signal" not in levels[3].capabilities
    ):
        raise ValueError(
            "酷原采集暂停：需要四级结构，第三级具有连接状态，第四级具有时序数据"
        )


def translate(tree: dict, schema: TwinSchema) -> list[TwinNode]:
    """缺少必需的目录字段视为请求失败，不把不完整响应解释为节点消失。"""
    check_schema(schema)
    result = []
    branches = (
        ("systems", "system"),
        ("modules", "module"),
        ("devices", "device"),
        ("signals", "signal"),
    )

    def visit(parent: dict, parent_id: str | None, depth: int):
        children, kind = branches[depth]
        for raw in parent[children]:
            external = raw[kind + "Id"]
            key = f"{SOURCE}:{kind}:{external}"
            label = ("name", "name", "displayName", "label")[depth]
            node = TwinNode(
                node_id=key,
                parent_id=parent_id,
                source=SOURCE,
                type_id=schema.levels[depth].type_id,
                external_id=external,
                name=raw.get(label) or external,
                unit=raw.get("unit") or "",
                value_type=raw.get("valueType") or "number",
                online=raw["connectionState"] == "running" if depth == 2 else None,
                alarm_when_false=depth == 3 and raw.get("signal") == "is_lock",
            )
            result.append(node)
            if depth < 3:
                visit(raw, key, depth + 1)

    visit(tree, None, 0)
    return result


def collect(client: KuyuanClient, nodes: list[TwinNode]) -> dict[str, LatestValue]:
    """波形仅发现。缺少的标量也要显式报告不可用，防止一直展示旧值。"""
    ids = {
        n.external_id: n.node_id
        for n in nodes
        if n.node_id.startswith("kuyuan:signal:") and n.value_type != "waveform"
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
