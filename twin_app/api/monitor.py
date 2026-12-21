import time
from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, Query

from ..domain.ontology import Record
from ..domain.signals import LatestValue
from ..application.reads import ReadQueries
from ..application.service import TwinService


class Observation(Record):
    value: float | int | str | bool
    quality: Literal["good", "bad", "stale"] = "good"


def build_router(service: Callable[[], TwinService], reads: Callable[[], ReadQueries]) -> APIRouter:
    router = APIRouter()

    # 给手工观测补上采集时间并接收实时值，历史和告警结果另查订阅状态。
    @router.post("/api/nodes/{key}/property")
    def write(key: str, payload: Observation):
        sample = LatestValue(**payload.model_dump(), collected_at=time.time())
        service().ingest("manual", {key: sample})
        return sample

    # 返回已采集测点的最新值索引，未采集的节点没有条目。
    @router.get("/api/signals/latest")
    def latest():
        return service().snapshot()["latest"]

    # 按采集时间范围读取历史，单次最多返回 10000 条。
    @router.get("/api/signals/{key}/history/range")
    def history_range(key: str, start: float = Query(allow_inf_nan=False),
                      end: float = Query(allow_inf_nan=False), limit: int = Query(10000, ge=1, le=10000)):
        return reads().monitor.history(key, start, end, limit)

    @router.get("/api/signals/{key}/history")
    def history(key: str, limit: int = Query(100, ge=1, le=1000)):
        return reads().recent_history(key, limit)

    return router
