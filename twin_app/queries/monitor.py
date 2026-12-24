"""监控只读查询。文件库不占用业务写锁，内存库只在提取行时持锁。"""

import json

from .base import ReadOnlyQueries


class MonitorQueries(ReadOnlyQueries):
    def history(self, key, start, end, limit):
        if start >= end:
            raise ValueError("结束时间必须晚于开始时间")
        rows = self._read("""
            SELECT body,late,timeline_at FROM samples WHERE node=?
            AND timeline_at>=? AND timeline_at<?
            ORDER BY timeline_at DESC,seq DESC LIMIT ?
        """, (key, start, end, limit + 1))
        return dict(items=[dict(json.loads(body), late=bool(late), timeline_at=at) for body, late, at in reversed(rows[:limit])],
                    truncated=len(rows) > limit)

    def alerts(self, start=None, end=None):
        if start is not None and start >= end:
            raise ValueError("结束时间必须晚于开始时间")
        # 使用事件留存的规则快照，避免按现有规则误配已删除或修改的测点。
        sql = """SELECT i.id,i.topic,i.message,i.created,i.acknowledged,r.body,coalesce(s.timeline_at,i.created) AS mark_at
                 FROM incidents i LEFT JOIN incident_rules r ON i.id=r.id LEFT JOIN incident_samples s ON i.id=s.id WHERE """
        if start is None:
            rows = self._read(sql + "i.active=1", ())
        else:
            rows = self._read(sql + "coalesce(s.timeline_at,i.created)>=? AND coalesce(s.timeline_at,i.created)<? ORDER BY mark_at DESC LIMIT 10001",
                              (start, end))
        items = []
        for uid, topic, message, created, ack, body, mark_at in (rows if start is None else rows[:10000]):
            rule = json.loads(body) if body else {}
            node = topic[6:] if topic.startswith("value/") else rule.get("node_id")
            items.append(dict(id=uid, node_id=node, rule_id=rule.get("rule_id"), topic=topic,
                              message=message, created=created, mark_at=mark_at, acknowledged=bool(ack)))
        return dict(items=items, total=len(items), truncated=len(items) < len(rows))
