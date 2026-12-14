"""SQLite 单连接仓库。所有访问由 TwinService 的同一把锁串行化。

节点只保存结构，最新值取自已提交的采样。删除结构保留历史并封存 ID，
防止同名新节点继承旧数据。只在最外层方法开启事务，内部助手不提交。
"""

import sqlite3
import time
from pathlib import Path

from . import alerts
from .core import LatestValue, TwinCore, TwinNode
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

    def restore(self, default: TwinSchema) -> TwinCore:
        """启动时校验整个快照。损坏时拒绝启动，禁止静默跳过节点。"""
        row = self.db.execute("SELECT body FROM template").fetchone()
        schema = TwinSchema.model_validate_json(row[0]) if row else default
        nodes = [
            TwinNode.model_validate_json(r[0])
            for r in self.db.execute("SELECT body FROM instances")
        ]
        core = TwinCore(schema).changed(nodes)
        if not row:
            self.save_schema(schema)
        return core

    def save_schema(self, schema: TwinSchema):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO template VALUES(1,?)",
                (schema.model_dump_json(),),
            )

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

    def save_nodes(self, nodes: list[TwinNode]):
        with self.db:
            for node in nodes:
                self.db.execute(
                    "INSERT OR REPLACE INTO instances VALUES(?,?)",
                    (node.node_id, node.model_dump_json()),
                )
                self._condition("connection/" + node.node_id, alerts.connection(node))

    def remove(self, ids: list[str]):
        with self.db:
            for key in ids:
                self.db.execute("DELETE FROM instances WHERE id=?", (key,))
                self.db.execute("INSERT INTO retired VALUES(?)", (key,))
                self._condition("connection/" + key, None)
                self._condition("value/" + key, None)

    def save_samples(self, core: TwinCore, batch: dict[str, LatestValue]):
        with self.db:
            for key, sample in batch.items():
                self.db.execute(
                    "INSERT INTO samples(node,body) VALUES(?,?)",
                    (key, sample.model_dump_json()),
                )
                self._condition(
                    "value/" + key, alerts.observation(core.get(key), sample)
                )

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
        return [
            dict(r)
            for r in self.db.execute(
                "SELECT * FROM incidents ORDER BY id DESC LIMIT 100"
            )
        ]

    def ack(self, alert_id: int) -> bool:
        with self.db:
            return bool(
                self.db.execute(
                    "UPDATE incidents SET acknowledged=1 WHERE id=?", (alert_id,)
                ).rowcount
            )
