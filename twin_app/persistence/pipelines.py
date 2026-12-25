"""流程版本、运行和操作意图日志。由 TwinService 持锁调用，操作回调始终在事务外。"""

import json
import time

from ..domain.core import Conflict, Missing
from ..domain.pipeline import Algorithm, Pipeline


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class PipelineStore:
    def __init__(self, db):
        self.db = db
        db.executescript("""
            CREATE TABLE IF NOT EXISTS flow_heads(
                id TEXT PRIMARY KEY, version INTEGER NOT NULL, published INTEGER,
                enabled INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
                modified REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS flow_versions(
                id TEXT NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL, bindings TEXT,
                modified REAL NOT NULL, PRIMARY KEY(id, version)
            );
            CREATE TABLE IF NOT EXISTS flow_algorithms(
                id TEXT NOT NULL, version TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(id, version)
            );
            CREATE TABLE IF NOT EXISTS flow_runs(
                id TEXT PRIMARY KEY, flow TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL,
                summary TEXT NOT NULL, detail TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS by_flow_runs ON flow_runs(flow,created DESC);
            CREATE TABLE IF NOT EXISTS flow_datasets(
                id TEXT PRIMARY KEY, summary TEXT NOT NULL, detail TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS flow_actions(
                id TEXT PRIMARY KEY, run_id TEXT NOT NULL, status TEXT NOT NULL, body TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS by_flow_action_run ON flow_actions(run_id);
        """)

    def recover(self):
        """单进程启动不重放旧指令。即使崩溃前已发出，回执未知也不再下发。"""
        now = time.time()
        with self.db:
            self.db.execute("UPDATE flow_heads SET enabled=0 WHERE enabled=1")
            for row in self.db.execute("SELECT summary FROM flow_runs WHERE status IN ('queued','running')").fetchall():
                summary = json.loads(row[0])
                summary.update(status="interrupted", error="上次运行中断，请核对输出记录", finished_at=now)
                self.db.execute("UPDATE flow_runs SET status=?,summary=? WHERE id=?",
                                ("interrupted", encode(summary), summary["id"]))
            for row in self.db.execute(
                    "SELECT body FROM flow_actions WHERE status IN ('pending','executing')").fetchall():
                action = json.loads(row[0])
                action.update(status="unknown" if action["status"] == "executing" else "rejected",
                              error="服务重启，禁止重发")
                self._update_action(action)

    def algorithms(self):
        return [Algorithm.model_validate_json(r[0]) for r in self.db.execute(
            "SELECT body FROM flow_algorithms ORDER BY rowid DESC")]

    def add_algorithm(self, algorithm):
        with self.db:
            changed = self.db.execute("INSERT OR IGNORE INTO flow_algorithms VALUES(?,?,?)",
                                      (algorithm.id, algorithm.version, algorithm.model_dump_json()))
            if not changed.rowcount:
                raise Conflict("算法版本已注册，请使用新的版本号")

    def head(self, key):
        row = self.db.execute("SELECT * FROM flow_heads WHERE id=? AND archived=0", (key,)).fetchone()
        if not row:
            raise Missing("流程不存在或已归档")
        return row

    def version(self, key, number):
        row = self.db.execute("SELECT * FROM flow_versions WHERE id=? AND version=?", (key, number)).fetchone()
        if not row:
            raise Missing("找不到流程版本")
        return Pipeline.model_validate_json(row["body"]), json.loads(row["bindings"]) if row["bindings"] else None

    def published(self, *, enabled_only=False):
        sql = """SELECT v.body FROM flow_heads h JOIN flow_versions v
                 ON v.id=h.id AND v.version=h.published WHERE h.archived=0"""
        if enabled_only:
            sql += " AND h.enabled=1"
        return [Pipeline.model_validate_json(r[0]) for r in self.db.execute(sql)]

    def definitions(self, key=None, *, history=False):
        sql = """SELECT h.enabled,h.published,v.body,v.modified
                 FROM flow_heads h JOIN flow_versions v ON v.id=h.id WHERE h.archived=0"""
        if not history:
            sql += " AND v.version=h.version"
        args = ()
        if key:
            sql += " AND h.id=?"
            args = (key,)
        rows = self.db.execute(sql + " ORDER BY v.modified DESC,v.version DESC", args)
        return [dict(json.loads(r["body"]), enabled=bool(r["enabled"]), published_version=r["published"],
                     updated_at=r["modified"]) for r in rows]

    def save(self, draft):
        now = time.time()
        new = draft.model_copy(update={"version": draft.version + 1})
        with self.db:
            if not draft.version:
                cursor = self.db.execute("INSERT OR IGNORE INTO flow_heads(id,version,modified) VALUES(?,1,?)",
                                         (draft.id, now))
            else:
                cursor = self.db.execute(
                    "UPDATE flow_heads SET version=?,modified=? WHERE id=? AND version=? AND archived=0",
                    (new.version, now, new.id, draft.version))
            if not cursor.rowcount:
                raise Conflict("流程标识已存在或版本过期，请刷新后重试")
            self.db.execute("INSERT INTO flow_versions(id,version,body,modified) VALUES(?,?,?,?)",
                            (new.id, new.version, new.model_dump_json(), now))

    def publish(self, flow, bindings):
        with self.db:
            self.db.execute("UPDATE flow_heads SET published=?,enabled=0 WHERE id=?", (flow.version, flow.id))
            self.db.execute("UPDATE flow_versions SET bindings=? WHERE id=? AND version=?",
                            (encode(bindings), flow.id, flow.version))

    def enable(self, key, enabled):
        with self.db:
            self.db.execute("UPDATE flow_heads SET enabled=? WHERE id=?", (int(enabled), key))

    def archive(self, key):
        with self.db:
            self.db.execute("UPDATE flow_heads SET archived=1 WHERE id=?", (key,))

    def runs(self, key=None, limit=50):
        sql = "SELECT summary FROM flow_runs"
        if key:
            sql += " WHERE flow=?"
        sql += " ORDER BY created DESC LIMIT ?"
        return [json.loads(r[0]) for r in self.db.execute(sql, (key, limit) if key else (limit,))]

    def run(self, run_id):
        row = self.db.execute("SELECT summary,detail FROM flow_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise Missing("运行记录不存在")
        actions = [json.loads(a[0]) for a in self.db.execute(
            "SELECT body FROM flow_actions WHERE run_id=?", (run_id,))]
        return dict(json.loads(row[0]), **json.loads(row[1]), actions=actions)

    def create_run(self, summary, detail):
        with self.db:
            self.db.execute("INSERT INTO flow_runs VALUES(?,?,?,?,?,?)", (
                summary["id"], summary["pipeline_id"], summary["status"], summary["created_at"],
                encode(summary), encode(detail)))

    def store_result(self, summary, detail, *, dataset=None, action=None):
        # 文件已经完整发布后才在同一事务内暴露可下载索引与成功记录。
        with self.db:
            self.db.execute("UPDATE flow_runs SET status=?,summary=?,detail=? WHERE id=?",
                            (summary["status"], encode(summary), encode(detail), summary["id"]))
            if dataset:
                meta, manifest = dataset
                self.db.execute("INSERT INTO flow_datasets VALUES(?,?,?)", (meta["id"], encode(meta), encode(manifest)))
            if action:
                self.db.execute("INSERT INTO flow_actions VALUES(?,?,?,?)",
                                (action["id"], action["run_id"], action["status"], encode(action)))

    def datasets(self, limit):
        return [json.loads(r[0]) for r in self.db.execute(
            "SELECT summary FROM flow_datasets ORDER BY rowid DESC LIMIT ?", (limit,))]

    def dataset(self, key):
        row = self.db.execute("SELECT summary,detail FROM flow_datasets WHERE id=?", (key,)).fetchone()
        if not row:
            raise Missing("找不到数据集")
        return dict(json.loads(row[0]), **json.loads(row[1]))

    def action(self, key):
        row = self.db.execute("SELECT body FROM flow_actions WHERE id=?", (key,)).fetchone()
        if not row:
            raise Missing("找不到操作请求")
        return json.loads(row[0])

    def current_capture(self, key):
        row = self.db.execute("""
            SELECT 1 FROM captures c WHERE c.capture_id=? AND NOT EXISTS (
                SELECT 1 FROM captures newer WHERE newer.session_id=c.session_id
                AND newer.source_id=c.source_id AND newer.kind=c.kind
                AND (newer.seq>c.seq OR newer.ended_at>c.ended_at)
            )""", (key,)).fetchone()
        return row is not None

    def action_taken(self, item):
        # 同批次重复运行会产生不同 run_id/操作 ID。它们共享同一份操作依据。
        row = self.db.execute("""
            SELECT 1 FROM flow_actions WHERE status IN ('executing','applied','failed','unknown')
            AND json_extract(body,'$.context.capture_id')=? AND json_extract(body,'$.operation')=? LIMIT 1
        """, (item["context"]["capture_id"], item["operation"])).fetchone()
        return row is not None

    def _update_action(self, action):
        self.db.execute("UPDATE flow_actions SET status=?,body=? WHERE id=?",
                        (action["status"], encode(action), action["id"]))

    def update_action(self, action):
        with self.db:
            self._update_action(action)
