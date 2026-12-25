"""FastAPI 边界。导入时只创建路由，运行资源归 lifespan 所有。"""

import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .api import alarms, archive, ingestion, model, pipelines, system
from .api import monitor as monitor_api
from .application.execution import Execution
from .application.reads import ReadQueries
from .application.service import TwinService
from .bootstrap import build_runtime
from .config import Settings
from .domain.core import Conflict, Missing
from .domain.ontology import RelationType, TwinSchema
from .persistence.store import TwinStore
from .runtime.footprint import footprint
from .runtime.gateway import LiveGateway
from .runtime.monitor import SourceMonitor, StorageMonitor


def create_app(settings: Settings | None = None, *, infer=None, simulate=None, operations=None) -> FastAPI:
    """创建并注册工作台接口，数据库和监控任务留到应用启动时初始化。"""
    config = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """启动服务和磁盘监控，退出时先停止后台任务再关闭数据库。"""
        store = TwinStore(config.db)
        # 日志与本次应用同寿命，独立库不互相记录。日志写入失败不阻塞事件分发。
        diagnostics = logging.Logger("twin.platform", logging.INFO)
        if config.db != ":memory:":
            try:
                path = Path(config.db).with_suffix(".platform.log")
                handler = RotatingFileHandler(path, maxBytes=1024 * 1024, backupCount=3,
                                              encoding="utf-8", delay=True)
                handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
                diagnostics.addHandler(handler)
            except OSError:
                logging.warning("平台日志不可用")
        try:
            gateway = app.state.gateway = LiveGateway()
            runtime = build_runtime(store, TwinSchema(name="空白模型", relation_types=(
                RelationType(relation_type_id="measurement", name="监测", inverse_name="被监测", semantic="measurement"),
            )), gateway, diagnostics=diagnostics, operations=operations)
            service = app.state.service = runtime.service
            app.state.reads = runtime.reads
            app.state.execution = Execution(service, runtime.reads, config, infer, simulate)
            monitor = StorageMonitor(config.db, config.disk_thresholds)
            service.update_storage(await asyncio.to_thread(monitor.measure))
            stop = asyncio.Event()
            task = asyncio.create_task(monitor.run(service.update_storage, stop))
            sources = asyncio.create_task(SourceMonitor().run(service.check_sources, stop))
            try:
                yield
            finally:
                stop.set()
                await asyncio.to_thread(app.state.execution.close)
                await asyncio.gather(task, sources)
        finally:
            store.close()
            for handler in diagnostics.handlers:
                handler.close()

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

    def reads() -> ReadQueries:
        return app.state.reads

    def workload():
        return dict(queue=app.state.execution.workload(), files=footprint(config.db))

    app.include_router(system.build_router(service, workload))
    for module in (model, ingestion):
        app.include_router(module.build_router(service))
    for module in (monitor_api, alarms, archive):
        app.include_router(module.build_router(service, reads))
    app.include_router(pipelines.build_router(service, lambda: app.state.execution))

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

    @app.get("/studio/")
    @app.get("/studio")
    def studio():
        return RedirectResponse("/")

    bundle = Path(__file__).with_name("web") / "studio"
    if (bundle / "index.html").is_file():
        app.mount("/", StaticFiles(directory=bundle, html=True))
    else:
        @app.get("/")
        def build_help():
            return {"detail": "请在 frontend 执行 npm ci 和 npm run build 后重启服务"}
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
