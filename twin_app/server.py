"""
第 5 层：极薄“积木组装层 + Web 门面”（FastAPI）。

重构后的 server.py 不再亲自干任何硬件采集或告警判断的脏活，只做 2 件极其清爽的事：
1. 【插积木连线（TwinAppContext）】
   启动时把 4 个互相解耦的模块像搭乐高一样接上中枢事件总线：
     - TwinCore (core.py)            : 唯一数字孪生中枢（节点库 + 实时状态 + 事件总线）
     - TwinStore (store.py)          : 订阅中枢事件 -> 自动落盘对象、历史曲线与告警
     - AlertEngine (alerts.py)       : 订阅中枢事件 -> 自动检查离线、失锁与坏数据
     - KuyuanConnector (可选插件)    : 自动向中枢建酷原节点、每 2 秒批量灌实时读数
2. 【暴露统一 Web 接口】
   - 图纸管理 : GET / PUT /api/schema
   - 对象编辑 : GET /api/tree，POST / PATCH / DELETE /api/nodes（不接酷原也能独立建对象！）
   - 实时读写 : POST /api/nodes/{id}/property（手动灌值），GET /api/signals/latest，GET /history
   - 告警管理 : GET /api/alerts，POST /api/alerts/{id}/ack
   - 实时推送 : WS /ws/live
   - 静态前端 : 托管 twin_app/web/ 到 http://127.0.0.1:8000/

启动方式：
    .venv\\Scripts\\python.exe -m twin_app.server
若想体验“纯离线、无酷原”的空白自顶向下建模系统，启动前设环境变量：
    $env:TWIN_ENABLE_KUYUAN = "0"
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from twin_app.alerts import AlertEngine
from twin_app.client import KuyuanClient
from twin_app.core import (
    NodeDeletedEvent,
    NodesBatchUpsertedEvent,
    NodeUpsertedEvent,
    PropertiesBatchUpdatedEvent,
    TwinCore,
    TwinEvent,
)
from twin_app.kuyuan_connector import (
    DEFAULT_KUYUAN_MAPPING,
    DEFAULT_KUYUAN_SCHEMA,
    KuyuanConnector,
    validate_kuyuan_mapping,
)
from twin_app.ontology import CAP_TIMESERIES_SIGNAL, TwinSchema, validate_schema
from twin_app.store import TwinStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("twin_app.server")


class SchemaConflictError(ValueError):
    """当模板变更与当前已有具体对象冲突且未显式确认 force=true 时抛出（映射为 HTTP 409）。"""


class TwinAppContext:
    """
    总装容器：负责把中枢、存储、告警、可选连接器与 WebSocket 广播器接上同一根事件总线。
    """

    def __init__(
        self,
        *,
        db_path: str,
        enable_kuyuan: bool = True,
        upstream_url: str = "http://127.0.0.1:8790",
        upstream_token: str = "simulator-read-token",
        poll_interval_sec: float = 2.0,
        upstream_fail_threshold: int = 3,
    ) -> None:
        self.store = TwinStore(db_path=db_path)
        self.enable_kuyuan = enable_kuyuan
        self.poll_interval_sec = poll_interval_sec
        self.upstream_fail_threshold = max(1, int(upstream_fail_threshold))
        self._kuyuan_fail_streak: int = 0

        # 1) 加载已保存的图纸与映射；首次运行则回退到内置酷原四级模板（开箱即用）
        saved = self.store.load_schema_config()
        if saved:
            schema = TwinSchema.from_dict(saved[0])
            self.kuyuan_mapping: dict[str, str] = saved[1]
        else:
            schema = DEFAULT_KUYUAN_SCHEMA
            self.kuyuan_mapping = dict(DEFAULT_KUYUAN_MAPPING)

        # 2) 创建核心中枢 TwinCore
        self.core = TwinCore(schema)

        # 3) 从硬盘 SQLite 恢复上次保存的对象节点（支持人工建的对象重启不丢失）
        self._restore_persisted_nodes()

        # 4) 暂存本轮新产生的告警，用于随 WebSocket 快照一起推给前端
        self._alert_lock = threading.Lock()
        self._pending_alerts: list[dict[str, Any]] = []
        # 序列化 schema 切换与后台连接器步进，彻底消除多线程竞态
        self._sync_lock = threading.Lock()

        # 5) 组装独立告警引擎，并订阅中枢事件总线
        self.alerts = AlertEngine(store=self.store, on_new_alert=self._record_pending_alert)
        self.core.subscribe(self.alerts.handle_event)

        # 6) 订阅中枢事件 -> 自动落盘到 SQLite（对象增删改 + 历史批量采样）
        self.core.subscribe(self._on_core_event_persist)

        # ---- 运行状态与在线 WebSocket 客户端集合 ----
        self.last_poll_at: float = 0.0
        self.last_error: str | None = None
        self.ws_clients: set[WebSocket] = set()

        # 7) 按需挂载酷原连接器插件（完全可插拔；若已保存模板与酷原 4 层不兼容则优雅降级，不拖垮启动）
        self.kuyuan_client: KuyuanClient | None = None
        self.kuyuan_connector: KuyuanConnector | None = None
        if enable_kuyuan:
            self.kuyuan_client = KuyuanClient(base_url=upstream_url, token=upstream_token)
            try:
                self.kuyuan_connector = KuyuanConnector(
                    client=self.kuyuan_client,
                    core=self.core,
                    mapping=self.kuyuan_mapping,
                )
            except ValueError as exc:
                self.last_error = f"当前已保存模板与酷原 4 层映射不兼容，酷原连接器已暂停：{exc}"
                logger.warning("%s（可通过 PUT /api/schema 调整模板后自动恢复）", self.last_error)

    def close(self) -> None:
        if self.kuyuan_client is not None:
            self.kuyuan_client.close()
        self.store.close()

    def _restore_persisted_nodes(self) -> None:
        """启动时把 SQLite nodes 表里的历史对象按父子顺序装回内存 TwinCore。"""
        restored = 0
        for row in self.store.load_nodes():
            try:
                self.core.upsert_node(
                    node_id=row["nodeId"],
                    type_id=row["typeId"],
                    name=row["name"],
                    parent_id=row["parentId"],
                    attributes=row["attributes"],
                )
                restored += 1
            except ValueError as exc:
                logger.warning("跳过与当前模板不兼容的旧节点 %s: %s", row["nodeId"], exc)
        if restored:
            logger.info("已从 SQLite 恢复 %d 个持久化对象节点", restored)

    def _record_pending_alert(self, alert_obj: dict[str, Any]) -> None:
        with self._alert_lock:
            self._pending_alerts.append(alert_obj)

    def _pop_pending_alerts(self) -> list[dict[str, Any]]:
        with self._alert_lock:
            items = list(self._pending_alerts)
            self._pending_alerts.clear()
            return items

    def _on_core_event_persist(self, event: TwinEvent) -> None:
        """
        中枢事件持久化订阅者：
        - 节点新增/更新 -> 同步写入 SQLite nodes 表；
        - 节点删除      -> 同步从 SQLite nodes 表移除（不动历史曲线和告警表）；
        - 批量属性更新  -> 用 1 次事务批量写入 SQLite signal_samples 表（防止 I/O 风暴）。
        """
        if isinstance(event, NodeUpsertedEvent):
            self.store.save_node(
                node_id=event.node_id,
                type_id=event.type_id,
                name=event.name,
                parent_id=event.parent_id,
                attributes=event.attributes,
                updated_at=event.ts,
            )
        elif isinstance(event, NodesBatchUpsertedEvent):
            self.store.save_nodes_batch(
                [
                    {
                        "nodeId": ev.node_id,
                        "typeId": ev.type_id,
                        "name": ev.name,
                        "parentId": ev.parent_id,
                        "attributes": ev.attributes,
                    }
                    for ev in event.events
                ],
                updated_at=event.ts,
            )
        elif isinstance(event, NodeDeletedEvent):
            self.store.delete_nodes(event.deleted_ids)
        elif isinstance(event, PropertiesBatchUpdatedEvent):
            self.last_poll_at = event.ts
            samples = [
                {
                    "signalId": prop.node_id,
                    "deviceId": prop.parent_id or prop.attributes.get("deviceId", ""),
                    "ok": prop.ok,
                    "value": prop.value,
                    "quality": prop.quality,
                    "stale": prop.stale,
                    "at": prop.source_at,
                    "dataType": prop.attributes.get("dataType", "scalar"),
                }
                for prop in event.events
            ]
            self.store.save_samples(samples, collected_at=event.ts)

    def update_schema(
        self,
        schema_dict: dict[str, Any],
        mapping: dict[str, str] | None = None,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        """
        切换/演进类型模板图纸（与后台连接器步进互斥）：
        1. 始终先做通用 DAG 无环校验；若启用了酷原连接器则做四级同构校验；
        2. 存在具体对象时（无论手工还是酷原，一视同仁）：
           - 改名、新增类型、新增能力等无损兼容变更：直接热更新，保留全部已有对象；
           - 删除已有实例的类型、修改已有实例类型的 parentTypeId、移除已有实例能力、
             或在已有酷原节点时变更酷原 mapping：默认抛 SchemaConflictError（HTTP 409），
             仅当显式传入 force=True 时才清空重建并重置告警去重状态。
        """
        new_schema = TwinSchema.from_dict(schema_dict)
        validate_schema(new_schema)

        new_mapping = dict(mapping) if mapping is not None else dict(self.kuyuan_mapping)
        if self.kuyuan_connector is not None:
            validate_kuyuan_mapping(new_schema, new_mapping)

        with self._sync_lock:
            conflicts = self.core.find_schema_conflicts(new_schema)
            if self.kuyuan_connector is not None and new_mapping != self.kuyuan_mapping:
                kuyuan_count = len(self.core.find_node_ids_by_source("kuyuan"))
                if kuyuan_count > 0:
                    conflicts.append(
                        f"当前仍有 {kuyuan_count} 个酷原节点使用旧映射，变更 mapping 需清空重建"
                    )

            if conflicts and not force:
                raise SchemaConflictError(
                    "存在具体对象，拒绝破坏性模板变更（如需清空重建请传 force=true）："
                    + "；".join(conflicts)
                )

            need_clear = bool(conflicts)
            self.store.save_schema_config(new_schema.to_dict(), new_mapping)
            if need_clear:
                self.store.clear_nodes()
                self.core.set_schema(new_schema, clear_nodes=True)
                self.alerts.reset()
                self.kuyuan_mapping = new_mapping
                if self.kuyuan_connector is not None:
                    self.kuyuan_connector.set_mapping(new_mapping)
                    self.kuyuan_connector.resync_from_cache()
            else:
                self.core.set_schema(new_schema, clear_nodes=False)
                self.kuyuan_mapping = new_mapping
                if self.kuyuan_connector is not None:
                    self.kuyuan_connector.set_mapping(new_mapping)

            # 若此前因模板不兼容导致酷原连接器降级暂停，且新模板已满足酷原 4 层同构，则自动恢复挂载
            if self.enable_kuyuan and self.kuyuan_connector is None and self.kuyuan_client is not None:
                try:
                    self.kuyuan_connector = KuyuanConnector(
                        client=self.kuyuan_client,
                        core=self.core,
                        mapping=self.kuyuan_mapping,
                    )
                    self.last_error = None
                    logger.info("新模板已兼容酷原 4 层映射，酷原连接器已自动恢复挂载")
                except ValueError as exc:
                    self.last_error = f"当前模板与酷原 4 层映射不兼容，酷原连接器保持暂停：{exc}"

        return {
            "schema": self.core.schema.to_dict(),
            "mapping": self.kuyuan_mapping,
            "rebuilt": need_clear,
        }

    def build_ws_snapshot(self, new_alerts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        latest = self.core.get_latest_map()
        return {
            "type": "snapshot",
            "ts": self.last_poll_at or time.time(),
            "signalCount": len(latest),
            "signals": latest,
            "newAlerts": new_alerts if new_alerts is not None else [],
        }

    async def broadcast_ws(self, message: dict[str, Any]) -> None:
        if not self.ws_clients:
            return
        dead: list[WebSocket] = []
        for ws in list(self.ws_clients):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.ws_clients.discard(ws)

    def _handle_kuyuan_failure(self, exc: Exception) -> bool:
        """
        处理单次酷原采集失败：
        - 连续失败达到 upstream_fail_threshold 次才判定为上游失联（防止单次网络抖动误报）；
        - 失联时将酷原测点在内存中标为 stale（不污染历史库、不触发 183 条测点告警），
          并写入 1 条汇总级 upstream_disconnected 告警；
        - 返回 True 表示状态刚变化，需要立刻向 WebSocket 广播一帧快照。
        """
        self.last_error = str(exc)
        self._kuyuan_fail_streak += 1
        logger.error(
            "酷原同步失败（第 %d 次，%.1f 秒后重试）: %s",
            self._kuyuan_fail_streak,
            self.poll_interval_sec,
            exc,
        )
        if self._kuyuan_fail_streak < self.upstream_fail_threshold:
            return False

        kuyuan_ids = self.core.find_node_ids_by_source("kuyuan")
        marked = self.core.mark_nodes_stale(kuyuan_ids)
        alert_obj = self.alerts.report_upstream_status(
            "kuyuan",
            ok=False,
            message=f"酷原上游数据源失联（连续 {self._kuyuan_fail_streak} 次失败）：{exc}",
        )
        return marked > 0 or alert_obj is not None

    async def run_connector_loop(self) -> None:
        """后台连接器调度循环：每 2 秒推动酷原连接器步进一次，并把最新快照广播给网页。"""
        if not self.enable_kuyuan:
            logger.info("酷原连接器已关闭（纯离线自顶向下数字孪生模式）")
            return

        logger.info("酷原连接器后台同步已启动（间隔 %.1f 秒）", self.poll_interval_sec)

        def _step_locked() -> bool:
            with self._sync_lock:
                if self.kuyuan_connector is None:
                    return False
                self.kuyuan_connector.step()
                return True

        while True:
            try:
                ran = await asyncio.to_thread(_step_locked)
                if ran:
                    self._kuyuan_fail_streak = 0
                    self.last_error = None
                    self.alerts.report_upstream_status("kuyuan", ok=True)
                    new_alerts = self._pop_pending_alerts()
                    await self.broadcast_ws(self.build_ws_snapshot(new_alerts=new_alerts))
            except asyncio.CancelledError:
                logger.info("后台连接器循环正在优雅退出...")
                raise
            except Exception as exc:
                should_broadcast = self._handle_kuyuan_failure(exc)
                if should_broadcast:
                    new_alerts = self._pop_pending_alerts()
                    await self.broadcast_ws(self.build_ws_snapshot(new_alerts=new_alerts))

            await asyncio.sleep(self.poll_interval_sec)


def create_app(
    *,
    db_path: str | None = None,
    enable_kuyuan: bool | None = None,
    upstream_url: str | None = None,
    upstream_token: str | None = None,
    poll_interval_sec: float = 2.0,
) -> FastAPI:
    """工厂函数：组装并返回 FastAPI 应用实例。"""
    resolved_db = db_path or os.getenv("TWIN_DB_PATH", "runtime_data/twin_app/history.db")
    resolved_enable = (
        enable_kuyuan
        if enable_kuyuan is not None
        else os.getenv("TWIN_ENABLE_KUYUAN", "1") not in ("0", "false", "False")
    )
    resolved_url = upstream_url or os.getenv("TWIN_UPSTREAM_URL", "http://127.0.0.1:8790")
    resolved_token = (
        upstream_token
        if upstream_token is not None
        else os.getenv("TWIN_UPSTREAM_TOKEN", "simulator-read-token")
    )

    ctx = TwinAppContext(
        db_path=resolved_db,
        enable_kuyuan=resolved_enable,
        upstream_url=resolved_url,
        upstream_token=resolved_token,
        poll_interval_sec=poll_interval_sec,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.ctx = ctx
        task = asyncio.create_task(ctx.run_connector_loop())
        try:
            yield
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            ctx.close()

    app = FastAPI(
        title="中性原子量子计算机 · 自顶向下数字孪生系统",
        version="0.2.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ---- 托管前端网页 ----
    web_dir = Path(__file__).resolve().parent / "web"
    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(web_dir / "index.html")

    # ==================== 1. 系统状态与模板图纸接口 ====================

    @app.get("/api/status", summary="系统运行状态与健康度")
    def get_status() -> dict[str, Any]:
        unacked = ctx.store.list_alerts(limit=100, only_unacked=True)
        signal_nodes = ctx.core.find_nodes_by_capability(CAP_TIMESERIES_SIGNAL)
        scalar_count = sum(1 for n in signal_nodes if n.get("attributes", {}).get("dataType", "scalar") == "scalar")
        ok = (ctx.last_error is None) if not ctx.enable_kuyuan else (ctx.last_error is None and ctx.last_poll_at > 0)
        return {
            "ok": ok,
            "kuyuanEnabled": ctx.enable_kuyuan,
            "upstreamUrl": ctx.kuyuan_client.base_url if ctx.kuyuan_client else "offline-manual",
            "schemaId": ctx.core.schema.schema_id,
            "schemaName": ctx.core.schema.name,
            "lastPollAt": ctx.last_poll_at,
            "lastError": ctx.last_error,
            "trackedScalarSignals": scalar_count,
            "unackedAlertCount": len(unacked),
            "wsClients": len(ctx.ws_clients),
        }

    @app.get("/api/schema", summary="查看当前生效的类型模板骨架与酷原映射")
    def get_schema() -> dict[str, Any]:
        return {
            "schema": ctx.core.schema.to_dict(),
            "mapping": ctx.kuyuan_mapping,
        }

    @app.put("/api/schema", summary="修改类型模板骨架（存在对象时默认仅允许改名与新增类型；破坏性变更需 force=true）")
    async def put_schema(
        payload: dict[str, Any] = Body(...),
        force: bool = Query(default=False, description="是否强制清空不兼容的旧对象并按新模板重建"),
    ) -> dict[str, Any]:
        schema_dict = payload.get("schema")
        mapping = payload.get("mapping")
        resolved_force = bool(force or payload.get("force", False))
        if not isinstance(schema_dict, dict):
            raise HTTPException(status_code=422, detail="请求体必须包含 schema 对象")
        try:
            result = await asyncio.to_thread(ctx.update_schema, schema_dict, mapping, force=resolved_force)
        except SchemaConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        await ctx.broadcast_ws({"type": "tree_changed", "ts": time.time(), "reason": "schema_updated"})
        return {"ok": True, **result}

    # ==================== 2. 通用对象 CRUD 接口（不依赖酷原也能用！） ====================

    @app.get("/api/tree", summary="获取中枢里的统一递归对象树（附带最新实时值）")
    def get_tree() -> dict[str, Any]:
        return {
            "lastPollAt": ctx.last_poll_at,
            "schema": ctx.core.schema.to_dict(),
            "mapping": ctx.kuyuan_mapping,
            "nodes": ctx.core.get_tree(),
        }

    @app.post("/api/nodes", summary="按当前图纸手动创建一个对象节点")
    def create_node(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        node_id = str(payload.get("nodeId", "")).strip()
        type_id = str(payload.get("typeId", "")).strip()
        name = str(payload.get("name") or node_id).strip()
        parent_id = payload.get("parentId")
        attrs = dict(payload.get("attributes") or {})
        attrs.setdefault("source", "manual")  # 标记为人工创建，防止被连接器对账误删

        if not node_id or not type_id:
            raise HTTPException(status_code=422, detail="nodeId 和 typeId 不能为空")
        try:
            node = ctx.core.upsert_node(
                node_id=node_id,
                type_id=type_id,
                name=name,
                parent_id=parent_id,
                attributes=attrs,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "node": node}

    @app.patch("/api/nodes/{node_id:path}", summary="修改已有对象的名称或属性")
    def patch_node(node_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        existing = ctx.core.get_node(node_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"节点 '{node_id}' 不存在")
        new_name = str(payload.get("name", existing["name"])).strip()
        merged_attrs = dict(existing["attributes"])
        if isinstance(payload.get("attributes"), dict):
            merged_attrs.update(payload["attributes"])
        try:
            node = ctx.core.upsert_node(
                node_id=node_id,
                type_id=existing["typeId"],
                name=new_name,
                parent_id=existing["parentId"],
                attributes=merged_attrs,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "node": node}

    @app.delete("/api/nodes/{node_id:path}", summary="删除对象节点（级联删除子树，但保留历史曲线与告警）")
    def delete_node(node_id: str) -> dict[str, Any]:
        try:
            ev = ctx.core.delete_node(node_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"ok": True, "deletedIds": list(ev.deleted_ids)}

    @app.post("/api/nodes/{node_id:path}/property", summary="手动给指定对象写入一次实时属性值")
    async def push_node_property(node_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            ev = ctx.core.update_property(
                node_id,
                ok=bool(payload.get("ok", True)),
                value=payload.get("value"),
                quality=str(payload.get("quality", "good")),
                stale=bool(payload.get("stale", False)),
                source_at=payload.get("at"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        # 立刻把这次手工写入和可能触发的新告警广播给在线网页
        new_alerts = ctx._pop_pending_alerts()
        await ctx.broadcast_ws(ctx.build_ws_snapshot(new_alerts=new_alerts))
        return {"ok": True, "nodeId": ev.node_id, "value": ev.value, "newAlerts": new_alerts}

    # ==================== 3. 实时快照、历史曲线与告警接口 ====================

    @app.get("/api/signals/latest", summary="获取全部测点的最新实时快照")
    def get_latest_signals() -> dict[str, Any]:
        latest = ctx.core.get_latest_map()
        return {"lastPollAt": ctx.last_poll_at, "count": len(latest), "signals": latest}

    @app.get("/api/signals/{signal_id:path}/history", summary="查询单个测点的历史曲线")
    def get_signal_history(
        signal_id: str,
        since_seconds: float | None = Query(default=3600, ge=1),
        limit: int = Query(default=300, ge=1, le=5000),
    ) -> dict[str, Any]:
        since_ts = (time.time() - since_seconds) if since_seconds is not None else None
        points = ctx.store.query_history(signal_id=signal_id, since_ts=since_ts, limit=limit)
        return {"signalId": signal_id, "count": len(points), "points": points}

    @app.get("/api/alerts", summary="查询告警记录列表")
    def get_alerts(
        only_unacked: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=500),
    ) -> dict[str, Any]:
        items = ctx.store.list_alerts(limit=limit, only_unacked=only_unacked)
        return {"count": len(items), "alerts": items}

    @app.post("/api/alerts/{alert_id}/ack", summary="确认（消除）一条告警")
    def ack_alert(alert_id: int) -> dict[str, Any]:
        if not ctx.store.ack_alert(alert_id):
            raise HTTPException(status_code=404, detail=f"告警 {alert_id} 不存在或已确认")
        return {"ok": True, "alertId": alert_id}

    # ==================== 4. WebSocket 实时推送 ====================

    @app.websocket("/ws/live")
    async def websocket_live(ws: WebSocket) -> None:
        await ws.accept()
        ctx.ws_clients.add(ws)
        try:
            await ws.send_json(ctx.build_ws_snapshot())
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            ctx.ws_clients.discard(ws)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("TWIN_PORT", "8000"))
    uvicorn.run("twin_app.server:app", host="127.0.0.1", port=port, reload=False)
