"""整批校验通过前不改变已发布状态或实时值。"""

from collections.abc import Callable, Iterable, Mapping

from ..domain.core import Conflict, Missing, normalize_node_keys
from ..domain.signals import LatestValue, is_late
from ..domain.state import ConnectionState, State


def connections(
    state: State, source_id: str, states: Mapping[str, bool | None],
) -> tuple[State | None, list[str]]:
    changed = {}
    for key, online in normalize_node_keys(states).items():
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


def check_identities(
    accepted: dict[str, LatestValue], latest: Mapping[str, LatestValue],
    order: Mapping[str, LatestValue],
    saved: Callable[[str, str, str], Iterable[LatestValue]],
) -> tuple[frozenset[str], dict[str, LatestValue], dict[str, float]]:
    """整批在发布前核对稳定身份。异常是采集状态，允许沿用原观测标识。"""
    superseded, restored, first_collected = set(), {}, {}
    for key, sample in accepted.items():
        if sample.quality != "good" or sample.observation_id is None:
            continue
        current = latest.get(key)
        # 已重采的界面时刻可能变新，关闭历史时只有排序基准还保留首报。
        original = order.get(key) if sample.capture_id else None
        for prior in (current, original, *saved(key, sample.source_id, sample.observation_id)):
            if prior is None or not sample.repeats(prior):
                continue
            if not sample.same_measurement(prior):
                raise Conflict(f"测点 {key} 的同一观测标识对应不同读数或源测量时间")
            if sample.capture_id and sample.source_at is None and prior.collected_at < sample.collected_at:
                first_collected[key] = min(first_collected.get(key, prior.collected_at), prior.collected_at)
            if current and current.source_id == sample.source_id:
                # 旧观测不能靠新轮询越过后来的读数或质量断点。同刻也按身份判断。
                if not sample.repeats(current) or sample.collected_at < current.collected_at:
                    superseded.add(key)
            else:
                # 关闭历史后重启可能没有实时值，仍沿用留存记录的原始测量基准。
                if key not in restored or prior.timeline_at < restored[key].timeline_at:
                    restored[key] = prior
            if prior.capture_id:
                if sample.capture_id and sample.capture_id != prior.capture_id:
                    raise Conflict(f"测点 {key} 的正常观测已归属其他采集批次")
                # 普通重采只刷新采集状态，不能将已归档读数变成独立输入。
                if not sample.capture_id:
                    accepted[key] = sample.model_copy(update={"capture_id": prior.capture_id})
    return frozenset(superseded), restored, first_collected
