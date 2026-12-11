"""
第 4 层：酷原外部数据源连接器（KuyuanConnector）。

架构定位（所有“酷原专属逻辑”的唯一隔离区）：
- 整个 twin_app 里，只有 client.py（HTTP 协议通信）和本文件认识“酷原”两个字；
- 它对 TwinCore 中枢只干两件标准事情：
    1. sync_nodes()   : 拉酷原 /api/v2/twin -> 按同构映射调用 core.upsert_node(...) 自动建好 208 个对象；
    2. poll_signals() : 拉酷原 /api/v2/signals -> 调用 1 次 core.update_properties_batch(...) 灌入实时读数；
- 未来接入真空系统或荧光相机时，只需要在旁边新建一个 vacuum_connector.py，
  同样调用 core.upsert_node() 和 core.update_properties_batch()，
  中枢、告警引擎、数据库存储、前端网页全部一行代码不用改！

运行自检（需要 8790 模拟器正在运行）：
    .venv\\Scripts\\python.exe -m twin_app.kuyuan_connector
"""

from __future__ import annotations

import time
from typing import Any, Mapping

from twin_app.client import KuyuanClient
from twin_app.core import PropertiesBatchUpdatedEvent, TwinCore
from twin_app.ontology import (
    CAP_CONNECTION_STATUS,
    CAP_RUN_OPERATION,
    CAP_TIMESERIES_SIGNAL,
    EntityType,
    TwinSchema,
    validate_chain_isomorphism,
)

# 酷原对外 API 的四级结构约定（从顶到底）
KUYUAN_LEVELS = ("system", "module", "device", "signal")

# 酷原连接器对用户模板的能力要求：设备层必须能查在线状态，测点层必须能采时序数据
KUYUAN_REQUIRED_CAPS: dict[str, tuple[str, ...]] = {
    "device": (CAP_CONNECTION_STATUS,),
    "signal": (CAP_TIMESERIES_SIGNAL,),
}

# 默认内置的酷原四级模板（开箱即用，用户无需手工配置即可直接启动）
DEFAULT_KUYUAN_SCHEMA = TwinSchema(
    schema_id="kuyuan-default-4level",
    name="酷原标准四级模板（系统 → 模块 → 设备 → 测点）",
    types=(
        EntityType("system", "系统", parent_type_id=None, capabilities=(CAP_RUN_OPERATION,)),
        EntityType("module", "模块", parent_type_id="system", capabilities=()),
        EntityType("device", "设备", parent_type_id="module", capabilities=(CAP_CONNECTION_STATUS,)),
        EntityType("signal", "测点", parent_type_id="device", capabilities=(CAP_TIMESERIES_SIGNAL,)),
    ),
)

DEFAULT_KUYUAN_MAPPING: dict[str, str] = {
    "system": "system",
    "module": "module",
    "device": "device",
    "signal": "signal",
}


def validate_kuyuan_mapping(schema: TwinSchema, mapping: Mapping[str, str]) -> None:
    """复用 ontology.py 的通用链式同构校验器，检查用户模板是否与酷原 4 层同构。"""
    validate_chain_isomorphism(
        schema=schema,
        source_levels=KUYUAN_LEVELS,
        mapping=mapping,
        required_capabilities=KUYUAN_REQUIRED_CAPS,
        require_root_top=True,
    )


class KuyuanConnector:
    """
    酷原设备连接器：负责把 8790 模拟器（或真机 8871）的数据“翻译并灌入” TwinCore 中枢。
    """

    def __init__(
        self,
        client: KuyuanClient,
        core: TwinCore,
        mapping: Mapping[str, str] = DEFAULT_KUYUAN_MAPPING,
        tree_refresh_sec: float = 30.0,
    ) -> None:
        self.client = client
        self.core = core
        self.tree_refresh_sec = tree_refresh_sec

        # 校验当前中枢的图纸与映射是否同构
        validate_kuyuan_mapping(core.schema, mapping)
        self.mapping: dict[str, str] = dict(mapping)

        # 仅记录“归本连接器管辖”的标量测点 ID（多数据源共存时绝不串台）
        self.scalar_signal_ids: list[str] = []
        self._last_raw_tree: dict[str, Any] = {"systems": []}
        self.last_sync_at: float = 0.0

    def set_mapping(self, mapping: Mapping[str, str]) -> None:
        """更新映射表（必须先通过与当前中枢图纸的同构校验）。"""
        validate_kuyuan_mapping(self.core.schema, mapping)
        self.mapping = dict(mapping)

    def _ingest_raw_tree(self, raw_tree: dict[str, Any], ts: float) -> int:
        """
        核心翻译步骤：把酷原 /api/v2/twin 原始 JSON 按 mapping 逐级调用 core.upsert_node() 写入中枢。
        返回本次同步进中枢的节点总数。
        """
        sys_type = self.mapping["system"]
        mod_type = self.mapping["module"]
        dev_type = self.mapping["device"]
        sig_type = self.mapping["signal"]

        scalar_ids: list[str] = []
        seen_ids: set[str] = set()
        node_specs: list[dict[str, Any]] = []

        for sys_obj in raw_tree.get("systems", []):
            sys_id = sys_obj["systemId"]
            sys_name = sys_obj.get("name") or sys_id
            node_specs.append(
                {
                    "nodeId": sys_id,
                    "typeId": sys_type,
                    "name": sys_name,
                    "parentId": None,
                    "attributes": {"source": "kuyuan"},
                }
            )
            seen_ids.add(sys_id)

            for mod_obj in sys_obj.get("modules", []):
                mod_id = mod_obj["moduleId"]
                mod_name = mod_obj.get("name") or mod_id
                node_specs.append(
                    {
                        "nodeId": mod_id,
                        "typeId": mod_type,
                        "name": mod_name,
                        "parentId": sys_id,
                        "attributes": {"source": "kuyuan", "template": mod_obj.get("template", "")},
                    }
                )
                seen_ids.add(mod_id)

                for dev_obj in mod_obj.get("devices", []):
                    dev_id = dev_obj["deviceId"]
                    dev_name = dev_obj.get("displayName") or dev_id
                    node_specs.append(
                        {
                            "nodeId": dev_id,
                            "typeId": dev_type,
                            "name": dev_name,
                            "parentId": mod_id,
                            "attributes": {
                                "source": "kuyuan",
                                "driver": dev_obj.get("driver", ""),
                                "connectionState": dev_obj.get("connectionState", "unknown"),
                                "group": dev_obj.get("group", ""),
                                "pathLabel": f"{sys_name} / {mod_name}",
                            },
                        }
                    )
                    seen_ids.add(dev_id)

                    for sig_obj in dev_obj.get("signals", []):
                        sig_id = sig_obj["signalId"]
                        data_type = sig_obj.get("dataType", "scalar")
                        node_specs.append(
                            {
                                "nodeId": sig_id,
                                "typeId": sig_type,
                                "name": sig_obj.get("label") or sig_obj.get("signal") or sig_id,
                                "parentId": dev_id,
                                "attributes": {
                                    "source": "kuyuan",
                                    "deviceId": dev_id,
                                    "signal": sig_obj.get("signal", ""),
                                    "unit": sig_obj.get("unit", ""),
                                    "dataType": data_type,
                                    "valueType": sig_obj.get("valueType", "number"),
                                    "precision": sig_obj.get("precision"),
                                    "enum": sig_obj.get("enum", []),
                                },
                            }
                        )
                        seen_ids.add(sig_id)
                        # 常规高频轮询只采标量测点（波形测点按需单点拉取）
                        if data_type == "scalar":
                            scalar_ids.append(sig_id)

        # 一次性批量写入中枢（仅变化节点会触发 1 条 NodesBatchUpsertedEvent 与 1 次 SQLite 事务）
        self.core.upsert_nodes_batch(node_specs, ts=ts)
        count = len(node_specs)

        # ---- 幽灵节点对账清理（只对比 source=='kuyuan'，绝不误删人工节点或其他连接器节点） ----
        if seen_ids:
            existing_kuyuan_ids = self.core.find_node_ids_by_source("kuyuan")
            ghost_ids = existing_kuyuan_ids - seen_ids
            for gid in list(ghost_ids):
                # 因为级联删除可能已顺手删掉子孙节点，这里先确认仍存在再删
                if self.core.get_node(gid) is not None:
                    self.core.delete_node(gid, ts=ts)

        self.scalar_signal_ids = scalar_ids
        return count

    def sync_nodes(self) -> int:
        """从酷原 API 拉取最新目录树，并自动同步建节点进 TwinCore 中枢。"""
        now = time.time()
        raw_tree = self.client.get_twin_tree()
        self._last_raw_tree = raw_tree
        count = self._ingest_raw_tree(raw_tree, ts=now)
        self.last_sync_at = now
        return count

    def resync_from_cache(self) -> int:
        """当用户切换了自定义模板时，直接用内存缓存的原始目录重新灌入中枢（无需重拉网络）。"""
        if not self._last_raw_tree.get("systems"):
            return 0
        return self._ingest_raw_tree(self._last_raw_tree, ts=time.time())

    def poll_signals(self) -> PropertiesBatchUpdatedEvent:
        """
        批量拉取归本连接器管辖的标量测点，并调用 1 次 core.update_properties_batch() 灌入中枢。
        """
        now = time.time()
        if not self.scalar_signal_ids:
            self.sync_nodes()

        items = self.client.get_signals(self.scalar_signal_ids)
        # 一次性批量喂给中枢，由中枢统一发 1 条批量事件通知 SQLite、告警引擎与前端
        return self.core.update_properties_batch(items, ts=now, strict=False)

    def step(self) -> PropertiesBatchUpdatedEvent:
        """供后台循环每 2 秒调用一次的标准步进：按周期刷新目录，每轮同步全部实时数值。"""
        now = time.time()
        if (not self.scalar_signal_ids) or (now - self.last_sync_at >= self.tree_refresh_sec):
            self.sync_nodes()
        return self.poll_signals()


def _demo() -> None:
    """联调量纲检查：连上 8790 模拟器，验证连接器自动建节点 -> 灌实时数据 -> 触发下游订阅者。"""
    core = TwinCore(DEFAULT_KUYUAN_SCHEMA)

    batch_counts: list[int] = []
    core.subscribe(
        lambda ev: batch_counts.append(len(ev.events))
        if isinstance(ev, PropertiesBatchUpdatedEvent)
        else None
    )

    with KuyuanClient() as client:
        connector = KuyuanConnector(client=client, core=core)
        node_count = connector.sync_nodes()
        print(f"[通过] 酷原连接器已按图纸向 TwinCore 自动同步 {node_count} 个节点（标量测点 {len(connector.scalar_signal_ids)} 个）")

        batch_ev = connector.poll_signals()
        print(f"[通过] 一轮 poll_signals 批量更新了 {len(batch_ev.events)} 个测点，订阅者收到 {len(batch_counts)} 条批量事件")

        latest = core.get_latest_map()
        sample_id = next(iter(latest.keys()))
        print(f"[通过] 中枢快照样例: {sample_id} = {latest[sample_id]['value']} {latest[sample_id]['unit']}")


if __name__ == "__main__":
    _demo()
