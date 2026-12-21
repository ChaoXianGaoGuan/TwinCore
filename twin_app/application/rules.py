"""告警规则与反向索引只在候选状态上同步更新。"""

from ..domain.alerts import AlarmRule
from ..domain.core import Missing
from ..domain.state import State


def put(state: State, rule: AlarmRule) -> State:
    candidate = state.candidate(state.core)
    candidate.put_rule(rule)
    return candidate


def delete(state: State, rule_id: str) -> State:
    if rule_id not in state.rules:
        raise Missing("告警规则不存在")
    candidate = state.candidate(state.core)
    candidate.drop_rule(rule_id)
    return candidate
