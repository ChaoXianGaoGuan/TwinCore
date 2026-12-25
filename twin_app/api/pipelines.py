"""流程、推理、运行与数据集接口。请求线程不等待后台批量导出。"""

import time
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field

from ..domain.ontology import Key, Record
from ..domain.pipeline import Algorithm, Derive, Options, Pipeline, Version


class Revision(Record):
    version: int = Field(gt=0)


class Switch(Revision):
    enabled: bool


class Preview(Record):
    pipeline: Pipeline
    options: Options = Options()


class TestInputs(Record):
    inputs: dict[Key, Any]


def build_router(service, engine):
    router = APIRouter(prefix="/api", tags=["Pipeline"])

    @router.get("/algorithms")
    def algorithms(request: Request):
        return dict(items=service().algorithms(), allowed_ports=engine().inference.allowed_ports,
                    simulation=engine().simulate is not None,
                    optical_demo=getattr(request.app.state, "optical_demo", False))

    @router.post("/algorithms", status_code=201)
    def register(algorithm: Algorithm):
        return engine().inference.register(algorithm)

    @router.post("/algorithms/{key}/{version}/test")
    def check_algorithm(key: Key, version: Version, payload: TestInputs):
        return engine().inference.test(key, version, payload.inputs)

    @router.get("/pipelines")
    def flows():
        return {"items": service().flows()}

    @router.post("/pipelines/validate")
    def validate(flow: Pipeline):
        plan = service().validate_flow(flow)
        return dict(valid=True, order=plan.order, ports=plan.ports, warnings=plan.warnings)

    @router.post("/pipelines/preview")
    def preview(body: Preview):
        return engine().preview(body.pipeline, body.options)

    @router.get("/pipelines/{key}")
    def flow(key: Key):
        return service().flow(key)

    @router.get("/pipelines/{key}/versions")
    def versions(key: Key):
        return {"items": service().flow_versions(key)}

    @router.put("/pipelines/{key}")
    def save(key: Key, flow: Pipeline):
        if key != flow.id:
            raise ValueError("流程标识不一致")
        return service().save_flow(flow)

    @router.post("/pipelines/{key}/publish")
    def publish(key: Key, body: Revision):
        return service().publish_flow(key, body.version)

    @router.post("/pipelines/{key}/enabled")
    def enable(key: Key, body: Switch):
        return engine().enable(key, body.version, body.enabled)

    @router.delete("/pipelines/{key}")
    def delete(key: Key, version: int):
        service().archive_flow(key, version)
        return {"ok": True}

    @router.post("/pipelines/{key}/runs", status_code=202)
    def run(key: Key, options: Options = Options()):
        return engine().submit(key, options)

    @router.get("/runs")
    def runs(pipeline_id: Key | None = None, limit: int = Query(50, ge=1, le=500),
             before_id: Key | None = None, after_id: Key | None = None, unknown_only: bool = False):
        rows = service().runs(pipeline_id, limit + 1, before_id=before_id, after_id=after_id,
                              unknown_only=unknown_only)
        # 反向翻页从锚点向新记录找。额外一行位于降序列表开头。
        items = rows[-limit:] if after_id else rows[:limit]
        more = len(rows) > limit
        older = items[-1]["id"] if items and (after_id or more) else None
        newer = items[0]["id"] if items and (before_id or (after_id and more)) else None
        return dict(items=items, older=older, newer=newer)

    @router.get("/runs/{key}")
    def detail(key: Key):
        return dict(service().run(key), server_time=time.time())

    @router.post("/runs/{key}/cancel")
    def cancel(key: Key):
        return engine().cancel(key)

    @router.get("/datasets")
    def datasets(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0, le=2**53-1),
                 q: str = Query("", max_length=256)):
        return service().datasets(limit, offset, q)

    @router.get("/datasets/{key}")
    def dataset(key: Key):
        return service().dataset(key)

    @router.post("/datasets/{key}/derive")
    def derive(key: Key, request: Derive):
        return service().derive_flow(key, request)

    @router.get("/datasets/{key}/download")
    def download(key: Key, format: Literal["csv", "zip"] = "csv"):
        item = service().dataset(key)
        path = engine().files.download(item, format)
        media = "application/zip" if format == "zip" else "text/csv"
        return FileResponse(path, filename=f"{key}.{format}", media_type=media)

    @router.post("/actions/{key}/confirm")
    def confirm(key: Key):
        return engine().resolve_action(key, True)

    @router.post("/actions/{key}/reject")
    def reject(key: Key):
        return engine().resolve_action(key, False)

    return router
