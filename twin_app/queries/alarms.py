"""按触发时留存的身份查询告警，独立于当前模板、规则和实时采样。"""

import json

from .base import ReadOnlyQueries


class AlarmQueries(ReadOnlyQueries):
    def detail(self, alert_id):
        """复用历史列表的快照解析，回溯无需依赖当前规则。"""
        rows = self.page(None, None, None, None, None, None, 1, None, alert_id=alert_id)
        return next(iter(rows["items"]), None)

    def page(self, start, end, active, acknowledged, node_id, rule_id, limit, cursor, *, alert_id=None):
        if start is not None and end is not None and start >= end:
            raise ValueError("结束时间必须晚于开始时间")
        filters = [start, end, active, acknowledged, node_id, rule_id]
        conditions, args = ["1=1"], []
        for clause, value in zip(("i.created>=?", "i.created<?", "i.active=?", "i.acknowledged=?"), filters):
            if value is not None:
                conditions.append(clause)
                args.append(value)
        if alert_id is not None:
            conditions.append("i.id=?")
            args.append(alert_id)
        if node_id is not None:
            conditions.append("(i.topic IN (?,?) OR json_extract(r.body,'$.node_id')=?)")
            args.extend(("value/" + node_id, "connection/" + node_id, node_id))
        if rule_id is not None:
            conditions.append("i.topic=?")
            args.append("rule/" + rule_id)

        # 首屏同一条 SQL 固定最大 ID。后续页按 (发生时间, ID) 排他翻页，
        # 即使随后新增一条时间更早的记录，也不会挤入本轮结果。
        bound = "(SELECT max(id) FROM incidents)"
        if cursor is not None:
            try:
                upper, last, previous = json.loads(cursor)
                if previous != filters or not all(type(v) is int and 0 < v < 2**63 for v in (upper, last)) or last > upper:
                    raise ValueError
            except (ValueError, TypeError):
                raise ValueError("分页位置无效，请从首页重新查询") from None
            bound = "?"
            args.insert(0, upper)
            conditions.append("i.id<=? AND (i.created,i.id)<(SELECT created,id FROM incidents WHERE id=?)")
            args.extend((upper, last))
        sql = f"""SELECT {bound},i.id,i.created,i.topic,i.message,i.active,i.acknowledged,
                         i.acknowledged_at,i.recovered_at,i.close_reason,r.body,s.body
                  FROM incidents i LEFT JOIN incident_rules r ON r.id=i.id
                  LEFT JOIN incident_samples s ON s.id=i.id
                  WHERE {' AND '.join(conditions)} ORDER BY i.created DESC,i.id DESC LIMIT ?"""
        rows = self._read(sql, (*args, limit + 1))
        items = []
        for _, uid, created, topic, message, live, ack, ack_at, recovered, reason, rule_body, sample in rows[:limit]:
            rule = json.loads(rule_body) if rule_body else None
            category, _, key = topic.partition("/")
            node = key if category in ("value", "connection") else rule["node_id"] if rule else None
            items.append(dict(id=uid, created=created, topic=topic, message=message, active=bool(live),
                              acknowledged=bool(ack), acknowledged_at=ack_at, recovered_at=recovered,
                              close_reason=reason, node_id=node, rule_id=key if category == "rule" else None,
                              rule=rule, sample=json.loads(sample) if sample else None))
        following = json.dumps([rows[0][0], items[-1]["id"], filters], ensure_ascii=False) if len(rows) > limit else None
        return dict(items=items, next_cursor=following)
