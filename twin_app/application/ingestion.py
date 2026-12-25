"""整批校验通过前不改变已发布状态或实时值。"""

from collections.abc import Mapping

from ..domain.core import Conflict, Missing
from ..domain.signals import LatestValue, is_late
from ..domain.state import ConnectionState, State


def connections(
    state: State, source_id: str, states: Mapping[str, bool | None],
) -> tuple[State | None, list[str]]:
    changed = {}
    for key, online in states.items():
        current = state.connections.get(key)
        if not current:
            raise Missing(f"连接节点不存在：{key}")
        if current.source_id != source_id:
            raise Conflict("禁止跨来源更新连接状态")
        if online != current.online:
            changed[key] = ConnectionState(source_id=source_id, online=online)
    if not changed:
        return None, []
    candidate = state.candidate(state.core)
    candidate.connections.update(changed)
    return candidate, list(changed)


def samples(
    state: State, source: str, batch: Mapping[str, LatestValue], latest: Mapping[str, LatestValue],
) -> tuple[dict[str, LatestValue], frozenset[str]]:
    accepted = {}
    for key, sample in batch.items():
        # 省略来源时 LatestValue 也有 manual 默认值，只有显式声明才参与一致性校验。
        if "source_id" in sample.model_fields_set and sample.source_id != source:
            raise ValueError(f"测点 {key} 的 source_id 与批次来源不一致，请省略单条来源或填写相同值")
        if source != "manual" and key not in state.core.nodes:
            continue
        state.core.get(key)
        config = state.signals.get(key)
        if not config:
            raise ValueError("该实例没有时序数据能力")
        if config.source_id != source:
            raise Conflict("禁止跨来源写入")
        config.check_sample(sample)
        # 来源和产生方式由测点配置决定，禁止采样调用方把仿真真值声明成普通输入。
        sample = sample.model_copy(update={"source_id": source, "origin": config.origin})
        accepted[key] = sample
    late = frozenset(
        key for key, value in accepted.items() if is_late(value, latest.get(key))
    )
    return accepted, late
