"""采集归档与不可变资源。文件暂存不占服务锁，提交时先就位文件再发布数据库引用。"""

import json
import logging
import math
import os
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..domain.core import Conflict
from ..domain.signals import LatestValue, ResourceRef


_MEMBER_TIME = """CASE WHEN json_extract({table}body,'$.quality')='good'
    THEN coalesce(json_extract({table}body,'$.source_at'),json_extract({table}body,'$.collected_at'))
    ELSE json_extract({table}body,'$.collected_at') END"""
UNCERTAIN_ORDER = "(json_extract(body,'$.sample_cursor') IS NULL OR json_type(body,'$.unrecorded_ties') IS NOT NULL)"


def _prepare_capture_clocks(db):
    """实时确认、重启恢复与只读选样共用一份首报依据。原始成员和摘要保持不变。"""
    # 采集结束后仍可能收到质量变化，不能按批次结束时刻筛掉撤销记录。
    db.execute(f"""CREATE INDEX IF NOT EXISTS captured_time
                  ON capture_samples(node,{_MEMBER_TIME.format(table="")})""")
    # 同刻直接归档时，只需另外复核缺少顺序依据的批次。
    db.execute(f"""CREATE INDEX IF NOT EXISTS uncertain_captures
                  ON captures(session_id,source_id,kind,seq) WHERE {UNCERTAIN_ORDER}""")
    # 旧库只从已留存的相同身份推断更早的时刻。新批次即便关闭历史，也能保留已知首报。
    # 先按成员的标识或时间索引定位，再用主键读取批次，避免确认一次许可遍历整个会话。
    db.execute(f"""CREATE VIEW IF NOT EXISTS capture_observations AS
        SELECT s.capture_id,s.node,s.body,s.signal,c.seq,c.session_id,c.source_id,c.kind,
               {_MEMBER_TIME.format(table="s.")} AS reported_at,
               CASE WHEN json_type(c.body,'$.first_collected_at') IS NOT NULL THEN
                  (SELECT value FROM json_each(c.body,'$.first_collected_at') WHERE key=s.node)
               ELSE
                  (SELECT min(CASE WHEN p.timeline_at<json_extract(s.body,'$.collected_at')
                                   THEN p.timeline_at END) FROM samples p
                   WHERE p.node=s.node AND json_extract(p.body,'$.quality')='good'
                   AND json_extract(p.body,'$.source_id')=json_extract(s.body,'$.source_id')
                   AND json_extract(p.body,'$.observation_id')=json_extract(s.body,'$.observation_id')
                   AND json_extract(p.body,'$.source_at') IS NULL AND json_extract(s.body,'$.source_at') IS NULL
                   AND json_extract(p.body,'$.capture_id') IS NULL AND json_extract(s.body,'$.quality')='good')
               END AS first_collected_at
        FROM capture_samples s CROSS JOIN captures c ON c.capture_id=s.capture_id""")


class ArchiveStore:
    def __init__(self, db, path):
        self.db = db
        self.root = None if str(path) == ":memory:" else Path(f"{path}.objects").resolve()
        self._last_recorded = -math.inf
        db.executescript("""
            CREATE TABLE IF NOT EXISTS model_sessions(
                session_id TEXT PRIMARY KEY, source_id TEXT NOT NULL,
                started_at REAL NOT NULL, ended_at REAL, body TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS sessions_by_time ON model_sessions(started_at);
            CREATE TABLE IF NOT EXISTS captures(
                seq INTEGER PRIMARY KEY, capture_id TEXT NOT NULL UNIQUE,
                session_id TEXT, source_id TEXT NOT NULL, kind TEXT NOT NULL,
                started_at REAL NOT NULL, ended_at REAL NOT NULL, recorded_at REAL NOT NULL,
                body TEXT NOT NULL, digest TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS captures_by_session ON captures(session_id,started_at);
            CREATE INDEX IF NOT EXISTS captures_by_time ON captures(started_at);
            CREATE INDEX IF NOT EXISTS captures_by_trigger ON captures(source_id,kind,seq);
            CREATE INDEX IF NOT EXISTS capture_session_end ON captures(session_id,ended_at,seq);
            CREATE INDEX IF NOT EXISTS capture_session_replay ON captures(session_id,max(ended_at,recorded_at),seq);
            CREATE INDEX IF NOT EXISTS capture_kind_end ON captures(kind,ended_at,seq);
            CREATE INDEX IF NOT EXISTS capture_kind_replay ON captures(kind,max(ended_at,recorded_at),seq);
            CREATE TABLE IF NOT EXISTS capture_samples(
                capture_id TEXT NOT NULL, node TEXT NOT NULL,
                body TEXT NOT NULL, signal TEXT NOT NULL, PRIMARY KEY(capture_id,node)
            );
            CREATE INDEX IF NOT EXISTS captured_nodes ON capture_samples(node,capture_id);
            CREATE UNIQUE INDEX IF NOT EXISTS original_capture ON capture_samples(
                node,json_extract(body,'$.source_id'),json_extract(body,'$.observation_id'))
                WHERE json_extract(body,'$.quality')='good';
            CREATE TABLE IF NOT EXISTS observation_resources(
                object_no INTEGER PRIMARY KEY, resource_id TEXT NOT NULL UNIQUE,
                nbytes INTEGER NOT NULL, content BLOB
            );
        """)

        _prepare_capture_clocks(db)

    def next_recorded_at(self) -> float:
        """同一服务锁内为普通批量和采集批次排序，不将旧进程的时钟偏差带到新进程。"""
        now = time.time_ns() / 1_000_000_000
        # Windows 的系统时钟可能连续多次返回同一值。用下一个可表示的浮点秒区分提交。
        self._last_recorded = max(now, math.nextafter(self._last_recorded, math.inf))
        return self._last_recorded

    def has_samples(self, key: str) -> bool:
        row = self.db.execute("SELECT 1 FROM capture_samples WHERE node=? LIMIT 1", (key,)).fetchone()
        return row is not None

    def session(self, key: str) -> dict | None:
        row = self.db.execute("SELECT body FROM model_sessions WHERE session_id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def last_capture_end(self, session_id: str) -> float | None:
        row = self.db.execute("SELECT max(ended_at) FROM captures WHERE session_id=?", (session_id,)).fetchone()
        return row[0]

    def save_session(self, record: dict):
        with self.db:
            self.db.execute("""
                INSERT INTO model_sessions(session_id,source_id,started_at,ended_at,body) VALUES(?,?,?,?,?)
                ON CONFLICT(session_id) DO UPDATE SET ended_at=excluded.ended_at,body=excluded.body
            """, (record["session_id"], record["source_id"], record["started_at"], record["ended_at"],
                  json.dumps(record, ensure_ascii=False, allow_nan=False)))

    def digest(self, key: str) -> str | None:
        row = self.db.execute("SELECT digest FROM captures WHERE capture_id=?", (key,)).fetchone()
        return row[0] if row else None

    @contextmanager
    def stage(self, blobs: dict[str, bytes]):
        """只暂存内容，不建立可查询索引。内存库始终使用库内 BLOB，测试不落盘。"""
        files: dict[str, Path] = {}
        try:
            if self.root and blobs:
                self.root.mkdir(parents=True, exist_ok=True)
                for uid, raw in blobs.items():
                    with NamedTemporaryFile(dir=self.root, suffix=".part", delete=False) as handle:
                        files[uid] = Path(handle.name)
                        handle.write(raw)
                        handle.flush()
                        os.fsync(handle.fileno())
            yield files
        finally:
            for file in files.values():
                self._cleanup(file)

    @staticmethod
    def _cleanup(file: Path):
        # 归档已提交时，不能因为暂存文件清理失败让调用方误以为需要重发观测。
        try:
            file.unlink(missing_ok=True)
        except OSError:
            logging.warning("归档文件清理失败，请停机核查 %s", file, exc_info=True)

    def _publish_file(self, number: int, raw: bytes, staged: Path, created: list[Path]):
        # 短文件名由不可变索引分配，避免外部标识进入路径和 Windows 长路径问题。
        target = self.root / f"{number}.bin"
        if target.is_symlink():
            raise OSError("归档资源不能是符号链接")
        if target.exists():
            # 旧备份残留、崩溃遗留文件或内容损坏时，不能直接覆盖已有证据。
            with target.open("rb") as f:
                if f.read(len(raw) + 1) != raw:
                    raise OSError("归档位置已有不匹配的内容，请停机核查")
            return
        os.replace(staged, target)
        created.append(target)

    @contextmanager
    def resources(self, samples: dict[str, LatestValue], blobs: dict[str, bytes], files: dict[str, Path]):
        """资源登记与引用它的归档或计算结果共用事务。回滚只清理本次新建的文件。"""
        created = []
        try:
            with self.db:
                for uid in {v.value.resource_id for v in samples.values() if isinstance(v.value, ResourceRef)}:
                    raw = blobs[uid]
                    self.db.execute("INSERT OR IGNORE INTO observation_resources(resource_id,nbytes,content) "
                                    "VALUES(?,?,?)", (uid, len(raw), None if self.root else raw))
                    if self.root:
                        row = self.db.execute("SELECT object_no,nbytes FROM observation_resources WHERE resource_id=?",
                                              (uid,)).fetchone()
                        if row[1] != len(raw):
                            raise OSError("归档索引长度不一致，请停机核查")
                        self._publish_file(row[0], raw, files[uid], created)
                yield
        except BaseException:
            for file in created:
                self._cleanup(file)
            raise

    def save(self, samples: dict[str, LatestValue], blobs: dict[str, bytes], files: dict[str, Path],
             *, capture: dict | None = None, digest: str | None = None, signals: dict | None = None):
        """资源索引、批次头和所有原始成员同成同败。历史筛选不影响归档。"""
        with self.resources(samples, blobs, files):
            if capture is None:
                return
            # 只标记本次归档前已经落盘的独立历史，重启、时钟调整或补传不改变这个上界。
            cursor = self.db.execute("SELECT coalesce(max(seq),0) FROM samples").fetchone()[0]
            capture = dict(capture, sample_cursor=cursor)
            self.db.execute("""
                INSERT INTO captures(capture_id,session_id,source_id,kind,started_at,ended_at,
                                     recorded_at,body,digest) VALUES(?,?,?,?,?,?,?,?,?)
            """, (capture["capture_id"], capture["session_id"], capture["source_id"],
                  capture["kind"], capture["started_at"], capture["ended_at"], self.next_recorded_at(),
                  json.dumps(capture, ensure_ascii=False, allow_nan=False), digest))
            # 每条正常观测仅能归属一个原始批次。跨批次复用由计算输入引用原记录。
            saved = self.db.executemany("INSERT INTO capture_samples VALUES(?,?,?,?) ON CONFLICT DO NOTHING", (
                (capture["capture_id"], key, sample.model_dump_json(),
                 json.dumps(signals[key], ensure_ascii=False, allow_nan=False))
                for key, sample in samples.items()
            ))
            if saved.rowcount != len(samples):
                raise Conflict("正常观测已归属其他采集批次，请核对测点及观测标识")
