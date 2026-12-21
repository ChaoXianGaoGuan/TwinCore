from collections.abc import Callable

from fastapi import APIRouter, Query

from ..domain.alerts import AlarmRule
from ..domain.ontology import Key, Name
from ..application.reads import ReadQueries
from ..application.service import TwinService


def build_router(service: Callable[[], TwinService], reads: Callable[[], ReadQueries]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/alerts/history")
    def alarm_history(start: float | None = Query(None, allow_inf_nan=False),
                      end: float | None = Query(None, allow_inf_nan=False),
                      active: bool | None = None, acknowledged: bool | None = None,
                      node_id: Name | None = None, rule_id: Key | None = None,
                      limit: int = Query(30, ge=1, le=100), cursor: str | None = Query(None, max_length=1000)):
        return reads().alarms.page(start, end, active, acknowledged, node_id, rule_id, limit, cursor)

    @router.get("/api/alerts/active")
    def active_alerts():
        return reads().monitor.alerts()

    @router.get("/api/alerts/range")
    def alarm_range(start: float = Query(allow_inf_nan=False), end: float = Query(allow_inf_nan=False)):
        return reads().monitor.alerts(start, end)

    # 返回按规则标识索引的全部告警配置。
    @router.get("/api/rules")
    def rules():
        return service().rules()

    # 核对路径和正文中的标识，再创建或替换指定规则。
    @router.put("/api/rules/{rule_id}")
    def put_rule(rule_id: Key, rule: AlarmRule):
        if rule.rule_id != rule_id:
            raise ValueError("规则标识不一致")
        return service().put_rule(rule)

    # 移除规则并保留历史告警记录。
    @router.delete("/api/rules/{rule_id}")
    def delete_rule(rule_id: Key):
        service().delete_rule(rule_id)
        return {"ok": True}

    # 查询近期告警及其触发条件、确认状态和活动状态。
    @router.get("/api/alerts")
    def incidents():
        return reads().recent_incidents()

    # 将告警标为已确认，故障是否恢复由业务条件决定。
    @router.post("/api/alerts/{alert_id}/ack")
    def ack(alert_id: int):
        service().ack(alert_id)
        return {"ok": True}

    return router
