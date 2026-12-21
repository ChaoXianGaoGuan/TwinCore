"""按实例选择历史样本。实时值和告警始终使用原始事件。"""

from ..events.contracts import ModelChanged, SamplesUpdated
from ..domain.signals import LatestValue


class HistoryRecorder:
    def __init__(self, policy, latest, save):
        """注入策略查询、历史读取和批量提交函数，缓存只存已提交的基准。"""
        self._policy = policy
        self._latest = latest
        self._save = save
        self._last: dict[str, LatestValue] = {}

    def handle_model(self, event: ModelChanged):
        """节点变更后释放受影响的缓存，后续按需从历史重新读取。"""
        if event.kind == "nodes":
            for key in event.keys:
                self._last.pop(key, None)

    def _keep(self, key: str, sample: LatestValue, late: bool) -> bool:
        """仅全量模式接收迟到数据，避免乱序读数被当作实时变化。"""
        policy = self._policy(key)
        if policy.mode == "all":
            return True
        if policy.mode == "disabled" or late:
            return False

        previous = self._last.get(key)
        if previous is None:
            previous = self._latest(key)
            if previous is None:
                return True
            self._last[key] = previous
        if policy.mode == "interval":
            return sample.collected_at >= previous.collected_at + policy.interval_seconds
        return sample.value != previous.value or sample.quality != previous.quality

    def handle_samples(self, event: SamplesUpdated):
        """先批量提交再推进基准，写失败时下一批仍与上次成功保存的值比较。"""
        selected = {key: sample for key, sample in event.samples.items()
                    if self._keep(key, sample, key in event.late)}
        if not selected:
            return False  # 未执行写入，不能证明此前的存储故障已恢复。
        self._save(selected, event.late)
        self._last.update((k, v) for k, v in selected.items() if k not in event.late)
