"""实验归档只读接口。同页总数与记录共享数据库快照，原图按需校验后读取。"""

import json
import re
from hashlib import sha256
from pathlib import Path

from .base import ReadOnlyQueries


def _timing(raw):
    clock = json.loads(raw)
    result = {}
    for key in ("clock_id", "calibration_id"):
        value = clock.get(key)
        if isinstance(value, str) and 0 < len(value) <= 120:
            result[key] = value
    for key in ("start_s", "end_s", "exposure_start_s", "exposure_end_s", "settled_s", "sequence"):
        if type(clock.get(key)) in (float, int):
            result[key] = clock[key]
    if type(clock.get("valid")) is bool:
        result["valid"] = clock["valid"]
    return result


class ArchiveQueries(ReadOnlyQueries):
    def __init__(self, path, db, lock, root: Path | None):
        super().__init__(path, db, lock)
        self.root = root

    @staticmethod
    def _session(row) -> dict:
        return dict(json.loads(row[0]), capture_count=row[1])

    @staticmethod
    def _capture(row) -> dict:
        return dict({"sample_cursor": None} | json.loads(row[0]), seq=row[1], recorded_at=row[2])

    _SESSION = """SELECT body, (SELECT count(*) FROM captures c WHERE c.session_id=s.session_id)
                  FROM model_sessions s"""
    _CAPTURE = "SELECT body,seq,recorded_at FROM captures"

    def get_session(self, key: str) -> dict:
        rows = self._read(self._SESSION + " WHERE s.session_id=?", (key,))
        if not rows:
            raise KeyError(key)
        return self._session(rows[0])

    def capture_timing(self, keys: set[str]):
        """只导出通用时钟与适配器明确标记可交付的时间字段，不复制实验上下文。"""
        ids = sorted(keys)
        for i in range(0, len(ids), 128):
            group = ids[i:i + 128]
            placeholders = ",".join("?" for _ in group)
            rows = self._read(f"""SELECT capture_id,source_id,session_id,kind,seq,started_at,ended_at,
                                 recorded_at,CASE WHEN json_type(body,'$.context.export_timing')='object'
                                   THEN json_extract(body,'$.context.export_timing') END
                                 FROM captures WHERE capture_id IN ({placeholders}) ORDER BY capture_id""", group)
            if len(rows) != len(group):
                raise ValueError("数据集引用的采集批次不完整")
            for key, source, session, kind, seq, start, end, stored, timing in rows:
                record = dict(capture_id=key, source_id=source, session_id=session, kind=kind,
                              seq=seq, started_at=start, ended_at=end, recorded_at=stored)
                if timing is not None:
                    record["timing"] = _timing(timing)
                yield record

    def list_sessions(self, *, source_id=None, limit=50, offset=0) -> dict:
        where, args = (" WHERE source_id=?", (source_id,)) if source_id else ("", ())
        with self._snapshot() as db:
            total = db.execute("SELECT count(*) FROM model_sessions" + where, args).fetchone()[0]
            rows = db.execute(self._SESSION + where + " ORDER BY started_at DESC,rowid DESC LIMIT ? OFFSET ?",
                              (*args, limit, offset))
            return dict(total=total, items=[self._session(row) for row in rows])

    def get_capture(self, key: str) -> dict:
        with self._snapshot() as db:
            header = db.execute(self._CAPTURE + " WHERE capture_id=?", (key,)).fetchone()
            if not header:
                raise KeyError(key)
            members = db.execute("""SELECT node,body,signal,first_collected_at FROM capture_observations
                                  WHERE capture_id=?""", (key,))
            samples, signals, clocks = {}, {}, {}
            for node, body, signal, first in members:
                samples[node] = json.loads(body)
                signals[node] = json.loads(signal)
                if first is not None:
                    clocks[node] = first
            return dict(self._capture(header), samples=samples, signals=signals, first_collected_at=clocks)

    def list_captures(self, *, session_id=None, source_id=None, kind=None, limit=50, offset=0) -> dict:
        fields = {"session_id": session_id, "source_id": source_id, "kind": kind}
        filters = [f"{k}=?" for k, v in fields.items() if v is not None]
        args = [v for v in fields.values() if v is not None]
        where = " WHERE " + " AND ".join(filters) if filters else ""
        with self._snapshot() as db:
            total = db.execute("SELECT count(*) FROM captures" + where, args).fetchone()[0]
            rows = db.execute(self._CAPTURE + where + " ORDER BY started_at DESC,seq DESC LIMIT ? OFFSET ?",
                              (*args, limit, offset))
            return dict(total=total, items=[self._capture(row) for row in rows])

    def resource_bytes(self, uid: str) -> bytes:
        """只接受服务已登记的内容标识。文件缺失和损坏均不得冒充正常观测。"""
        if not re.fullmatch("[0-9a-f]{64}", uid):
            raise KeyError(uid)
        rows = self._read("SELECT object_no,nbytes,content FROM observation_resources WHERE resource_id=?", (uid,))
        if not rows:
            raise KeyError(uid)
        number, size, raw = rows[0]
        if self.root:
            try:
                file = self.root / f"{number}.bin"
                if file.is_symlink():
                    raise ValueError("归档资源不能是符号链接")
                with file.open("rb") as f:
                    raw = f.read(size + 1)
            except OSError as exc:
                raise ValueError("归档资源缺失或不可读") from exc
        if raw is None or len(raw) != size or sha256(raw).hexdigest() != uid:
            raise ValueError("归档资源长度或内容校验失败")
        return raw
