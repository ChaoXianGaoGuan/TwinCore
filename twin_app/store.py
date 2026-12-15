"""SQLite 单连接仓库。所有访问由 TwinService 的同一把锁串行化。

节点只保存结构，最新值取自已提交的采样。删除结构保留历史并封存 ID，
防止同名新节点继承旧数据。只在最外层方法开启事务，内部助手不提交。
"""

import json
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

from .alerts import AlarmRule
from .core import TwinCore, TwinNode
from .signals import LatestValue, SignalConfig
from .state import ConnectionState, ExternalBinding, State
from .ontology import TwinSchema


class TwinStore:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS template(id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS instances(id TEXT PRIMARY KEY, body TEXT NOT NULL);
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

    def close(self):
        self.db.close()

    def _load(self, table, model):
        return {key: model.model_validate_json(body)
                for key, body in self.db.execute(f"SELECT id,body FROM {table}")}

    def restore(self, default: TwinSchema) -> State:
        """上一版实例包含来源和能力字段，先完整校验再一次性拆表。"""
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
        state = State(TwinCore(schema).changed(nodes))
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

    def _condition(self, topic: str, message: str | None):
        """未恢复的同一故障只保留一条活动记录，确认和恢复互相独立。"""
        if not message:
            self.db.execute(
                "UPDATE incidents SET active=0 WHERE topic=? AND active=1", (topic,)
            )
            return
        self.db.execute(
            """INSERT INTO incidents(topic,message,created) VALUES(?,?,?)
                           ON CONFLICT(topic) WHERE active=1 DO UPDATE SET message=excluded.message""",
            (topic, message, time.time()),
        )

    def retired(self, key: str) -> bool:
        return (
            self.db.execute("SELECT 1 FROM retired WHERE id=?", (key,)).fetchone()
            is not None
        )

    def _put(self, table, key, record):
        if record is None:
            self.db.execute(f"DELETE FROM {table} WHERE id=?", (key,))
        else:
            self.db.execute(f"INSERT OR REPLACE INTO {table} VALUES(?,?)",
                            (key, record.model_dump_json()))

    def _snapshot_rule(self, rule):
        self.db.execute(
            """INSERT OR IGNORE INTO incident_rules
               SELECT id,? FROM incidents WHERE topic=? AND active=1""",
            (rule.model_dump_json(), "rule/" + rule.rule_id),
        )

    def commit(self, old: State, new: State, keys, *, schema=False, migrate=False):
        """结构、能力、规则与故障状态共用一个事务。"""
        with self.db:
            if schema:
                self.db.execute("INSERT OR REPLACE INTO template VALUES(1,?)",
                                (new.core.schema.model_dump_json(),))
            for key in keys:
                node = new.core.nodes.get(key)
                self._put("instances", key, node)
                self._put("signal_configs", key, new.signals.get(key))
                self._put("connection_states", key, new.connections.get(key))
                self._put("external_bindings", key, new.bindings.get(key))
                if key in new.missing:
                    self.db.execute("INSERT OR IGNORE INTO missing_nodes VALUES(?)", (key,))
                else:
                    self.db.execute("DELETE FROM missing_nodes WHERE id=?", (key,))
                message = None
                if not node:
                    self.db.execute("INSERT INTO retired VALUES(?)", (key,))
                    self._condition("value/" + key, None)
                elif key in new.missing:
                    message = f"{node.name} 已从上游目录消失"
                elif key in new.connections and new.connections[key].online is False:
                    message = f"{node.name} 离线"
                self._condition("connection/" + key, message)

            for rid in old.rules.keys() | new.rules.keys():
                rule = new.rules.get(rid)
                if old.rules.get(rid) == rule:
                    continue
                self._put("alarm_rules", rid, rule)
                self._condition("rule/" + rid, None)
                if migrate:
                    # 旧版失锁和质量故障共用主题，只迁移仍活动的失锁事件。
                    self.db.execute(
                        """UPDATE incidents SET topic=? WHERE topic=? AND active=1
                           AND message LIKE '% 失锁'""",
                        ("rule/" + rid, "value/" + rule.node_id),
                    )
                    self._snapshot_rule(rule)

    def save_samples(self, state: State, batch: dict[str, LatestValue]):
        with self.db:
            for key, sample in batch.items():
                self.db.execute(
                    "INSERT INTO samples(node,body) VALUES(?,?)",
                    (key, sample.model_dump_json()),
                )
                name = state.core.get(key).name
                good = sample.quality == "good"
                self._condition("value/" + key, None if good else f"{name} 数据异常 · {sample.quality}")
                # 无效数据不能证明已有越限故障已经恢复。
                if good:
                    for rid in sorted(state.rules_by_node.get(key, ())):
                        rule = state.rules[rid]
                        hit = rule.matches(sample.value)
                        self._condition("rule/" + rid, f"{name} {rule.name}" if hit else None)
                        if hit:
                            self._snapshot_rule(rule)

    def history(self, key: str, limit: int) -> list[LatestValue]:
        rows = self.db.execute(
            "SELECT body FROM samples WHERE node=? ORDER BY seq DESC LIMIT ?",
            (key, limit),
        )
        return list(reversed([LatestValue.model_validate_json(r[0]) for r in rows]))

    def upstream(self, error: str | None):
        with self.db:
            self._condition("upstream", error)

    def incidents(self):
        rows = self.db.execute(
            """SELECT i.*, r.body AS rule FROM incidents i
               LEFT JOIN incident_rules r ON r.id=i.id ORDER BY i.id DESC LIMIT 100"""
        )
        return [
            dict(row, rule=json.loads(row["rule"]) if row["rule"] else None)
            for row in rows
        ]

    def ack(self, alert_id: int) -> bool:
        with self.db:
            return bool(
                self.db.execute(
                    "UPDATE incidents SET acknowledged=1 WHERE id=?", (alert_id,)
                ).rowcount
            )
