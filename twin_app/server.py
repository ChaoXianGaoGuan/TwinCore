"""FastAPI 边界。导入时只创建路由，运行资源归 lifespan 所有。"""

import asyncio
import logging
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import Field
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .bootstrap import build_service
from .runtime.gateway import LiveGateway
from .runtime.monitor import StorageMonitor
from .domain.core import Conflict, Missing, Relation
from .domain.alerts import AlarmRule
from .domain.signals import HistoryPolicy, LatestValue
from .domain.ontology import EntityType, Key, Name, Record, Scalar, TwinSchema
from .domain.state import NewNode
from .application.service import TwinService
from .persistence.store import TwinStore


class ManualSignal(Record):
    unit: str = ""
    value_type: Literal["number", "boolean", "string"] = "number"


class Edit(Record):
    history: HistoryPolicy | None = None
    source_id: Key | None = None
    name: Name | None = None
    parent_id: Name | None = None
    properties: dict[Key, Scalar] | None = None
    signal: ManualSignal | Literal[False] | None = None
    connection: bool | None = None


class Create(Record):
    history: HistoryPolicy | None = None
    source_id: Key = "manual"
    name: Name
    properties: dict[Key, Scalar] | None = None
    connection: bool = False
    node_id: Key | None = None
    type_id: Key
    parent_id: Name | None = None
    unit: str = ""
    value_type: Literal["number", "boolean", "string"] | None = None


class Observation(Record):
    value: float | int | str | bool
    quality: Literal["good", "bad", "stale"] = "good"


class ModelBatch(Record):
    model_id: Name
    revision: int
    entity_types: list[EntityType] = Field(default_factory=list)
    entries: list[NewNode] = Field(default_factory=list)
    rules: list[AlarmRule] = Field(default_factory=list)


class Samples(Record):
    source_id: Key
    samples: dict[Name, LatestValue]


class Connections(Record):
    source_id: Key
    states: dict[Name, bool | None]


class SourceReport(Record):
    error: Name | None


def create_app(settings: Settings | None = None) -> FastAPI:
    """创建并注册工作台接口，数据库和监控任务留到应用启动时初始化。"""
    config = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """启动服务和磁盘监控，退出时先停止后台任务再关闭数据库。"""
        store = TwinStore(config.db)
        try:
            gateway = app.state.gateway = LiveGateway()
            service = app.state.service = build_service(store, TwinSchema(name="空白模型"), gateway)
            monitor = StorageMonitor(config.db, config.disk_thresholds)
            service.update_storage(await asyncio.to_thread(monitor.measure))
            stop = asyncio.Event()
            task = asyncio.create_task(monitor.run(service.update_storage, stop))
            try:
                yield
            finally:
                stop.set()
                await task
        finally:
            store.close()

    app = FastAPI(title="TwinCore", lifespan=lifespan)

    def service() -> TwinService:
        """取得本次应用启动时创建的共享业务服务。"""
        return app.state.service

    # 将业务冲突、节点缺失和输入错误分别映射为 409、404 和 422。
    @app.exception_handler(ValueError)
    @app.exception_handler(Missing)
    async def rejected(request, exc):
        code = (
            409
            if isinstance(exc, Conflict)
            else 404 if isinstance(exc, Missing) else 422
        )
        return JSONResponse({"detail": str(exc)}, status_code=code)

    # 记录数据库异常并返回 503，避免向客户端暴露底层错误详情。
    @app.exception_handler(sqlite3.Error)
    async def storage_error(request, exc):
        logging.exception("数据库访问失败")
        return JSONResponse(
            {"detail": "数据库操作失败，请检查本地存储"}, status_code=503
        )

    # 返回磁盘监测结果、当前版本和各订阅者的健康状态。
    @app.get("/api/status")
    def status():
        return service().status()

    # 读取当前生效的实体和关系类型模板。
    @app.get("/api/schema")
    def schema():
        return service().template()

    # 预检模板与现有实例之间的冲突，不保存草稿。
    @app.post("/api/schema/validate")
    def validate(template: TwinSchema):
        return service().preview_schema(template)

    # 提交模板及受影响的能力配置，成功后返回新模板。
    @app.put("/api/schema")
    def save(template: TwinSchema, confirmation: str | None = None):
        service().update_schema(template, confirmation)
        return template

    # 一次返回实例拓扑、各类索引、最新值和版本信息。
    @app.get("/api/tree")
    def tree():
        return service().snapshot(include_status=True)

    # 所有来源共用追加接口，整批成功后才对外可见。
    @app.post("/api/model/batch")
    def add_batch(batch: ModelBatch):
        return service().add_batch(batch.model_id, batch.revision, batch.entity_types,
                                   batch.entries, batch.rules)

    @app.get("/api/sources/{source_id}/targets")
    def targets(source_id: Key):
        return service().targets(source_id)

    @app.put("/api/sources/{source_id}/status")
    def report(source_id: Key, status: SourceReport):
        service().report(source_id, status.error)
        return {"ok": True}

    @app.post("/api/connections/batch")
    def connections(batch: Connections):
        return service().update_connections(batch.source_id, batch.states)

    @app.post("/api/samples/batch")
    def samples(batch: Samples):
        skipped = service().ingest(batch.source_id, batch.samples)
        return {"accepted": len(batch.samples) - skipped, "skipped": skipped}

    # 按请求创建人工实例，成功后返回节点及其最终标识。
    @app.post("/api/nodes", status_code=201)
    def create(node: Create):
        return service().create_node(**node.model_dump())

    # 仅提交待改字段，显式 parent_id=null 表示移动到根。
    @app.patch("/api/nodes/{key}")
    def edit(key: str, payload: Edit):
        return service().edit_node(key, **payload.model_dump(exclude_unset=True))

    # 关系和归属独立，端点引用的完整性由候选拓扑检查。
    @app.get("/api/nodes/{key}/relations")
    def related(key: str, direction: Literal["in", "out", "both"] = "both"):
        return service().related(key, direction)

    @app.put("/api/relations/{rid}")
    def put_relation(rid: Key, relation: Relation):
        return service().change_relation(rid, relation)

    @app.delete("/api/relations/{rid}")
    def delete_relation(rid: Key):
        service().change_relation(rid, None)
        return {"ok": True}

    # 列出整棵待删除子树并提供确认删除所需的结构版本号。
    @app.get("/api/nodes/{key}/delete-preview")
    def preview(key: str):
        return service().preview(key)

    # 校验预览版本后删除子树，返回已删除的节点标识。
    @app.delete("/api/nodes/{key}")
    def delete(key: str, revision: int):
        return service().delete(key, revision)

    # 给手工观测补上采集时间并接收实时值，历史和告警结果另查订阅状态。
    @app.post("/api/nodes/{key}/property")
    def write(key: str, payload: Observation):
        sample = LatestValue(**payload.model_dump(), collected_at=time.time())
        service().ingest("manual", {key: sample})
        return sample

    # 返回已采集测点的最新值索引，未采集的节点没有条目。
    @app.get("/api/signals/latest")
    def latest():
        return service().snapshot()["latest"]

    # 查询指定测点最近的历史记录，单次最多返回 1000 条。
    @app.get("/api/signals/{key}/history/range")
    def history_range(key: str, start: float = Query(allow_inf_nan=False),
                      end: float = Query(allow_inf_nan=False), limit: int = Query(10000, ge=1, le=10000)):
        return service().monitor_queries.history(key, start, end, limit)

    @app.get("/api/alerts/history")
    def alarm_history(start: float | None = Query(None, allow_inf_nan=False),
                      end: float | None = Query(None, allow_inf_nan=False),
                      active: bool | None = None, acknowledged: bool | None = None,
                      node_id: Name | None = None, rule_id: Key | None = None,
                      limit: int = Query(30, ge=1, le=100), cursor: str | None = Query(None, max_length=1000)):
        return service().alarm_queries.page(start, end, active, acknowledged, node_id, rule_id, limit, cursor)

    @app.get("/api/alerts/active")
    def active_alerts():
        return service().monitor_queries.alerts()

    @app.get("/api/alerts/range")
    def alarm_range(start: float = Query(allow_inf_nan=False), end: float = Query(allow_inf_nan=False)):
        return service().monitor_queries.alerts(start, end)

    @app.get("/api/signals/{key}/history")
    def history(key: str, limit: int = Query(100, ge=1, le=1000)):
        return service().history(key, limit, include_late=True)

    # 返回按规则标识索引的全部告警配置。
    @app.get("/api/rules")
    def rules():
        return service().rules()

    # 核对路径和正文中的标识，再创建或替换指定规则。
    @app.put("/api/rules/{rule_id}")
    def put_rule(rule_id: Key, rule: AlarmRule):
        if rule.rule_id != rule_id:
            raise ValueError("规则标识不一致")
        return service().put_rule(rule)

    # 移除规则并保留历史告警记录。
    @app.delete("/api/rules/{rule_id}")
    def delete_rule(rule_id: Key):
        service().delete_rule(rule_id)
        return {"ok": True}

    # 查询近期告警及其触发条件、确认状态和活动状态。
    @app.get("/api/alerts")
    def incidents():
        return service().incidents()

    # 将告警标为已确认，故障是否恢复由业务条件决定。
    @app.post("/api/alerts/{alert_id}/ack")
    def ack(alert_id: int):
        service().ack(alert_id)
        return {"ok": True}

    @app.websocket("/ws/live")
    async def live(ws: WebSocket):
        """首次连接先要求同步，之后按版本发送业务增量。"""
        await ws.accept()
        queue = asyncio.Queue(maxsize=32)
        listeners = app.state.gateway.listeners
        listeners.add(queue)

        async def send_changes():
            """不持有业务锁；浏览器过慢时仅影响自己的发送队列。"""
            await ws.send_json(dict(kind="resync", revision=service().change.revision))
            while True:
                await ws.send_json(await queue.get())

        async def disconnected():
            """持续接收客户端消息，断开时让外层协程及时清理监听任务。"""
            while True:
                await ws.receive_text()

        tasks = [asyncio.create_task(send_changes()), asyncio.create_task(disconnected())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except WebSocketDisconnect:
            pass
        finally:
            listeners.discard(queue)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    app.mount("/", StaticFiles(directory=Path(__file__).with_name("web"), html=True))
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
