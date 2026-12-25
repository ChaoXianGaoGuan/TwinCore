import time
from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, Query

from pydantic import Field

from ..domain.ontology import Name, Record
from ..domain.signals import LatestValue
from ..application.reads import ReadQueries
from ..application.service import TwinService


class Window(Record):
    start: float = Field(allow_inf_nan=False)
    end: float = Field(allow_inf_nan=False)


class Trends(Window):
    node_ids: list[Name] = Field(min_length=1, max_length=6)


class Records(Window):
    node_id: Name
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=2000)


class Observation(Record):
    value: float | int | str | bool
    quality: Literal["good", "bad", "stale"] = "good"


def build_router(service: Callable[[], TwinService], reads: Callable[[], ReadQueries]) -> APIRouter:
    router = APIRouter()

    # 给手工观测补上采集时间并接收实时值，历史和告警结果另查订阅状态。
    @router.post("/api/nodes/property")
    @router.post("/api/nodes/{key}/property")
    def write(key: str, payload: Observation):
        sample = LatestValue(**payload.model_dump(), collected_at=time.time())
        return service().record_manual(key, sample)

    # 返回已采集测点的最新值索引，未采集的节点没有条目。
    @router.get("/api/signals/latest")
    def latest():
        return service().snapshot()["latest"]

    @router.post("/api/history/trends")
    def trends(payload: Trends):
        return reads().history.trends(payload.node_ids, payload.start, payload.end)

    @router.post("/api/history/records")
    def records(payload: Records):
        return reads().history.records(payload.node_id, payload.start, payload.end, payload.limit, payload.cursor)

    # 按观测及质量变化时间范围读取历史，单次最多返回 10000 条。
    @router.get("/api/signals/history/range")
    @router.get("/api/signals/{key}/history/range")
    def history_range(key: str, start: float = Query(allow_inf_nan=False),
                      end: float = Query(allow_inf_nan=False), limit: int = Query(10000, ge=1, le=10000)):
        return reads().monitor.history(key, start, end, limit)

    @router.get("/api/signals/history")
    @router.get("/api/signals/{key}/history")
    def history(key: str, limit: int = Query(100, ge=1, le=1000)):
        return reads().recent_history(key, limit)

    return router
