from collections.abc import Callable

from fastapi import APIRouter, HTTPException

from pydantic import Field

from ..domain.ontology import Key, Name, Record
from ..domain.archive import SampleInput
from ..domain.core import NodeMap
from ..application.service import TwinService


class Samples(Record):
    source_id: Key
    samples: NodeMap[SampleInput]


class Connections(Record):
    source_id: Key
    states: NodeMap[bool | None]


class SourceReport(Record):
    error: Name | None
    timeout_seconds: float | None = Field(None, gt=0, allow_inf_nan=False, strict=True)


def build_router(service: Callable[[], TwinService]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/sources/{source_id}/targets")
    def targets(source_id: Key, include_specs: bool = False):
        return service().targets(source_id, include_specs=include_specs)

    @router.put("/api/sources/{source_id}/status")
    def report(source_id: Key, status: SourceReport):
        service().report(source_id, status.error, status.timeout_seconds)
        return {"ok": True}

    @router.post("/api/connections/batch")
    def connections(batch: Connections):
        return service().update_connections(batch.source_id, batch.states)

    @router.post("/api/samples/batch")
    def samples(batch: Samples):
        try:
            skipped = service().ingest(batch.source_id, batch.samples)
        except OSError:
            raise HTTPException(503, "观测资源写入失败，请检查本地存储") from None
        return {"accepted": len(batch.samples) - skipped, "skipped": skipped}

    return router
