"""SQLite 单连接仓库。所有访问由 TwinService 的同一把锁串行化。

节点只保存结构，最新值取自已提交的采样。删除结构保留历史并封存 ID，
防止同名新节点继承旧数据。只在最外层方法开启事务，内部助手不提交。
"""

from contextlib import contextmanager
from datetime import datetime
import json
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

from ..domain.alerts import AlarmRule, Condition
from ..domain.changes import ChangeSet
from ..events.contracts import AlarmChanged
from ..domain.core import Conflict, Group, Relation, TwinCore, TwinNode
from ..domain.signals import LatestValue, SignalConfig
from ..domain.state import ConnectionState, State
from ..domain.ontology import TwinSchema
from .archive import ArchiveStore


class TwinStore:
    def __init__(self, path: str):
        """打开 SQLite 连接并初始化缺少的表和索引。"""
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.path = path
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS model(
                id INTEGER PRIMARY KEY CHECK(id=1), uid TEXT NOT NULL, structure_revision INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS template(id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS instances(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS property_values(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS model_groups(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS relations(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS signal_configs(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS connection_states(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS alarm_rules(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS incident_rules(id INTEGER PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS incident_samples(id INTEGER PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS retired(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS samples(
                seq INTEGER PRIMARY KEY, node TEXT, body TEXT, late INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS by_node ON samples(node,seq DESC);
            CREATE TABLE IF NOT EXISTS incidents(
              id INTEGER PRIMARY KEY, topic TEXT, message TEXT, created REAL,
              active INTEGER DEFAULT 1, acknowledged INTEGER DEFAULT 0
            );
            CREATE UNIQUE INDEX IF NOT EXISTS active_topic ON incidents(topic) WHERE active=1;
            CREATE INDEX IF NOT EXISTS by_alarm_time ON incidents(created);
        """
        )

        # 区分不同测试库，防止脚本对另一个工作台误用同一份映射。
        with self.db:
            # 原库只有状态位，旧记录的确认和恢复时间不可从发生时间推算。
            columns = {row["name"] for row in self.db.execute("PRAGMA table_info(incidents)")}
            for name, kind in (("acknowledged_at", "REAL"), ("recovered_at", "REAL"), ("close_reason", "TEXT")):
                if name not in columns:
                    self.db.execute(f"ALTER TABLE incidents ADD COLUMN {name} {kind}")
            if not any(r["name"] == "structure_revision" for r in self.db.execute("PRAGMA table_info(model)")):
                # 旧进程计数无法还原。迁移时跨过旧预览的版本范围，仍保持浏览器整数精度。
                self.db.execute(f"ALTER TABLE model ADD COLUMN structure_revision INTEGER NOT NULL DEFAULT {1 << 48}")
            self.db.execute("INSERT OR IGNORE INTO model(id,uid,structure_revision) VALUES(1,?,0)", (uuid4().hex,))
            self._prepare_timeline()
        self.model_id = self.db.execute("SELECT uid FROM model").fetchone()[0]
        self.archive = ArchiveStore(self.db, self.path)

    @property
    def structure_revision(self) -> int:
        return self.db.execute("SELECT structure_revision FROM model WHERE id=1").fetchone()[0]

    def _prepare_timeline(self):
        """一次性规范化旧库时间。样本与告警证据使用相同的派生时间，迁移与建索引同事务。"""
        # 旧样本缺少本机写入时刻，不能用源测量时间冒充当时已可获得。
        if not any(row["name"] == "recorded_at" for row in self.db.execute("PRAGMA table_info(samples)")):
            self.db.execute("ALTER TABLE samples ADD COLUMN recorded_at REAL")
        for table in ("samples", "incident_samples"):
            if any(row["name"] == "timeline_at" for row in self.db.execute(f"PRAGMA table_xinfo({table})")):
                continue
            rows = self.db.execute(f"""SELECT rowid, body FROM {table}
                                    WHERE json_type(body,'$.source_at')='text'""")
            for uid, body in rows:
                item = json.loads(body)
                raw = item["source_at"]
                # 旧库曾支持带时区的 ISO、十位秒或十三位毫秒。
                try:
                    if raw.isdigit() and len(raw) in (10, 13):
                        stamp = int(raw) / (1000 if len(raw) == 13 else 1)
                    else:
                        parsed = datetime.fromisoformat(raw)
                        stamp = parsed.timestamp() if parsed.tzinfo else None
                except (ValueError, OverflowError, OSError):
                    stamp = None
                item["source_at"] = stamp
                self.db.execute(f"UPDATE {table} SET body=? WHERE rowid=?", (json.dumps(item), uid))
            self.db.execute(f"""ALTER TABLE {table} ADD COLUMN timeline_at REAL GENERATED ALWAYS AS (
                CASE WHEN json_extract(body,'$.quality')='good'
                     THEN coalesce(json_extract(body,'$.source_at'),json_extract(body,'$.collected_at'))
                     ELSE json_extract(body,'$.collected_at') END) VIRTUAL""")
        self.db.execute("DROP INDEX IF EXISTS by_capture")
        self.db.execute("CREATE INDEX IF NOT EXISTS by_observation ON samples(node,timeline_at,seq)")
        # 回放需要同时尊重采集和入库时刻。按实际可用时间建索引，避免每页重排整段历史。
        self.db.execute("""CREATE INDEX IF NOT EXISTS by_replay
                           ON samples(node,max(timeline_at,recorded_at),seq) WHERE late=0""")
        self.db.execute("""CREATE INDEX IF NOT EXISTS by_identity ON samples(
            node,json_extract(body,'$.source_id'),json_extract(body,'$.observation_id'))
            WHERE json_extract(body,'$.observation_id') IS NOT NULL AND json_extract(body,'$.quality')='good'""")

    @contextmanager
    def sample_snapshot(self):
        """把同批索引查询放在短读事务内，避免文件库为每个测点反复取锁。"""
        if self.db.in_transaction:
            yield
            return
        with self.db:
            self.db.execute("BEGIN")
            yield

    def has_observation(self, key, source, identity):
        """只检查已提交的正常观测，允许失败重试及跨重启去重。"""
        return self.db.execute("""SELECT 1 FROM samples WHERE node=? AND json_extract(body,'$.source_id')=?
            AND json_extract(body,'$.observation_id')=? AND json_extract(body,'$.quality')='good' LIMIT 1""",
            (key, source, identity)).fetchone() is not None

    def identified_samples(self, key: str, source: str, identity: str):
        """复用两份存量索引。完整批次独立于历史策略，不能只查其中一张表。"""
        where = """node=? AND json_extract(body,'$.source_id')=? AND json_extract(body,'$.observation_id')=?
                   AND json_extract(body,'$.quality')='good'"""
        rows = self.db.execute(f"""SELECT body,NULL FROM samples WHERE {where}
                                   UNION ALL SELECT body,first_collected_at FROM capture_observations WHERE {where}""",
                               (key, source, identity) * 2)
        for raw, first in rows:
            sample = LatestValue.model_validate_json(raw)
            yield sample if first is None else sample.model_copy(update={"collected_at": first})

    def latest(self, key: str):
        return self.latest_with_order(key)[0]

    def latest_with_order(self, key: str):
        """重启时跳过仅供追溯的迟到样本。"""
        row = self.db.execute(
            "SELECT body FROM samples WHERE node=? AND late=0 ORDER BY seq DESC LIMIT 1",
            (key,),
        ).fetchone()
        if not row:
            return None, None
        sample = LatestValue.model_validate_json(row[0])
        if sample.quality == "good" and sample.observation_id and (not sample.capture_id or sample.source_at is None):
            # 先普通上报、后追加入档时，原历史行仍保留第一次到达的内容。
            for previous in self.identified_samples(key, sample.source_id, sample.observation_id):
                if previous.capture_id and sample.same_measurement(previous):
                    display = sample.model_copy(update={"capture_id": previous.capture_id})
                    return display, min(display, previous, key=lambda item: item.timeline_at)
        return sample, sample

    def has_signal_evidence(self, key: str) -> bool:
        """关闭历史的测点重启后没有实时值，未恢复的质量告警仍须保留恢复入口。"""
        return (self.db.execute("SELECT 1 FROM samples WHERE node=? LIMIT 1", (key,)).fetchone() is not None
                or self.archive.has_samples(key)
                or self.db.execute("SELECT 1 FROM incidents WHERE topic=? AND active=1",
                                   ("value/" + key,)).fetchone() is not None)

    def close(self):
        """释放数据库连接，调用前应先停止后台采集。"""
        self.db.close()

    def _load(self, table, model):
        """从指定的内部表读取记录，按标识构建经过模型校验的索引。"""
        return {key: model.model_validate_json(body)
                for key, body in self.db.execute(f"SELECT id,body FROM {table}")}

    def restore(self, default: TwinSchema) -> State:
        """新库写入默认模板，已有库按当前契约恢复并校验所有索引。"""
        row = self.db.execute("SELECT body FROM template").fetchone()
        schema = TwinSchema.model_validate_json(row[0]) if row else default
        nodes = self._load("instances", TwinNode)
        if any(key != node.node_id for key, node in nodes.items()):
            raise ValueError("节点索引与标识不一致")
        state = State(
            core=TwinCore(schema, nodes, self._load("relations", Relation), self._load("model_groups", Group)),
            property_values={k: json.loads(body) for k, body in
                             self.db.execute("SELECT id,body FROM property_values")},
            signals=self._load("signal_configs", SignalConfig),
            connections=self._load("connection_states", ConnectionState),
        )
        state.validate()
        for key, rule in self._load("alarm_rules", AlarmRule).items():
            if key != rule.rule_id:
                raise ValueError("规则索引与标识不一致")
            state.put_rule(rule)
        if not row:
            self.commit(ChangeSet(schema=schema))
        return state

    def _condition(self, topic: str, message: str | None, changes: list[AlarmChanged], reason="recovered"):
        """仅在状态转换时追加事件，交给调用方在事务提交成功后发布。"""
        if not message:
            row = self.db.execute(
                "UPDATE incidents SET active=0,recovered_at=?,close_reason=? "
                "WHERE topic=? AND active=1 RETURNING id,message",
                (time.time(), reason, topic),
            ).fetchone()
            if row:
                changes.append(AlarmChanged("alarm_recovered", row["id"], topic, row["message"]))
            return
        old = self.db.execute(
            "SELECT id,message FROM incidents WHERE topic=? AND active=1", (topic,)
        ).fetchone()
        if old:
            if old["message"] != message:
                self.db.execute("UPDATE incidents SET message=? WHERE id=?", (message, old["id"]))
                changes.append(AlarmChanged("alarm_updated", old["id"], topic, message))
            return
        cursor = self.db.execute(
            "INSERT INTO incidents(topic,message,created) VALUES(?,?,?)", (topic, message, time.time())
        )
        changes.append(AlarmChanged("alarm_raised", cursor.lastrowid, topic, message))
        return cursor.lastrowid

    def retired(self, key: str) -> bool:
        """检查标识是否已封存，避免新节点继承已删除节点的历史。"""
        return (
            self.db.execute("SELECT 1 FROM retired WHERE id=?", (key,)).fetchone()
            is not None
        )

    def _put(self, table, key, record):
        """在调用方事务内保存一条记录，传入 None 时删除对应行。"""
        if record is None:
            self.db.execute(f"DELETE FROM {table} WHERE id=?", (key,))
        else:
            self.db.execute(f"INSERT OR REPLACE INTO {table} VALUES(?,?)",
                            (key, record.model_dump_json()))

    def commit(self, plan: ChangeSet) -> list[AlarmChanged]:
        """按计划顺序写入。结构、封存和关联告警共用事务，成功后才返回事件。"""
        changes = []
        with self.db:
            if plan.structure_revision is not None:
                updated = self.db.execute("UPDATE model SET structure_revision=? WHERE id=1 AND structure_revision=?",
                                          (plan.structure_revision, plan.structure_revision - 1))
                if updated.rowcount != 1:
                    raise Conflict("模型结构已变化，请重新加载")
            if plan.schema is not None:
                self.db.execute("INSERT OR REPLACE INTO template VALUES(1,?)",
                                (plan.schema.model_dump_json(),))
            for gid, group in plan.groups:
                self._put("model_groups", gid, group)
            for node in plan.moves:
                self._put("instances", node.node_id, node)
            for rid, relation in plan.relations:
                self._put("relations", rid, relation)
            for item in plan.nodes:
                key = item.key
                if item.properties:
                    body = json.dumps(dict(item.properties), ensure_ascii=False, allow_nan=False)
                    self.db.execute("INSERT OR REPLACE INTO property_values VALUES(?,?)", (key, body))
                elif item.properties is not None:
                    self.db.execute("DELETE FROM property_values WHERE id=?", (key,))
                self._put("instances", key, item.node)
                self._put("signal_configs", key, item.signal)
                self._put("connection_states", key, item.connection)
                if item.retire:
                    self.db.execute("INSERT INTO retired VALUES(?)", (key,))
                for update in item.incidents:
                    self._condition(update.topic, update.message, changes, update.close_reason)
            for change in plan.rules:
                self._put("alarm_rules", change.key, change.rule)
                update = change.incident
                self._condition(update.topic, update.message, changes, update.close_reason)
        return changes

    def save_samples(self, samples: dict[str, LatestValue], late: frozenset[str]):
        """将已筛选的历史批次写入同一事务，保留迟到标记。"""
        recorded_at = self.archive.next_recorded_at()
        with self.db:
            self.db.executemany(
                "INSERT INTO samples(node,body,late,recorded_at) VALUES(?,?,?,?)",
                ((key, sample.model_dump_json(), key in late, recorded_at)
                 for key, sample in samples.items()),
            )

    def save_conditions(self, conditions: list[Condition]):
        """告警订阅者的独立事务，事件、规则和触发观测同成同败。"""
        changes = []
        with self.db:
            for condition in conditions:
                incident_id = self._condition(condition.topic, condition.message, changes)
                # 只有首次触发返回 ID，持续命中、确认和恢复都不覆盖当时的证据。
                if incident_id is not None:
                    if condition.rule is not None:
                        self._put("incident_rules", incident_id, condition.rule)
                    if condition.sample is not None:
                        self._put("incident_samples", incident_id, condition.sample)
        return changes

    def history(self, key: str, limit: int, *, include_late=False):
        """取最近若干条已落盘的观测记录，再按写入顺序排列。"""
        rows = self.db.execute(
            "SELECT body,late FROM samples WHERE node=? ORDER BY seq DESC LIMIT ?",
            (key, limit),
        )
        history = []
        for row in reversed(rows.fetchall()):
            sample = LatestValue.model_validate_json(row["body"])
            history.append(dict(**sample.model_dump(), timeline_at=sample.timeline_at, late=bool(row["late"])) if include_late else sample)
        return history

    def incidents(self):
        """按事件编号倒序读取最近 100 条记录，并附上触发时的规则和观测。"""
        rows = self.db.execute(
            """SELECT i.*, r.body AS rule, s.body AS sample FROM incidents i
               LEFT JOIN incident_rules r ON r.id=i.id
               LEFT JOIN incident_samples s ON s.id=i.id ORDER BY i.id DESC LIMIT 100"""
        )
        return [
            dict(row, rule=json.loads(row["rule"]) if row["rule"] else None,
                 sample=json.loads(row["sample"]) if row["sample"] else None)
            for row in rows
        ]

    def ack(self, alert_id: int):
        """首次确认返回告警事件，重复确认返回空列表，找不到事件返回 None。"""
        with self.db:
            row = self.db.execute(
                "UPDATE incidents SET acknowledged=1,acknowledged_at=? WHERE id=? AND acknowledged=0 RETURNING *",
                (time.time(), alert_id),
            ).fetchone()
            if row:
                return [AlarmChanged("alarm_acknowledged", alert_id, row["topic"], row["message"])]
            if self.db.execute("SELECT 1 FROM incidents WHERE id=?", (alert_id,)).fetchone():
                return []
            return None
