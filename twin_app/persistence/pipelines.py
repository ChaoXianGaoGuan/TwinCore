"""流程版本、运行和操作意图日志。由 TwinService 持锁调用，操作回调始终在事务外。"""

import json
import time

from ..domain.core import Conflict, Missing
from ..domain.pipeline import Algorithm, Pipeline

_UNKNOWN_ACTION = "EXISTS (SELECT 1 FROM flow_actions a WHERE a.run_id=r.id AND a.status='unknown')"


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class PipelineStore:
    def __init__(self, db):
        self.db = db
        # SQLite 内置 lower 只覆盖 ASCII。实验名称常带 Δ、Ω 等字符。
        db.create_function("casefold", 1, lambda value: value.casefold() if value else "", deterministic=True)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS flow_heads(
                id TEXT PRIMARY KEY, version INTEGER NOT NULL, published INTEGER,
                enabled INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
                modified REAL NOT NULL, schedule_epoch INTEGER NOT NULL DEFAULT 0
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
            CREATE INDEX IF NOT EXISTS latest_runs ON flow_runs(created);
            CREATE TABLE IF NOT EXISTS flow_datasets(
                id TEXT PRIMARY KEY, summary TEXT NOT NULL, detail TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS flow_actions(
                id TEXT PRIMARY KEY, run_id TEXT NOT NULL, status TEXT NOT NULL, body TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS by_flow_action_run ON flow_actions(run_id);
            CREATE INDEX IF NOT EXISTS pending_actions ON flow_actions(run_id) WHERE status='pending';
            CREATE INDEX IF NOT EXISTS unknown_actions ON flow_actions(run_id) WHERE status='unknown';
            CREATE INDEX IF NOT EXISTS taken_actions ON flow_actions(
                json_extract(body,'$.context.capture_id'),json_extract(body,'$.operation')
            ) WHERE status IN ('executing','applied','failed','unknown');
        """)
        if "schedule_epoch" not in {row[1] for row in db.execute("PRAGMA table_info(flow_heads)")}:
            db.execute("ALTER TABLE flow_heads ADD COLUMN schedule_epoch INTEGER NOT NULL DEFAULT 0")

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
        sql = """SELECT h.enabled,h.archived,h.published,v.body,v.modified,
                        json_extract(p.body,'$.trigger') AS published_trigger
                 FROM flow_heads h JOIN flow_versions v ON v.id=h.id
                 LEFT JOIN flow_versions p ON p.id=h.id AND p.version=h.published"""
        # 归档版本只供运行和数据集追溯，常规列表、发布和执行仍经活动头校验。
        sql += " WHERE h.id=?" if history else " WHERE h.archived=0 AND v.version=h.version"
        args = (key,) if history else ()
        if key and not history:
            sql += " AND h.id=?"
            args = (key,)
        order = "v.version DESC" if history else "v.modified DESC,v.id"
        rows = self.db.execute(sql + " ORDER BY " + order, args)
        return [dict(Pipeline.model_validate_json(r["body"]).model_dump(mode="json"),
                     enabled=bool(r["enabled"]), archived=bool(r["archived"]),
                     published_version=r["published"], updated_at=r["modified"],
                     published_trigger=json.loads(r["published_trigger"]) if r["published_trigger"] else None)
                for r in rows]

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
            head = self.head(flow.id)
            self._invalidate(flow.id, "流程已重新发布", scheduled_only=head["published"] == flow.version)
            self.db.execute("UPDATE flow_heads SET published=?,enabled=0,schedule_epoch=schedule_epoch+1 WHERE id=?",
                            (flow.version, flow.id))
            self.db.execute("UPDATE flow_versions SET bindings=? WHERE id=? AND version=?",
                            (encode(bindings), flow.id, flow.version))

    def enable(self, key, enabled):
        with self.db:
            if not enabled:
                self._invalidate(key, "调度已暂停", scheduled_only=True)
            self.db.execute("UPDATE flow_heads SET enabled=?,schedule_epoch=schedule_epoch+1 WHERE id=? AND enabled<>?",
                            (int(enabled), key, int(enabled)))
            return self.db.execute("SELECT coalesce(max(seq),0) FROM captures").fetchone()[0]

    def _invalidate(self, key, reason, *, scheduled_only=False):
        # 仅撤销未取执行权的建议。已发出的请求即使暂停也要继续记录回执。
        sql = """SELECT a.body FROM flow_actions a JOIN flow_runs r ON r.id=a.run_id
                 WHERE a.status='pending' AND r.flow=?"""
        if scheduled_only:
            sql += " AND json_extract(r.summary,'$.trigger') <> 'manual'"
        for row in self.db.execute(sql, (key,)).fetchall():
            self._update_action(dict(json.loads(row[0]), status="rejected", error=reason))

    def archive(self, key):
        with self.db:
            self._invalidate(key, "流程已归档")
            self.db.execute("UPDATE flow_heads SET archived=1 WHERE id=?", (key,))

    def _run_cursor(self, anchor, key, unknown_only):
        cursor = self.db.execute(
            f"SELECT created,rowid,flow,{_UNKNOWN_ACTION} FROM flow_runs r WHERE id=?", (anchor,)).fetchone()
        if not cursor or (key and cursor[2] != key) or (unknown_only and not cursor[3]):
            raise ValueError("运行翻页位置不在当前筛选范围，请返回最新记录")
        return cursor[:2]

    def runs(self, key=None, limit=50, *, before_id=None, after_id=None, unknown_only=False):
        if before_id and after_id:
            raise ValueError("翻页时只能指定一个方向")
        source = "flow_runs r"
        flag = _UNKNOWN_ACTION
        if unknown_only:
            # 未知通常很少。从局部索引取运行 ID，避免在锁内逐次扫描所有正常运行。
            source = """(SELECT DISTINCT run_id FROM flow_actions WHERE status='unknown') u
                        CROSS JOIN flow_runs r ON r.id=u.run_id"""
            flag = "1"
        conditions, values = [], []
        if key:
            conditions.append("r.flow=?")
            values.append(key)
        anchor = before_id or after_id
        if anchor:
            # 对外只给稳定 ID。同刻按原入队顺序比较，新插到前面的记录不改变下一页起点。
            conditions.append("(r.created,r.rowid) > (?,?)" if after_id else "(r.created,r.rowid) < (?,?)")
            values.extend(self._run_cursor(anchor, key, unknown_only))
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        direction = "ASC" if after_id else "DESC"
        query = (f"SELECT r.summary,{flag} FROM {source}{where} "
                 f"ORDER BY r.created {direction},r.rowid {direction} LIMIT ?")
        rows = self.db.execute(query, (*values, limit))
        items = [dict(json.loads(summary), has_unknown_action=bool(unknown)) for summary, unknown in rows]
        if after_id:
            items.reverse()
        return items

    def run(self, run_id):
        row = self.db.execute("SELECT summary,detail FROM flow_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise Missing("运行记录不存在")
        actions = [json.loads(a[0]) for a in self.db.execute(
            "SELECT body FROM flow_actions WHERE run_id=?", (run_id,))]
        for action in actions:
            action.pop("_deadline", None)
        return dict(json.loads(row[0]), **json.loads(row[1]), actions=actions)

    def capture_sequence(self, run_id, key):
        row = self.db.execute("""SELECT json_extract(d.value,'$.latest_capture_seq')
                                 FROM flow_runs r, json_each(r.detail,'$.trace.derivations') d
                                 WHERE r.id=? AND r.status='succeeded' AND d.key=?""", (run_id, key)).fetchone()
        return row[0] if row else None

    def create_run(self, summary, detail):
        with self.db:
            self.db.execute("INSERT INTO flow_runs VALUES(?,?,?,?,?,?)", (
                summary["id"], summary["pipeline_id"], summary["status"], summary["created_at"],
                encode(summary), encode(detail)))

    def store_result(self, summary, detail, *, dataset=None, action=None):
        """调用者持有结果事务。此处不能提前提交同一连接中的资源登记。"""
        saved = self.db.execute("UPDATE flow_runs SET status=?,summary=?,detail=? WHERE id=?",
                                (summary["status"], encode(summary), encode(detail), summary["id"]))
        if saved.rowcount != 1:
            raise Missing("运行记录不存在")
        if dataset:
            meta, manifest = dataset
            self.db.execute("INSERT INTO flow_datasets VALUES(?,?,?)", (meta["id"], encode(meta), encode(manifest)))
        if action:
            self.db.execute("INSERT INTO flow_actions VALUES(?,?,?,?)",
                            (action["id"], action["run_id"], action["status"], encode(action)))

    def datasets(self, limit, offset=0, q=""):
        sql, args = " FROM flow_datasets", ()
        if q.strip():
            sql += """ WHERE instr(casefold(id),?) OR instr(casefold(json_extract(summary,'$.name')),?)
                       OR instr(casefold(json_extract(summary,'$.pipeline_id')),?)"""
            args = (q.strip().casefold(),) * 3
        count = self.db.execute("SELECT count(*)" + sql, args).fetchone()[0]
        rows = self.db.execute("SELECT summary" + sql + " ORDER BY rowid DESC LIMIT ? OFFSET ?",
                               (*args, limit, offset))
        return dict(items=[json.loads(r[0]) for r in rows], total=count)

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

    def action_taken(self, item):
        # 同批次重复运行会产生不同 run_id/操作 ID。它们共享同一份操作依据。
        row = self.db.execute("""
            SELECT 1 FROM flow_actions WHERE status IN ('executing','applied','failed','unknown')
            AND json_extract(body,'$.context.capture_id')=? AND json_extract(body,'$.operation')=? LIMIT 1
        """, (item["context"]["capture_id"], item["operation"])).fetchone()
        return row is not None

    def _update_action(self, action):
        # 离开 pending 后不再使用进程局部的单调时钟。重启恢复也走这里。
        action.pop("_deadline", None)
        self.db.execute("UPDATE flow_actions SET status=?,body=? WHERE id=?",
                        (action["status"], encode(action), action["id"]))

    def update_action(self, action):
        with self.db:
            self._update_action(action)
