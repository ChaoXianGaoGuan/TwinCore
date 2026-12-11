"""
第 2 层：数字孪生中枢（TwinCore —— 整套系统的绝对心脏）。

这一层同样【完全不认识酷原、真空或任何具体硬件】，它是所有数据的唯一汇合点：
- 上游（设计态）：接收 ontology.py 校验过的类型图纸（TwinSchema）；
- 上游（接入态）：不管来的是酷原连接器、真空连接器还是人工导入脚本，全部只调 2 个标准方法：
    1. upsert_node(...)     : 按图纸校验父子关系后，在中枢里创建/更新具体对象；
    2. update_property(...) : 更新某个对象的实时属性值；
- 下游（消费态）：历史库、告警引擎、WebSocket 广播器通过 subscribe(...) 订阅中枢事件，
  每当节点变更或属性更新时，中枢自动把标准事件广播出去，实现彻底解耦！

运行自检（完全不依赖 8790 模拟器）：
    .venv\\Scripts\\python.exe -m twin_app.core
"""

from __future__ import annotations

import copy
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from twin_app.ontology import (
    CAP_CONNECTION_STATUS,
    CAP_TIMESERIES_SIGNAL,
    EntityType,
    TwinSchema,
    validate_schema,
)

logger = logging.getLogger("twin_app.core")


# ==================== 1. 中枢向外发射的 2 种标准事件 ====================


@dataclass(frozen=True)
class NodeUpsertedEvent:
    """当有节点在中枢里被创建或更新属性（如设备在线状态变化）时发射。"""

    ts: float
    node_id: str
    type_id: str
    name: str
    parent_id: str | None
    capabilities: tuple[str, ...]
    attributes: dict[str, Any]


@dataclass(frozen=True)
class PropertyUpdatedEvent:
    """单个测点/节点的实时数值变更记录（通常被打包在批量事件里一起广播）。"""

    ts: float
    node_id: str
    parent_id: str | None
    name: str
    capabilities: tuple[str, ...]
    attributes: dict[str, Any]
    ok: bool
    value: Any
    quality: str
    stale: bool
    source_at: str | None


@dataclass(frozen=True)
class PropertiesBatchUpdatedEvent:
    """
    批量属性变更事件（防止事件风暴的关键设计）：
    - 连接器每轮采完 183 个测点时，中枢只加一次锁更新全部节点，然后只广播 1 条本事件；
    - SQLite 订阅者收到后用 1 次事务批量落盘（~2ms）；
    - WebSocket 订阅者收到后只给浏览器推 1 帧汇总快照，避免 183 次重绘卡顿。
    """

    ts: float
    events: tuple[PropertyUpdatedEvent, ...]


@dataclass(frozen=True)
class NodesBatchUpsertedEvent:
    """
    批量节点创建/更新事件（防止目录刷新时触发 N 次独立 SQLite 写事务）：
    - 仅包含本次真正新增或字段发生变化的节点；
    - 无变化的节点不会触发事件，平稳运行时 30 秒目录同步可实现 0 写盘。
    """

    ts: float
    events: tuple[NodeUpsertedEvent, ...]


@dataclass(frozen=True)
class NodeDeletedEvent:
    """当节点（连同其整棵子树）从中枢被删除时发射。"""

    ts: float
    root_node_id: str
    deleted_ids: tuple[str, ...]


TwinEvent = NodeUpsertedEvent | NodesBatchUpsertedEvent | NodeDeletedEvent | PropertiesBatchUpdatedEvent
EventHandler = Callable[[TwinEvent], None]


# ==================== 2. 数字孪生中枢本体 ====================


class TwinCore:
    """
    数字孪生中枢（单源真相 Single Source of Truth）。

    内部用两张轻量哈希表维护整棵树：
    - self._nodes        : { node_id -> 节点完整数据 }，实现 O(1) 按 ID 读写；
    - self._children_ids : { parent_id -> [子 node_id, ...] }，实现按顺序快速拼出递归树。
    所有读写均受 self._lock 保护，确保后台连接器线程与 Web 请求线程并发安全。
    """

    def __init__(self, schema: TwinSchema) -> None:
        validate_schema(schema)
        self._lock = threading.RLock()
        self._schema: TwinSchema = schema
        self._type_map: dict[str, EntityType] = schema.type_map()

        self._nodes: dict[str, dict[str, Any]] = {}
        self._children_ids: dict[str | None, list[str]] = {None: []}
        self._subscribers: list[EventHandler] = []

    @property
    def schema(self) -> TwinSchema:
        with self._lock:
            return self._schema

    def subscribe(self, handler: EventHandler) -> None:
        """
        注册一个下游事件订阅者（如历史库、告警引擎、WebSocket 推送器）。
        中枢只管按注册顺序通知它们，不需要知道它们内部怎么实现。
        """
        with self._lock:
            if handler not in self._subscribers:
                self._subscribers.append(handler)

    def _publish(self, event: TwinEvent) -> None:
        """在锁外广播事件给所有订阅者；单个订阅者报错只记日志，绝不拖垮中枢或其他订阅者。"""
        with self._lock:
            handlers = list(self._subscribers)
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                logger.exception("订阅者 %s 处理事件 %s 时出错", handler, type(event).__name__)

    def _find_schema_conflicts_locked(self, schema: TwinSchema) -> list[str]:
        """在已持有锁的前提下，检查新图纸相对当前已有实例是否存在破坏性变更。"""
        counts: dict[str, int] = {}
        for node in self._nodes.values():
            tid = node["typeId"]
            counts[tid] = counts.get(tid, 0) + 1

        new_map = schema.type_map()
        conflicts: list[str] = []
        for tid in sorted(counts):
            cnt = counts[tid]
            if tid not in new_map:
                conflicts.append(f"类型 '{tid}' 下仍有 {cnt} 个对象，不能删除")
                continue
            old_t = self._type_map[tid]
            new_t = new_map[tid]
            if new_t.parent_type_id != old_t.parent_type_id:
                conflicts.append(
                    f"类型 '{tid}' 下仍有 {cnt} 个对象，不能将 parentTypeId 从 "
                    f"'{old_t.parent_type_id}' 改为 '{new_t.parent_type_id}'"
                )
            removed_caps = [c for c in old_t.capabilities if c not in new_t.capabilities]
            if removed_caps:
                conflicts.append(f"类型 '{tid}' 下仍有 {cnt} 个对象，不能移除能力标签 {removed_caps}")
        return conflicts

    def find_schema_conflicts(self, schema: TwinSchema) -> list[str]:
        """校验新图纸并列出与当前已有对象冲突的破坏性变更（空列表表示可无损热更新）。"""
        validate_schema(schema)
        with self._lock:
            return self._find_schema_conflicts_locked(schema)

    def set_schema(self, schema: TwinSchema, clear_nodes: bool = True) -> None:
        """
        装入新的类型图纸（会先做合法性与无环校验）：
        - clear_nodes=True ：清空旧实例节点并切换图纸（用于 force 重建）；
        - clear_nodes=False：仅允许无损兼容变更（改名、新增类型、新增能力），
          保留全部已有对象并同步刷新它们的 typeName 与 capabilities。
        """
        validate_schema(schema)
        with self._lock:
            if clear_nodes:
                self._schema = schema
                self._type_map = schema.type_map()
                self._nodes.clear()
                self._children_ids = {None: []}
                return

            conflicts = self._find_schema_conflicts_locked(schema)
            if conflicts:
                raise ValueError("新图纸与现有对象不兼容：" + "；".join(conflicts))

            self._schema = schema
            self._type_map = schema.type_map()
            for node in self._nodes.values():
                et = self._type_map[node["typeId"]]
                node["typeName"] = et.name
                node["capabilities"] = list(et.capabilities)

    def _upsert_node_locked(
        self,
        node_id: str,
        type_id: str,
        name: str,
        parent_id: str | None,
        attrs: dict[str, Any],
        now: float,
    ) -> tuple[dict[str, Any], NodeUpsertedEvent | None]:
        """在已持有 self._lock 的前提下校验并写入单个节点；若无实际变化则事件返回 None。"""
        if type_id not in self._type_map:
            raise ValueError(f"创建节点 '{node_id}' 失败：类型 '{type_id}' 不在当前骨架图纸中")
        entity_type = self._type_map[type_id]

        existing = self._nodes.get(node_id)
        if existing is not None and existing["typeId"] != entity_type.type_id:
            raise ValueError(
                f"更新节点 '{node_id}' 失败：禁止修改已有节点的类型"
                f"（当前为 '{existing['typeId']}'，请求改为 '{entity_type.type_id}'）"
            )

        # 校验父子层级关系是否严格服从类型图纸
        if entity_type.parent_type_id is None:
            if parent_id is not None:
                raise ValueError(
                    f"创建节点 '{node_id}' 失败：类型 '{type_id}' 是顶层根类型，不能挂载在父节点 '{parent_id}' 下"
                )
        else:
            if not parent_id or parent_id not in self._nodes:
                raise ValueError(
                    f"创建节点 '{node_id}' 失败：父节点 '{parent_id}' 尚未在中枢里创建"
                )
            parent_node = self._nodes[parent_id]
            if parent_node["typeId"] != entity_type.parent_type_id:
                raise ValueError(
                    f"创建节点 '{node_id}' 失败：类型 '{type_id}' 要求父类型为 '{entity_type.parent_type_id}'，"
                    f"但父节点 '{parent_id}' 的实际类型是 '{parent_node['typeId']}'"
                )

        # 实例层环检测：防止将节点挂载到自身或自身后代下
        if existing is not None and parent_id != existing["parentId"]:
            curr = parent_id
            while curr is not None:
                if curr == node_id:
                    raise ValueError(f"更新节点 '{node_id}' 失败：不能将其挂载到自身或子节点 '{parent_id}' 下")
                curr_node = self._nodes.get(curr)
                curr = curr_node["parentId"] if curr_node is not None else None

        # 变更检测（diff）：字段完全一致时跳过覆写与事件广播，避免无意义的重复落盘
        if (
            existing is not None
            and existing["name"] == name
            and existing["parentId"] == parent_id
            and existing["attributes"] == attrs
            and existing["typeName"] == entity_type.name
            and existing["capabilities"] == list(entity_type.capabilities)
        ):
            return copy.deepcopy(existing), None

        if existing is not None:
            # 若节点更换了父节点，从旧父节点的儿子列表中摘除
            old_parent = existing["parentId"]
            if old_parent != parent_id and old_parent in self._children_ids:
                self._children_ids[old_parent] = [
                    cid for cid in self._children_ids[old_parent] if cid != node_id
                ]
            # 保留已有的最新实时读数 latest，不因为刷新目录树而被清空
            latest = existing.get("latest")
        else:
            latest = None

        node_record = {
            "nodeId": node_id,
            "typeId": entity_type.type_id,
            "typeName": entity_type.name,
            "name": name,
            "parentId": parent_id,
            "capabilities": list(entity_type.capabilities),
            "attributes": attrs,
            "latest": latest,
        }
        self._nodes[node_id] = node_record
        self._children_ids.setdefault(node_id, [])
        siblings = self._children_ids.setdefault(parent_id, [])
        if node_id not in siblings:
            siblings.append(node_id)

        event = NodeUpsertedEvent(
            ts=now,
            node_id=node_id,
            type_id=entity_type.type_id,
            name=name,
            parent_id=parent_id,
            capabilities=entity_type.capabilities,
            attributes=copy.deepcopy(attrs),
        )
        return copy.deepcopy(node_record), event

    def upsert_node(
        self,
        node_id: str,
        type_id: str,
        name: str,
        parent_id: str | None = None,
        attributes: dict[str, Any] | None = None,
        ts: float | None = None,
    ) -> dict[str, Any]:
        """
        【核心入口 1】按当前类型图纸在中枢里创建或更新一个对象节点。

        严格守门员校验（保证实例树永远服从类型图纸）：
        1. type_id 必须在当前 schema 里定义过，且禁止修改已有节点的 type_id；
        2. 若该类型的 parent_type_id 为 None，则实例也必须是顶层根（parent_id 必须为 None）；
        3. 若该类型指定了 parent_type_id，则父实例必须已存在，且父实例的类型必须严格匹配；
        4. 禁止将节点挂载到自身或后代下形成环路；
        5. 若节点已存在且内容未变化，跳过覆写与事件广播。
        """
        now = time.time() if ts is None else float(ts)
        attrs = dict(attributes or {})

        with self._lock:
            snapshot, event = self._upsert_node_locked(
                node_id=node_id,
                type_id=type_id,
                name=name,
                parent_id=parent_id,
                attrs=attrs,
                now=now,
            )

        if event is not None:
            self._publish(event)
        return snapshot

    def upsert_nodes_batch(
        self,
        nodes: Sequence[dict[str, Any]],
        *,
        ts: float | None = None,
    ) -> NodesBatchUpsertedEvent:
        """
        【核心入口 1 · 批量同步】一次加锁批量创建/更新多个节点，并仅将真正发生变化的节点
        打包为 1 条 NodesBatchUpsertedEvent 广播（避免每 30 秒触发数百次独立 SQLite 写事务）。
        """
        now = time.time() if ts is None else float(ts)
        emitted: list[NodeUpsertedEvent] = []

        with self._lock:
            for item in nodes:
                _, event = self._upsert_node_locked(
                    node_id=str(item["nodeId"]),
                    type_id=str(item["typeId"]),
                    name=str(item.get("name") or item["nodeId"]),
                    parent_id=item.get("parentId"),
                    attrs=dict(item.get("attributes") or {}),
                    now=now,
                )
                if event is not None:
                    emitted.append(event)

        batch_event = NodesBatchUpsertedEvent(ts=now, events=tuple(emitted))
        if emitted:
            self._publish(batch_event)
        return batch_event

    def delete_node(self, node_id: str, ts: float | None = None) -> NodeDeletedEvent:
        """
        【核心入口 · 删除对象】删除指定节点，并级联删除它的全部子孙节点（保持树结构完整，不留孤儿）。
        """
        now = time.time() if ts is None else float(ts)
        with self._lock:
            if node_id not in self._nodes:
                raise KeyError(f"删除节点失败：节点 '{node_id}' 不存在")

            # 深度优先收集待删除的整棵子树（先子后父）
            to_delete: list[str] = []

            def _collect(nid: str) -> None:
                for cid in list(self._children_ids.get(nid, [])):
                    _collect(cid)
                to_delete.append(nid)

            _collect(node_id)

            # 从父节点的儿子列表中摘除当前被删根节点
            parent_id = self._nodes[node_id]["parentId"]
            if parent_id in self._children_ids:
                self._children_ids[parent_id] = [
                    cid for cid in self._children_ids[parent_id] if cid != node_id
                ]

            for nid in to_delete:
                self._nodes.pop(nid, None)
                self._children_ids.pop(nid, None)

            event = NodeDeletedEvent(
                ts=now,
                root_node_id=node_id,
                deleted_ids=tuple(to_delete),
            )

        self._publish(event)
        return event

    def find_node_ids_by_source(self, source: str) -> set[str]:
        """按 attributes['source'] 筛选归属某个外部数据源的全部节点 ID（供连接器做幽灵节点对账）。"""
        with self._lock:
            return {
                nid
                for nid, rec in self._nodes.items()
                if rec.get("attributes", {}).get("source") == source
            }

    def mark_nodes_stale(self, node_ids: Sequence[str] | set[str]) -> int:
        """
        将指定节点的内存最新读数标记为 stale（保留断线前最后数值，不发射批量属性事件）：
        - 既不向历史库写入伪造采样点，也不触发逐测点告警风暴；
        - 配合 WebSocket 广播，可让前端立刻把这批测点卡片切换为黄色 stale 预警态。
        返回本次实际由非 stale 变为 stale 的节点数量。
        """
        marked = 0
        with self._lock:
            for nid in node_ids:
                node = self._nodes.get(nid)
                if node is None:
                    continue
                latest = node.get("latest")
                if not latest:
                    continue
                if latest.get("stale") and latest.get("quality") == "stale":
                    continue
                latest["stale"] = True
                latest["quality"] = "stale"
                marked += 1
        return marked

    def update_properties_batch(
        self,
        updates: Sequence[dict[str, Any]],
        *,
        ts: float | None = None,
        strict: bool = False,
    ) -> PropertiesBatchUpdatedEvent:
        """
        【核心入口 2 · 推荐批量使用】一次性更新一批节点的实时属性值，并只发射 1 条批量事件。

        参数 updates 中每一项为字典：
            {"nodeId": "...", "ok": True, "value": 25.0, "quality": "good", "stale": False, "sourceAt": "..."}
        参数 strict：
            - False（默认，连接器批量采集用）：遇到中枢里暂不存在的节点直接跳过，不拖垮整批 183 个点；
            - True（单点更新/调试用）：节点不存在时直接抛出 KeyError。
        """
        now = time.time() if ts is None else float(ts)
        emitted: list[PropertyUpdatedEvent] = []

        with self._lock:
            for item in updates:
                node_id = item.get("nodeId") or item.get("signalId", "")
                node = self._nodes.get(node_id)
                if node is None:
                    if strict:
                        raise KeyError(f"更新属性失败：节点 '{node_id}' 不在中枢中（请先 upsert_node）")
                    continue

                ok = bool(item.get("ok", True))
                value = item.get("value")
                quality = str(item.get("quality", "good")) if ok else "unavailable"
                stale = bool(item.get("stale", False))
                source_at = item.get("sourceAt") or item.get("at")

                node["latest"] = {
                    "ok": ok,
                    "value": value,
                    "quality": quality,
                    "stale": stale,
                    "at": source_at,
                    "ts": now,
                }
                emitted.append(
                    PropertyUpdatedEvent(
                        ts=now,
                        node_id=node_id,
                        parent_id=node["parentId"],
                        name=node["name"],
                        capabilities=tuple(node["capabilities"]),
                        attributes=copy.deepcopy(node["attributes"]),
                        ok=ok,
                        value=value,
                        quality=quality,
                        stale=stale,
                        source_at=source_at,
                    )
                )

        batch_event = PropertiesBatchUpdatedEvent(ts=now, events=tuple(emitted))
        if emitted:
            self._publish(batch_event)
        return batch_event

    def update_property(
        self,
        node_id: str,
        *,
        ok: bool,
        value: Any,
        quality: str = "good",
        stale: bool = False,
        source_at: str | None = None,
        ts: float | None = None,
    ) -> PropertyUpdatedEvent:
        """
        【便捷单点入口】更新单个节点属性（底层复用 update_properties_batch，保证事件格式统一）。
        """
        batch = self.update_properties_batch(
            [
                {
                    "nodeId": node_id,
                    "ok": ok,
                    "value": value,
                    "quality": quality,
                    "stale": stale,
                    "sourceAt": source_at,
                }
            ],
            ts=ts,
            strict=True,
        )
        return batch.events[0]

    def get_node(self, node_id: str) -> dict[str, Any] | None:
        """O(1) 查询单个节点的拷贝。"""
        with self._lock:
            node = self._nodes.get(node_id)
            return copy.deepcopy(node) if node else None

    def find_nodes_by_capability(self, capability: str) -> list[dict[str, Any]]:
        """按能力标签筛选中枢里的所有节点（如找出全部可采集测点或全部设备）。"""
        with self._lock:
            return [
                copy.deepcopy(n)
                for n in self._nodes.values()
                if capability in n["capabilities"]
            ]

    def get_latest_map(self) -> dict[str, dict[str, Any]]:
        """返回所有带 latest 读数的测点快照字典 {nodeId -> 扁平测点对象}，供 WebSocket/HTTP 消费。"""
        with self._lock:
            out: dict[str, dict[str, Any]] = {}
            for node in self._nodes.values():
                latest = node.get("latest")
                if not latest:
                    continue
                attrs = node["attributes"]
                out[node["nodeId"]] = {
                    "signalId": node["nodeId"],
                    "deviceId": node["parentId"] or attrs.get("deviceId", ""),
                    "signal": attrs.get("signal", node["name"]),
                    "label": node["name"],
                    "unit": attrs.get("unit", ""),
                    **latest,
                }
            return out

    def get_tree(self) -> list[dict[str, Any]]:
        """把中枢内部扁平哈希表组装成完整的嵌套递归 TwinNode 树，供前端展示。"""
        with self._lock:
            def _build(nid: str) -> dict[str, Any]:
                rec = copy.deepcopy(self._nodes[nid])
                rec["children"] = [_build(cid) for cid in self._children_ids.get(nid, [])]
                return rec

            return [_build(root_id) for root_id in self._children_ids.get(None, [])]


def _demo() -> None:
    """独立量纲自检：完全不连 8790 模拟器，验证自顶向下建节点、图纸守门员拦截与事件订阅。"""
    schema = TwinSchema(
        schema_id="demo-3level",
        name="演示三级骨架（系统 -> 设备 -> 测点）",
        types=(
            EntityType("sys", "系统", None),
            EntityType("dev", "设备", "sys", (CAP_CONNECTION_STATUS,)),
            EntityType("sig", "测点", "dev", (CAP_TIMESERIES_SIGNAL,)),
        ),
    )

    core = TwinCore(schema)

    # 挂一个极简订阅者：中枢一有风吹草动就打印出来
    received_events: list[TwinEvent] = []
    core.subscribe(lambda ev: received_events.append(ev))

    # 1. 按图纸逐级创建对象
    core.upsert_node("cavity", "sys", "超稳腔系统")
    core.upsert_node("rd105", "dev", "超稳腔温控 RD105", parent_id="cavity", attributes={"connectionState": "running"})
    core.upsert_node("rd105:temp", "sig", "腔内温度", parent_id="rd105", attributes={"unit": "°C", "dataType": "scalar"})
    print(f"[通过] 按图纸建好 3 个节点，订阅者已收到 {len(received_events)} 条 NodeUpsertedEvent")

    # 2. 守门员测试：故意跳过设备层，直接把测点挂在系统下面 -> 必须被拦截！
    try:
        core.upsert_node("bad:sig", "sig", "违规测点", parent_id="cavity")
        raise AssertionError("应当拦截跨层违规挂载！")
    except ValueError as exc:
        print(f"[通过] 守门员成功拦截违规挂载: {exc}")

    # 3. 批量写入实时属性，验证只发射 1 条批量事件（防事件风暴）+ 自动挂到递归树上
    core.upsert_node("rd105:outer", "sig", "腔外温度", parent_id="rd105", attributes={"unit": "°C", "dataType": "scalar"})
    before_count = len(received_events)
    core.update_properties_batch(
        [
            {"nodeId": "rd105:temp", "ok": True, "value": 25.003, "quality": "good"},
            {"nodeId": "rd105:outer", "ok": True, "value": 24.812, "quality": "good"},
        ]
    )
    assert len(received_events) - before_count == 1
    last_ev = received_events[-1]
    assert isinstance(last_ev, PropertiesBatchUpdatedEvent) and len(last_ev.events) == 2
    print(f"[通过] 批量更新 2 个测点，只发射了 1 条 PropertiesBatchUpdatedEvent（含 {len(last_ev.events)} 条变更）")

    tree = core.get_tree()
    leaf = tree[0]["children"][0]["children"][0]
    print(f"[通过] get_tree() 递归树叶子节点 latest = {leaf['latest']}")


if __name__ == "__main__":
    _demo()
