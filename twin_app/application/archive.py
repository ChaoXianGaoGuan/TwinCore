"""TwinService 的采集归档命令。保留独立采样路径和单次事件分发语义。"""

import json
from hashlib import sha256

from ..domain.archive import ArrayInput, CaptureInput, CloseSession, SampleInput, SessionInput
from ..domain.core import Conflict, Missing, normalize_node_keys
from ..domain.signals import LatestValue, ResourceRef
from ..events.contracts import CaptureArchived
from . import ingestion


def prepare_samples(batch, capture_id=None):
    """在锁外校验二进制载荷。客户端不能用一个猜测的资源 ID 绕过内容验证。"""
    prepared, blobs = {}, {}
    total = 0
    for key, item in normalize_node_keys(batch).items():
        if isinstance(item, SampleInput):
            value = item.value
            if isinstance(value, ArrayInput):
                value, raw = value.materialize()
                total += len(raw)
                if total > 64 * 1024 * 1024:
                    raise ValueError("单次提交的数组总大小不能超过 64 MiB")
                blobs[value.resource_id] = raw
            fields = item.model_dump(exclude={"value"}, exclude_unset=True)
            item = LatestValue(value=value, **fields)
        elif item.capture_id is not None or isinstance(item.value, ResourceRef):
            raise ValueError("请通过采集接口提交完整的原始观测和数组内容")
        if capture_id:
            # 上游没有独立读数 ID 时，以批次建立同一个测点的稳定重试标识。
            identity = item.observation_id or "capture:" + sha256(capture_id.encode()).hexdigest()
            item = item.model_copy(update={"capture_id": capture_id, "observation_id": identity})
        prepared[key] = item
    return prepared, blobs


def capture_digest(header: dict, samples: dict[str, LatestValue]) -> str:
    """内容摘要覆盖每条观测及资源哈希。字段顺序和 JSON 空白不影响幂等。"""
    members = {}
    for key, item in samples.items():
        record = item.model_dump(mode="json", exclude={"origin"})
        if "source_id" not in item.model_fields_set:
            record["source_id"] = header["source_id"]
        members[key] = record
    # expected 只在提交时核对完整性。重试省略它或改变成员顺序不改变已归档的内容。
    payload = json.dumps([dict(header, expected=sorted(samples)), members],
                         sort_keys=True, ensure_ascii=False, allow_nan=False)
    return sha256(payload.encode("utf-8")).hexdigest()


class ArchiveCommands:
    def open_session(self, session: SessionInput):
        with self._writing():
            if session.source_id == "pipeline":
                raise Conflict("pipeline 是内部计算专用来源")
            archive = self.store.archive
            existing = archive.session(session.session_id)
            request = session.model_dump(mode="json")
            if existing:
                if any(existing[k] != value for k, value in request.items()):
                    raise Conflict("会话标识已被不同配置使用")
                return
            if session.subject_id is not None:
                self._state.core.get(session.subject_id)
            archive.save_session(dict(request, status="active", ended_at=None))

    def close_session(self, key: str, command: CloseSession):
        with self._writing():
            archive = self.store.archive
            record = archive.session(key)
            if record is None:
                raise Missing("实验会话不存在")
            if record["status"] != "active":
                if record["status"] == command.status and record["ended_at"] == command.ended_at:
                    return
                raise Conflict("会话已结束")
            last = archive.last_capture_end(key)
            if command.ended_at < record["started_at"] or (last is not None and command.ended_at < last):
                raise ValueError("结束时间早于会话开始或已归档的采集批次")
            archive.save_session(record | command.model_dump())

    def capture(self, request: CaptureInput):
        """整批成功后才允许读取归档和发布实时事件。相同请求重试不重复通知。"""
        self._accept_observations(request.source_id, request.samples, capture=request)

    def record_manual(self, key: str, sample: LatestValue) -> LatestValue:
        """返回校验时确定的产生方式，避免随后发生的来源变化影响响应。"""
        key = key.strip()
        return self._accept_observations("manual", {key: sample})[key]

    def _capture_clocks(self, header, samples, late, first):
        """只记判断依据，不向归档复制已被普通历史策略滤掉的值或观测标识。"""
        header["first_collected_at"] = first
        displaced, gaps = [], []
        for key, member in samples.items():
            current = self._latest.get(key)
            if not current or member.repeats(current):
                continue
            if key in late:
                displaced.append(key)
            # 时钟未前进就覆盖了一个未留存的独立身份。之后不能证明同刻新 ID 是否真正首次出现。
            if (not current.capture_id and current.quality == "good" and current.observation_id
                    and current.source_id == member.source_id
                    and self._order[key].timeline_at == first.get(key, member.timeline_at)
                    and not self.store.has_observation(key, current.source_id, current.observation_id)):
                gaps.append(key)
        if displaced:
            header["superseded_nodes"] = sorted(displaced)
        if gaps:
            header["unrecorded_ties"] = sorted(gaps)

    def _accept_observations(self, source, batch, *, capture=None, internal=False):
        if source == "pipeline" and not internal:
            raise Conflict("pipeline 是内部计算专用来源")
        archive = self.store.archive
        prepared, blobs = prepare_samples(batch, capture.capture_id if capture else None)
        header = digest = None
        if capture:
            header = capture.model_dump(mode="json", exclude={"samples"})
            header.update(status="completed", sample_count=len(prepared))
            digest = capture_digest(header, prepared)

        with archive.stage(blobs) as files, self._writing():
            if capture:
                previous = archive.digest(capture.capture_id)
                if previous:
                    if previous != digest:
                        raise Conflict("采集批次标识已被不同内容使用")
                    if blobs:
                        # 同内容重试可恢复丢失的文件，损坏内容需要人工确认，不静默覆盖。
                        archive.save(prepared, blobs, files)
                    return {}
                if capture.session_id:
                    session = archive.session(capture.session_id)
                    if session is None:
                        raise Missing("实验会话不存在")
                    if session["source_id"] != source or session["status"] != "active":
                        raise Conflict("会话来源不符或会话已结束")
                    if capture.started_at < session["started_at"]:
                        raise ValueError("采集时间早于会话开始")
            accepted, late = ingestion.samples(self._state, source, prepared, self._order)
            if capture and len(accepted) != len(prepared):
                raise Missing("采集批次包含不存在的测点")
            with self.store.sample_snapshot():
                superseded, restored, first = ingestion.check_identities(
                    accepted, self._latest, self._order, self.store.identified_samples)
            late |= superseded
            if capture or blobs:
                configs = {}
                if capture:
                    self._capture_clocks(header, accepted, late, first)
                    for key in accepted:
                        config = self._state.signals[key]
                        configs[key] = dict(name=self._state.core.get(key).name, origin=config.origin,
                                            data_spec=config.spec.model_dump(mode="json"))
                archive.save(accepted, blobs, files, capture=header, digest=digest, signals=configs)
            self._publish_observations(source, accepted, late, restored=restored)
            if capture:
                self._dispatch(CaptureArchived(capture.capture_id))
            return accepted
