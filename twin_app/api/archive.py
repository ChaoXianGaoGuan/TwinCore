"""实验会话、完整采集批次与二进制观测内容。"""

from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Query, Response

from ..application.reads import ReadQueries
from ..application.service import TwinService
from ..domain.archive import CaptureInput, CloseSession, SessionInput
from ..domain.core import Missing
from ..domain.ontology import Key, Name
from ..domain.signals import ArchiveId


def build_router(service: Callable[[], TwinService], reads: Callable[[], ReadQueries]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/sessions")
    def sessions(source_id: Key | None = None, limit: int = Query(50, ge=1, le=200),
                 offset: int = Query(0, ge=0)):
        return reads().archive.list_sessions(source_id=source_id, limit=limit, offset=offset)

    @router.get("/api/sessions/{session_id}")
    def session(session_id: ArchiveId):
        try:
            return reads().archive.get_session(session_id)
        except KeyError:
            raise Missing("实验会话不存在") from None

    @router.post("/api/sessions")
    def create(command: SessionInput):
        service().open_session(command)
        return session(command.session_id)

    @router.post("/api/sessions/{session_id}/close")
    def close(session_id: ArchiveId, command: CloseSession):
        service().close_session(session_id, command)
        return session(session_id)

    @router.get("/api/captures")
    def captures(session_id: ArchiveId | None = None, source_id: Key | None = None,
                 kind: Name | None = None, limit: int = Query(50, ge=1, le=200),
                 offset: int = Query(0, ge=0)):
        return reads().archive.list_captures(session_id=session_id, source_id=source_id,
                                              kind=kind, limit=limit, offset=offset)

    @router.get("/api/captures/{capture_id}")
    def capture(capture_id: ArchiveId):
        try:
            return reads().archive.get_capture(capture_id)
        except KeyError:
            raise Missing("采集批次不存在") from None

    @router.post("/api/captures")
    def record(command: CaptureInput):
        try:
            service().capture(command)
        except OSError:
            raise HTTPException(503, "采集归档失败，请检查本地存储") from None
        return capture(command.capture_id)

    @router.get("/api/resources/{resource_id}")
    def resource(resource_id: str):
        try:
            raw = reads().archive.resource_bytes(resource_id)
        except KeyError:
            raise Missing("观测资源不存在") from None
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from None
        return Response(raw, media_type="application/octet-stream", headers={
            "Content-Disposition": f'attachment; filename="{resource_id}.bin"',
            "ETag": f'"{resource_id}"',
            "X-Content-Type-Options": "nosniff",
        })

    return router
