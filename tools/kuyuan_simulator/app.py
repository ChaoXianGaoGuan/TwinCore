from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .config import SimulatorSettings
from .service import SimulatorService

STATIC = Path(__file__).parent / "static"


class ChannelPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str | None = None
    center: float | None = None
    amplitude: float | None = None
    periodSec: float | None = None
    booleanValue: bool | None = None
    trueProbability: float | None = None
    periodSamples: int | None = None
    sampleCount: int | None = None
    participatesInAll: bool | None = None
    deriveFromWaveform: bool | None = None


class CatalogSync(BaseModel):
    model_config = ConfigDict(extra="forbid")
    baseUrl: str = Field(min_length=1, max_length=300)


def create_app(settings: SimulatorSettings | None = None, service: SimulatorService | None = None) -> FastAPI:
    settings = settings or SimulatorSettings()
    simulator = service or SimulatorService(settings)
    @asynccontextmanager
    async def lifespan(application):
        try:
            yield
        finally:
            await application.state.task_simulator.close()

    app = FastAPI(title="酷原兼容模拟器控制台", version="2.1.0", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.simulator = simulator
    from .v2 import attach_v2
    attach_v2(app,simulator)
    from .tasks import attach_tasks
    attach_tasks(app, simulator)
    from .auth import attach_auth
    attach_auth(app, app.state.task_simulator)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.exception_handler(KeyError)
    async def missing_handler(_, exc: KeyError):
        return JSONResponse({"error": {"code": "not_found", "message": str(exc.args[0])}}, status_code=404)

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/console/status")
    async def console_status():
        return simulator.status()

    @app.get("/api/console/channels")
    async def console_channels():
        return simulator.channel_list()

    @app.patch("/api/console/channels/{point_id:path}")
    async def patch_channel(point_id: str, payload: ChannelPatch):
        try:
            return simulator.update_channel(unquote(point_id), payload.model_dump(exclude_none=True))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/console/channels/{point_id:path}/start")
    async def start_channel(point_id: str):
        return simulator.set_running(unquote(point_id), True)

    @app.post("/api/console/channels/{point_id:path}/stop")
    async def stop_channel(point_id: str):
        return simulator.set_running(unquote(point_id), False)

    @app.post("/api/console/start-all")
    async def start_all():
        return simulator.start_all()

    @app.post("/api/console/stop-all")
    async def stop_all():
        return simulator.stop_all()

    @app.post("/api/console/catalog/sync")
    async def sync_catalog(payload: CatalogSync):
        try:
            return await simulator.sync_catalog(payload.baseUrl)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.post("/api/console/catalog/reset")
    async def reset_catalog():
        return simulator.reset_catalog()

    @app.get("/api/v1/bootstrap")
    async def bootstrap():
        return simulator.bootstrap()

    @app.get("/api/v1/health")
    async def health():
        status = simulator.status()
        return {
            "ok": True,
            "healthy": True,
            "runtimeId": status["runtimeId"],
            "moduleTotal": len(simulator.raw_catalog["modules"]),
            "pointTotal": status["channelCount"],
            "runningPointTotal": status["runningCount"],
            "source": {"simulated": True},
        }

    @app.get("/api/v1/discovery")
    async def discovery():
        return {
            "apiVersion": simulator.raw_catalog.get("apiVersion", "1.4.0"),
            "capabilities": {"telemetry": True, "history": True, "waveform": True, "realtime": True},
            "source": {"simulated": True},
        }

    @app.get("/api/v1/modules/{module_id}/latest")
    async def module_latest(module_id: str):
        return simulator.latest_for_module(unquote(module_id))

    @app.get("/api/v1/points/{point_id}/latest")
    async def point_latest(point_id: str):
        sample = simulator.sample(unquote(point_id), count=True)
        if sample is None:
            raise HTTPException(404, "该测点当前没有数据")
        return sample

    @app.get("/api/v1/points/{point_id}/history")
    async def point_history(
        point_id: str,
        start: str,
        end: str,
        limit: int = Query(default=5000, ge=1, le=5000),
    ):
        try:
            return simulator.history(unquote(point_id), start, end, limit)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/v1/points/{point_id}/waveform")
    async def point_waveform(point_id: str):
        try:
            return simulator.waveform(unquote(point_id))
        except LookupError:
            return JSONResponse(
                {"error": {"code": "no_frame", "message": "暂无波形帧"}},
                status_code=404,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/v1/realtime-tickets")
    async def realtime_ticket():
        return simulator.issue_ticket()

    @app.websocket("/api/v1/realtime")
    async def realtime(ws: WebSocket, ticket: str = ""):
        if not simulator.consume_ticket(ticket):
            await ws.close(code=1008, reason="实时票据无效或已过期")
            return
        await ws.accept()
        try:
            request = await asyncio.wait_for(ws.receive_json(), timeout=10)
            requested = request.get("pointIds", []) if isinstance(request, dict) else []
            modules = set(request.get("moduleIds", [])) if isinstance(request, dict) else set()
            if not isinstance(requested, list) or len(requested) > 5000:
                await ws.close(code=1008, reason="订阅测点列表无效")
                return
            selected = {
                pid
                for pid in requested
                if isinstance(pid, str)
                and pid in simulator.channels
                and simulator.channels[pid].access.get("realtime")
            }
            selected.update(
                channel.pointId
                for channel in simulator.channels.values()
                if channel.moduleId in modules and channel.access.get("realtime")
            )
            point_ids = sorted(selected)
            runtime_id = simulator.runtime_id
            await ws.send_json({"type": "subscribed", "acceptedPoints": len(point_ids), "runtimeId": runtime_id})
            while True:
                await asyncio.sleep(1 / simulator.settings.refresh_hz)
                if simulator.runtime_id != runtime_id:
                    await ws.send_json({"type": "resync.required", "runtimeId": simulator.runtime_id})
                    return
                payload = simulator.realtime_values(point_ids)
                if payload["values"]:
                    await ws.send_json(payload)
                else:
                    await ws.send_json({"type": "heartbeat", "runtimeId": runtime_id})
        except (WebSocketDisconnect, TimeoutError, RuntimeError):
            return

    return app
