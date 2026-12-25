"""按实例选择历史样本。实时值和告警始终使用原始事件。"""

from ..events.contracts import ModelChanged, SamplesUpdated
from ..domain.signals import LatestValue


class HistoryRecorder:
    def __init__(self, policy, latest, save, seen, snapshot):
        """注入策略查询、历史读取和批量提交函数，缓存只存已提交的基准。"""
        self._policy = policy
        self._latest = latest
        self._save = save
        self._seen = seen
        self._snapshot = snapshot
        self._last: dict[str, LatestValue] = {}

    def handle_model(self, event: ModelChanged):
        """节点变更后释放受影响的缓存，后续按需从历史重新读取。"""
        if event.kind == "nodes":
            for key in event.keys:
                self._last.pop(key, None)

    def _keep(self, key: str, sample: LatestValue, late: bool) -> bool:
        """仅全量模式接收迟到数据，避免乱序读数被当作实时变化。"""
        policy = self._policy(key)
        if policy.mode == "disabled" or (late and policy.mode != "all"):
            return False
        previous = self._last.get(key)
        if previous is None:
            previous = self._latest(key)
            if previous is not None:
                self._last[key] = previous
        same_source = previous is not None and previous.source_id == sample.source_id
        # 缓存只含已提交的记录，失败重试仍可通过。同标识的迟到重传另查持久化索引。
        if previous is not None and sample.repeats(previous):
            return False
        if sample.quality == "good" and sample.observation_id is not None:
            if self._seen(key, sample.source_id, sample.observation_id):
                return False
        if not same_source or sample.quality != previous.quality or policy.mode == "all":
            return True
        if policy.mode == "interval":
            return sample.observed_at >= previous.observed_at + policy.interval_seconds
        return sample.value != previous.value

    def handle_samples(self, event: SamplesUpdated):
        """先批量提交再推进基准，写失败时下一批仍与上次成功保存的值比较。"""
        with self._snapshot():
            selected = {key: sample for key, sample in event.samples.items()
                        if self._keep(key, sample, key in event.late)}
        if not selected:
            return False  # 未执行写入，不能证明此前的存储故障已恢复。
        self._save(selected, event.late)
        self._last.update((k, v) for k, v in selected.items() if k not in event.late)
