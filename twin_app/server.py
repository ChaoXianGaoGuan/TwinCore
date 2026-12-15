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
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .connectors.kuyuan import DEFAULT
from .core import Conflict, Missing
from .alerts import AlarmRule
from .signals import LatestValue
from .ontology import Key, Name, Record, TwinSchema
from .runtime import Runtime
from .service import TwinService
from .store import TwinStore


class Rename(Record):
    name: Name


class Create(Rename):
    node_id: Key | None = None
    type_id: Key
    parent_id: Name | None = None
    unit: str = ""
    value_type: Literal["number", "boolean", "string"] | None = None


class Observation(Record):
    value: float | int | str | bool
    quality: Literal["good", "bad", "stale"] = "good"


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = TwinStore(config.db)
        try:
            app.state.service = TwinService(store, DEFAULT)
            runtime = Runtime(app.state.service, config)
            runtime.start()
            try:
                yield
            finally:
                await asyncio.to_thread(runtime.close)
        finally:
            store.close()

    app = FastAPI(title="TwinCore", lifespan=lifespan)

    def service() -> TwinService:
        return app.state.service

    @app.exception_handler(ValueError)
    @app.exception_handler(Missing)
    async def rejected(request, exc):
        code = (
            409
            if isinstance(exc, Conflict)
            else 404 if isinstance(exc, Missing) else 422
        )
        return JSONResponse({"detail": str(exc)}, status_code=code)

    @app.exception_handler(sqlite3.Error)
    async def storage_error(request, exc):
        logging.exception("数据库访问失败")
        return JSONResponse(
            {"detail": "数据库操作失败，请检查本地存储"}, status_code=503
        )

    @app.get("/api/status")
    def status():
        return {"enabled": config.enabled, "revision": service().change.revision}

    @app.get("/api/schema")
    def schema():
        return service().template()

    @app.post("/api/schema/validate")
    def validate(template: TwinSchema):
        return {"conflicts": service().conflicts(template)}

    @app.put("/api/schema")
    def save(template: TwinSchema):
        service().update_schema(template)
        return template

    @app.get("/api/tree")
    def tree():
        return service().snapshot()

    @app.post("/api/nodes", status_code=201)
    def create(node: Create):
        return service().create_node(**node.model_dump())

    @app.patch("/api/nodes/{key}")
    def rename(key: str, payload: Rename):
        return service().rename(key, payload.name)

    @app.get("/api/nodes/{key}/delete-preview")
    def preview(key: str):
        return service().preview(key)

    @app.delete("/api/nodes/{key}")
    def delete(key: str, revision: int):
        return service().delete(key, revision)

    @app.post("/api/nodes/{key}/property")
    def write(key: str, payload: Observation):
        sample = LatestValue(**payload.model_dump(), collected_at=time.time())
        service().ingest("manual", {key: sample})
        return sample

    @app.get("/api/signals/latest")
    def latest():
        return service().snapshot()["latest"]

    @app.get("/api/signals/{key}/history")
    def history(key: str, limit: int = Query(100, ge=1, le=1000)):
        return service().history(key, limit)

    @app.get("/api/rules")
    def rules():
        return service().rules()

    @app.put("/api/rules/{rule_id}")
    def put_rule(rule_id: Key, rule: AlarmRule):
        if rule.rule_id != rule_id:
            raise ValueError("规则标识不一致")
        return service().put_rule(rule)

    @app.delete("/api/rules/{rule_id}")
    def delete_rule(rule_id: Key):
        service().delete_rule(rule_id)
        return {"ok": True}

    @app.get("/api/alerts")
    def incidents():
        return service().incidents()

    @app.post("/api/alerts/{alert_id}/ack")
    def ack(alert_id: int):
        service().ack(alert_id)
        return {"ok": True}

    @app.websocket("/ws/live")
    async def live(ws: WebSocket):
        """只通知快照版本，客户端可在断线重连后重新获取完整状态。"""
        await ws.accept()
        seen = -1
        try:
            while True:
                event = service().change
                if seen != event.revision:
                    await ws.send_json({"revision": event.revision, "kind": event.kind})
                    seen = event.revision
                try:
                    await asyncio.wait_for(ws.receive_text(), timeout=0.4)
                except TimeoutError:
                    pass
        except WebSocketDisconnect:
            pass

    app.mount("/", StaticFiles(directory=Path(__file__).with_name("web"), html=True))
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
