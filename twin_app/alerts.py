"""
第 3 层：独立规则与告警引擎（AlertEngine）。

设计原则（完全解耦）：
1. 本模块【不认识酷原，也不认识任何具体硬件连接器】，它只做一件事：
   通过 core.subscribe(alert_engine.handle_event) 订阅 TwinCore 发出的标准事件；
2. 看到带 CAP_CONNECTION_STATUS 能力的节点 -> 检查是否掉线；
   看到带 CAP_TIMESERIES_SIGNAL 能力的属性批量更新 -> 检查是否失锁或数据异常；
3. 内置“边沿触发去重（_active_keys）”：
   - 正常 -> 异常：立刻写 1 条告警进 store.py，并可选触发 on_new_alert 回调通知前端；
   - 持续异常期间：不重复刷屏；
   - 异常 -> 恢复正常：清除内存去重标记（但数据库里未确认的告警依然保留等人确认），
     确保下次再次出故障时能够重新告警。

运行自检（完全不依赖 8790 模拟器）：
    .venv\\Scripts\\python.exe -m twin_app.alerts
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from twin_app.core import (
    NodeDeletedEvent,
    NodesBatchUpsertedEvent,
    NodeUpsertedEvent,
    PropertiesBatchUpdatedEvent,
    PropertyUpdatedEvent,
    TwinCore,
    TwinEvent,
)
from twin_app.ontology import (
    CAP_CONNECTION_STATUS,
    CAP_TIMESERIES_SIGNAL,
    EntityType,
    TwinSchema,
)
from twin_app.store import TwinStore

logger = logging.getLogger("twin_app.alerts")


class AlertEngine:
    """订阅 TwinCore 事件的独立告警引擎。"""

    def __init__(
        self,
        store: TwinStore,
        on_new_alert: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.store = store
        # 可选回调：每次产生新告警时触发（例如让 server.py 顺手通知 WebSocket 前端弹窗）
        self.on_new_alert = on_new_alert
        self._lock = threading.Lock()
        # 边沿去重集合：记录当前正处于激活态的告警键（例如 "unlock:precilock-com5:is_lock"）
        self._active_keys: set[str] = set()

    def _trigger_if_new(
        self,
        *,
        alert_key: str,
        level: str,
        device_id: str,
        signal_id: str,
        code: str,
        message: str,
        ts: float,
    ) -> dict[str, Any] | None:
        """若该异常尚未激活，则登记为激活态、写入 SQLite 并通知回调；已激活则静默跳过。"""
        with self._lock:
            if alert_key in self._active_keys:
                return None
            self._active_keys.add(alert_key)

        alert_id = self.store.add_alert(
            level=level,
            device_id=device_id,
            signal_id=signal_id,
            code=code,
            message=message,
            ts=ts,
        )
        alert_obj = {
            "id": alert_id,
            "ts": ts,
            "level": level,
            "deviceId": device_id,
            "signalId": signal_id,
            "code": code,
            "message": message,
            "acknowledged": False,
        }
        logger.warning("触发新告警 [%s] %s: %s", level, signal_id, message)

        if self.on_new_alert is not None:
            try:
                self.on_new_alert(alert_obj)
            except Exception:
                logger.exception("on_new_alert 回调执行失败")
        return alert_obj

    def _clear_active(self, alert_key: str) -> None:
        """当对应异常恢复正常时，移除内存去重标记（不动数据库里尚未人工确认的记录）。"""
        with self._lock:
            self._active_keys.discard(alert_key)

    def reset(self) -> None:
        """清空全部内存去重状态（在 force 清空重建对象树时调用，避免残留旧键）。"""
        with self._lock:
            self._active_keys.clear()

    def report_upstream_status(
        self,
        source: str,
        *,
        ok: bool,
        message: str = "",
        ts: float | None = None,
    ) -> dict[str, Any] | None:
        """
        上报外部数据源整体连通性（边沿去重）：
        - 失联时仅写入 1 条汇总级 upstream_disconnected 告警，不刷屏；
        - 恢复后自动清除去重标记，确保下次再断连能重新告警。
        """
        key = f"upstream:{source}"
        if ok:
            self._clear_active(key)
            return None
        return self._trigger_if_new(
            alert_key=key,
            level="critical",
            device_id=source,
            signal_id=f"{source}:upstream",
            code="upstream_disconnected",
            message=message or f"上游数据源 {source} 失联",
            ts=time.time() if ts is None else float(ts),
        )

    def _clear_deleted_nodes(self, deleted_ids: tuple[str, ...]) -> None:
        """节点被删除时，释放对应的内存去重键，避免内存残留及同名节点重建后漏报。"""
        with self._lock:
            for nid in deleted_ids:
                self._active_keys.discard(f"offline:{nid}")
                self._active_keys.discard(f"unlock:{nid}")
                self._active_keys.discard(f"bad:{nid}")

    def _check_node_connection(self, event: NodeUpsertedEvent) -> None:
        """规则 1：只检查带有 CAP_CONNECTION_STATUS 且明确上报了 connectionState 的节点是否离线。"""
        if CAP_CONNECTION_STATUS not in event.capabilities:
            return
        if "connectionState" not in event.attributes or event.attributes.get("connectionState") in (None, ""):
            return
        conn_state = event.attributes["connectionState"]
        key = f"offline:{event.node_id}"
        if conn_state != "running":
            self._trigger_if_new(
                alert_key=key,
                level="critical",
                device_id=event.node_id,
                signal_id=f"{event.node_id}:connection",
                code="device_offline",
                message=f"设备 {event.name} 状态异常（{conn_state}）",
                ts=event.ts,
            )
        else:
            self._clear_active(key)

    def _check_property(self, prop: PropertyUpdatedEvent) -> None:
        """规则 2 & 3：检查带有 CAP_TIMESERIES_SIGNAL 能力的测点是否失锁或数据异常。"""
        if CAP_TIMESERIES_SIGNAL not in prop.capabilities:
            return

        device_id = prop.parent_id or prop.attributes.get("deviceId") or prop.node_id.split(":", 1)[0]
        signal_name = prop.attributes.get("signal", "")

        # 规则 2：激光失锁（is_lock == False）
        unlock_key = f"unlock:{prop.node_id}"
        if signal_name == "is_lock":
            if prop.ok and prop.value is False:
                self._trigger_if_new(
                    alert_key=unlock_key,
                    level="critical",
                    device_id=device_id,
                    signal_id=prop.node_id,
                    code="laser_unlocked",
                    message=f"{device_id} 发生失锁（{prop.name} = False）",
                    ts=prop.ts,
                )
            elif prop.ok and prop.value is True:
                self._clear_active(unlock_key)

        # 规则 3：测点不可用或坏数据（ok == False 或 quality == "bad"）
        bad_key = f"bad:{prop.node_id}"
        if (not prop.ok) or prop.quality == "bad":
            code = "signal_unavailable" if not prop.ok else "bad_quality"
            self._trigger_if_new(
                alert_key=bad_key,
                level="warning",
                device_id=device_id,
                signal_id=prop.node_id,
                code=code,
                message=f"测点 {prop.node_id} 数据异常（{code}）",
                ts=prop.ts,
            )
        else:
            self._clear_active(bad_key)

    def handle_event(self, event: TwinEvent) -> None:
        """
        注册给 core.subscribe(...) 的唯一统一入口：
        中枢发来什么事件，这里就分流到对应的规则检查函数。
        """
        if isinstance(event, NodeUpsertedEvent):
            self._check_node_connection(event)
        elif isinstance(event, NodesBatchUpsertedEvent):
            for node_ev in event.events:
                self._check_node_connection(node_ev)
        elif isinstance(event, NodeDeletedEvent):
            self._clear_deleted_nodes(event.deleted_ids)
        elif isinstance(event, PropertiesBatchUpdatedEvent):
            for prop in event.events:
                self._check_property(prop)


def _demo() -> None:
    """独立量纲自检：完全不连 8790 模拟器，验证离线、失锁、去重、恢复与再次失锁。"""
    demo_db = Path("runtime_data/twin_app/alerts_demo.db")
    if demo_db.exists():
        demo_db.unlink()

    schema = TwinSchema(
        schema_id="demo-alerts",
        name="告警演练骨架",
        types=(
            EntityType("dev", "设备", None, (CAP_CONNECTION_STATUS,)),
            EntityType("sig", "测点", "dev", (CAP_TIMESERIES_SIGNAL,)),
        ),
    )

    fired: list[dict[str, Any]] = []
    with TwinStore(demo_db) as store:
        core = TwinCore(schema)
        engine = AlertEngine(store=store, on_new_alert=fired.append)
        # 关键一行：把告警引擎挂到中枢事件总线上！
        core.subscribe(engine.handle_event)

        # 1. 创建正常设备 + 锁频测点 -> 0 告警
        core.upsert_node("lock1", "dev", "PreciLock-1", attributes={"connectionState": "running"})
        core.upsert_node("lock1:is_lock", "sig", "锁定状态", parent_id="lock1", attributes={"signal": "is_lock"})
        core.update_property("lock1:is_lock", ok=True, value=True)
        assert len(fired) == 0
        print("[通过] 正常态不触发告警")

        # 2. 连续两次失锁 -> 边沿去重只触发 1 条告警！
        core.update_property("lock1:is_lock", ok=True, value=False)
        core.update_property("lock1:is_lock", ok=True, value=False)
        assert len(fired) == 1 and fired[0]["code"] == "laser_unlocked"
        print(f"[通过] 连续失锁只记 1 条告警（去重生效）: {fired[0]['message']}")

        # 3. 恢复锁定 -> 数据库里旧告警仍保留未确认；随后再次失锁 -> 应触发第 2 条新告警！
        core.update_property("lock1:is_lock", ok=True, value=True)
        assert len(store.list_alerts(only_unacked=True)) == 1
        core.update_property("lock1:is_lock", ok=True, value=False)
        assert len(fired) == 2 and len(store.list_alerts(only_unacked=True)) == 2
        print("[通过] 恢复后保留未确认记录，再次失锁成功触发第 2 条新告警")

        # 4. 设备离线 -> 触发 device_offline 告警
        core.upsert_node("lock1", "dev", "PreciLock-1", attributes={"connectionState": "disconnected"})
        assert len(fired) == 3 and fired[-1]["code"] == "device_offline"
        print(f"[通过] 设备离线触发告警: {fired[-1]['message']}")


if __name__ == "__main__":
    _demo()
