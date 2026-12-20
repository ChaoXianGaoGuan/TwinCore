"""监控只读查询。文件库不占用业务写锁，内存库只在提取行时持锁。"""

import json
import sqlite3
from contextlib import closing
from pathlib import Path


class MonitorQueries:
    def __init__(self, path, db, lock):
        self._uri = None if str(path) == ":memory:" else Path(path).resolve().as_uri() + "?mode=ro"
        self._memory = db if not self._uri else None
        self._lock = lock

    def _read(self, sql, args):
        if self._memory is not None:
            with self._lock:
                return self._memory.execute(sql, args).fetchall()
        with closing(sqlite3.connect(self._uri, uri=True, timeout=3)) as reader:
            return reader.execute(sql, args).fetchall()

    def history(self, key, start, end, limit):
        if start >= end:
            raise ValueError("结束时间必须晚于开始时间")
        rows = self._read("""
            SELECT body,late FROM samples WHERE node=?
            AND json_extract(body,'$.collected_at')>=? AND json_extract(body,'$.collected_at')<?
            ORDER BY json_extract(body,'$.collected_at') DESC,seq DESC LIMIT ?
        """, (key, start, end, limit + 1))
        return dict(items=[dict(json.loads(body), late=bool(late)) for body, late in reversed(rows[:limit])],
                    truncated=len(rows) > limit)

    def alerts(self, start=None, end=None):
        if start is not None and start >= end:
            raise ValueError("结束时间必须晚于开始时间")
        # 使用事件留存的规则快照，避免按现有规则误配已删除或修改的测点。
        sql = """SELECT i.id,i.topic,i.message,i.created,i.acknowledged,r.body
                 FROM incidents i LEFT JOIN incident_rules r ON i.id=r.id WHERE """
        if start is None:
            rows = self._read(sql + "i.active=1", ())
        else:
            rows = self._read(sql + "i.created>=? AND i.created<? ORDER BY i.created DESC LIMIT 10001",
                              (start, end))
        items = []
        for uid, topic, message, created, ack, body in (rows if start is None else rows[:10000]):
            rule = json.loads(body) if body else {}
            node = topic[6:] if topic.startswith("value/") else rule.get("node_id")
            items.append(dict(id=uid, node_id=node, rule_id=rule.get("rule_id"), topic=topic,
                              message=message, created=created, acknowledged=bool(ack)))
        return dict(items=items, total=len(items), truncated=len(items) < len(rows))
