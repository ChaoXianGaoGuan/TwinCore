"""SQLite 单连接仓库。所有访问由 TwinService 的同一把锁串行化。

节点只保存结构，最新值取自已提交的采样。删除结构保留历史并封存 ID，
防止同名新节点继承旧数据。只在最外层方法开启事务，内部助手不提交。
"""

import json
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

from .alerts import AlarmRule, Condition, connection_issue
from .events import AlarmChanged, SamplesUpdated
from .core import Relation, TwinCore, TwinNode
from .signals import LatestValue, SignalConfig
from .state import ConnectionState, ExternalBinding, State
from .ontology import TwinSchema


class TwinStore:
    def __init__(self, path: str):
        """打开 SQLite 连接并初始化缺少的表和索引。"""
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS template(id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS instances(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS property_values(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS relations(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS signal_configs(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS connection_states(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS external_bindings(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS missing_nodes(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS alarm_rules(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS incident_rules(id INTEGER PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS retired(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS samples(seq INTEGER PRIMARY KEY, node TEXT, body TEXT);
            CREATE INDEX IF NOT EXISTS by_node ON samples(node,seq DESC);
            CREATE TABLE IF NOT EXISTS incidents(
              id INTEGER PRIMARY KEY, topic TEXT, message TEXT, created REAL,
              active INTEGER DEFAULT 1, acknowledged INTEGER DEFAULT 0
            );
            CREATE UNIQUE INDEX IF NOT EXISTS active_topic ON incidents(topic) WHERE active=1;
        """
        )

        # 旧记录均按当时的实时读数恢复，新到的迟到数据只进历史。
        if "late" not in {r["name"] for r in self.db.execute("PRAGMA table_info(samples)")}:
            self.db.execute("ALTER TABLE samples ADD COLUMN late INTEGER NOT NULL DEFAULT 0")

    def latest(self, key: str):
        """重启时跳过仅供追溯的迟到样本。"""
        row = self.db.execute(
            "SELECT body FROM samples WHERE node=? AND late=0 ORDER BY seq DESC LIMIT 1",
            (key,),
        ).fetchone()
        return LatestValue.model_validate_json(row[0]) if row else None

    def close(self):
        """释放数据库连接，调用前应先停止后台采集。"""
        self.db.close()

    def _load(self, table, model):
        """从指定的内部表读取记录，按标识构建经过模型校验的索引。"""
        return {key: model.model_validate_json(body)
                for key, body in self.db.execute(f"SELECT id,body FROM {table}")}

    def restore(self, default: TwinSchema) -> State:
        """从数据库恢复并校验状态，遇到上一版实例时在事务内拆分能力与来源字段。"""
        row = self.db.execute("SELECT body FROM template").fetchone()
        schema = TwinSchema.model_validate_json(row[0]) if row else default
        raw = {k: json.loads(body) for k, body in self.db.execute("SELECT id,body FROM instances")}
        legacy = any("source" in item for item in raw.values())
        if legacy:
            previous = set(TwinNode.model_fields) | {
                "source", "unit", "value_type", "online", "missing",
                "external_id", "alarm_when_false",
            }
            if any(set(item) != previous for item in raw.values()):
                raise ValueError("无法识别旧版节点格式，已停止迁移")
            for table in ("signal_configs", "connection_states", "external_bindings",
                          "missing_nodes", "alarm_rules"):
                if self.db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                    raise ValueError("新旧结构混用，已停止迁移")
        nodes = []
        for key, item in raw.items():
            if legacy:
                item = {k: item[k] for k in TwinNode.model_fields}
            node = TwinNode.model_validate(item)
            if key != node.node_id:
                raise ValueError("节点索引与标识不一致")
            nodes.append(node)
        state = State(TwinCore(schema, {n.node_id: n for n in nodes}, self._load("relations", Relation)))
        state.property_values = {k: json.loads(body) for k, body in
                                 self.db.execute("SELECT id,body FROM property_values")}
        if legacy:
            for key, item in raw.items():
                state.provision(key)
                if key in state.signals:
                    state.signals[key] = SignalConfig(unit=item["unit"], value_type=item["value_type"])
                if key in state.connections:
                    state.connections[key] = ConnectionState(online=item["online"])
                if item["source"] != "manual":
                    state.bindings[key] = ExternalBinding(
                        source=item["source"], external_id=item["external_id"] or key)
                if item["missing"]:
                    state.missing.add(key)
                if item["alarm_when_false"]:
                    state.put_rule(AlarmRule(
                        rule_id="r" + uuid4().hex, node_id=key, name="失锁",
                        operator="eq", threshold=False,
                    ))
            state.validate()
            self.commit(State(TwinCore(schema)), state, raw, schema=True, migrate=True)
        else:
            state.signals = self._load("signal_configs", SignalConfig)
            state.connections = self._load("connection_states", ConnectionState)
            state.bindings = self._load("external_bindings", ExternalBinding)
            state.missing = {r[0] for r in self.db.execute("SELECT id FROM missing_nodes")}
            state.validate()
            for key, rule in self._load("alarm_rules", AlarmRule).items():
                if key != rule.rule_id:
                    raise ValueError("规则索引与标识不一致")
                state.put_rule(rule)
            if not row:
                self.commit(state, state, (), schema=True)
        return state

    def _condition(self, topic: str, message: str | None, changes: list[AlarmChanged]):
        """仅在状态转换时追加事件，交给调用方在事务提交成功后发布。"""
        if not message:
            row = self.db.execute(
                "UPDATE incidents SET active=0 WHERE topic=? AND active=1 RETURNING id,message",
                (topic,),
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

    def _snapshot_rule(self, rule):
        """为活动事件保留首次触发时的规则，后续命中不覆盖原快照。"""
        self.db.execute(
            """INSERT OR IGNORE INTO incident_rules
               SELECT id,? FROM incidents WHERE topic=? AND active=1""",
            (rule.model_dump_json(), "rule/" + rule.rule_id),
        )

    def commit(self, old: State, new: State, keys, *, schema=False, migrate=False):
        """结构、能力、规则与故障状态共用一个事务。"""
        changes = []
        with self.db:
            if schema:
                self.db.execute("INSERT OR REPLACE INTO template VALUES(1,?)",
                                (new.core.schema.model_dump_json(),))
            if new.core.relations is not old.core.relations:
                for rid in old.core.relations.keys() | new.core.relations.keys():
                    relation = new.core.relations.get(rid)
                    if old.core.relations.get(rid) != relation:
                        self._put("relations", rid, relation)
            for key in keys:
                values = new.property_values.get(key)
                if values:
                    self.db.execute("INSERT OR REPLACE INTO property_values VALUES(?,?)",
                                    (key, json.dumps(values, ensure_ascii=False, allow_nan=False)))
                elif key in old.property_values:
                    self.db.execute("DELETE FROM property_values WHERE id=?", (key,))
                node = new.core.nodes.get(key)
                self._put("instances", key, node)
                self._put("signal_configs", key, new.signals.get(key))
                self._put("connection_states", key, new.connections.get(key))
                self._put("external_bindings", key, new.bindings.get(key))
                if key in new.missing:
                    self.db.execute("INSERT OR IGNORE INTO missing_nodes VALUES(?)", (key,))
                else:
                    self.db.execute("DELETE FROM missing_nodes WHERE id=?", (key,))
                if not node:
                    self.db.execute("INSERT INTO retired VALUES(?)", (key,))
                    self._condition("value/" + key, None, changes)
                self._condition("connection/" + key, connection_issue(new, key), changes)

            for rid in old.rules.keys() | new.rules.keys():
                rule = new.rules.get(rid)
                if old.rules.get(rid) == rule:
                    continue
                self._put("alarm_rules", rid, rule)
                self._condition("rule/" + rid, None, changes)
                if migrate:
                    # 旧版失锁和质量故障共用主题，只迁移仍活动的失锁事件。
                    self.db.execute(
                        """UPDATE incidents SET topic=? WHERE topic=? AND active=1
                           AND message LIKE '% 失锁'""",
                        ("rule/" + rid, "value/" + rule.node_id),
                    )
                    self._snapshot_rule(rule)

        return changes

    def save_samples(self, event: SamplesUpdated):
        """历史订阅者只负责本批历史，不接触规则与告警。"""
        with self.db:
            self.db.executemany(
                "INSERT INTO samples(node,body,late) VALUES(?,?,?)",
                ((key, sample.model_dump_json(), key in event.late)
                 for key, sample in event.samples.items()),
            )

    def save_conditions(self, conditions: list[Condition]):
        """告警订阅者的独立事务，事件及其规则快照同成同败。"""
        changes = []
        with self.db:
            for condition in conditions:
                self._condition(condition.topic, condition.message, changes)
                if condition.rule is not None:
                    self._snapshot_rule(condition.rule)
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
            history.append(dict(**sample.model_dump(), late=bool(row["late"])) if include_late else sample)
        return history

    def incidents(self):
        """按事件编号倒序读取最近 100 条记录，并附上当时的规则快照。"""
        rows = self.db.execute(
            """SELECT i.*, r.body AS rule FROM incidents i
               LEFT JOIN incident_rules r ON r.id=i.id ORDER BY i.id DESC LIMIT 100"""
        )
        return [
            dict(row, rule=json.loads(row["rule"]) if row["rule"] else None)
            for row in rows
        ]

    def ack(self, alert_id: int):
        """首次确认返回告警事件，重复确认返回空列表，找不到事件返回 None。"""
        with self.db:
            row = self.db.execute(
                "UPDATE incidents SET acknowledged=1 WHERE id=? AND acknowledged=0 RETURNING *",
                (alert_id,),
            ).fetchone()
            if row:
                return [AlarmChanged("alarm_acknowledged", alert_id, row["topic"], row["message"])]
            if self.db.execute("SELECT 1 FROM incidents WHERE id=?", (alert_id,)).fetchone():
                return []
            return None
