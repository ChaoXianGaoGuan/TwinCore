from collections.abc import Callable

from fastapi import APIRouter

from ..application.service import TwinService


def build_router(service: Callable[[], TwinService], workload: Callable[[], dict]) -> APIRouter:
    router = APIRouter()

    # 返回磁盘监测结果、当前版本和各订阅者的健康状态。
    @router.get("/api/status")
    def status():
        return service().status()

    @router.get("/api/status/workload")
    def details():
        return workload()

    return router
