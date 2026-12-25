"""批处理只读输入。开始时固定追加序号上界，每页复制完就释放读事务，再计算或调算法。"""

import json

from .base import ReadOnlyQueries


class FlowQueries(ReadOnlyQueries):
    def upper(self):
        with self._snapshot() as db:
            return tuple(db.execute("""SELECT coalesce((SELECT max(seq) FROM samples),0),
                                      coalesce((SELECT max(seq) FROM captures),0)""").fetchone())

    def capture_events(self, after, source, kind):
        return self._read("""SELECT seq,capture_id FROM captures
                          WHERE seq>? AND source_id=? AND kind=? ORDER BY seq LIMIT 32""",
                          (after, source, kind))

    def session_bounds(self, session_id, upper, *, replay):
        # 回放可能面对事后导入的旧会话。起止按实际可用时间取，避免生成数年的空时间桶。
        when = "max(ended_at,recorded_at)" if replay else "ended_at"
        return self._read(f"SELECT min({when}),max({when}) FROM captures WHERE session_id=? AND seq<=?",
                          (session_id, upper[1]))[0]

    def series(self, node, start, end, upper, *, session_id=None, kind=None, replay=False, recent=None,
               independent=False, available_by=None):
        """会话/批次查询走完整归档。普通查询沿用历史策略。回放以实存可用时间决定因果顺序。"""
        archived = not independent and (session_id is not None or kind is not None)
        if archived:
            where = ["s.node=?", "c.seq<=?"]
            args = [node, upper[1]]
            # 先按会话或种类定位时间页，再由 (capture_id,node) 查成员，避免每页按测点重排。
            source = "captures c CROSS JOIN capture_samples s ON c.capture_id=s.capture_id"
            event, seq, received = "c.ended_at", "c.seq", "c.recorded_at"
            if session_id is not None:
                where.append("c.session_id=?")
                args.append(session_id)
            if kind is not None:
                where.append("c.kind=?")
                args.append(kind)
        else:
            where = ["s.node=?", "s.seq<=?"]
            args = [node, upper[0]]
            source = "samples s LEFT JOIN captures c ON c.capture_id=json_extract(s.body,'$.capture_id')"
            event, seq, received = "s.timeline_at", "s.seq", "s.recorded_at"
            if independent:
                where.append("json_extract(s.body,'$.capture_id') IS NULL")
            if replay or available_by is not None or recent is not None:
                # 无法证明旧库接收时刻的观测仅供离线分析。
                where.append("s.late=0")
        if available_by is not None:
            where.append(f"{received}<=?")
            args.append(available_by)
        stamp = f"max({event},{received})" if replay else event
        direction = "DESC" if recent is not None else "ASC"
        query = f"""SELECT {stamp},{seq},s.body,{received},json_type(c.body,'$.context.valid'),
                           c.session_id,c.kind,c.ended_at
                    FROM {source} WHERE {" AND ".join(where)}"""
        marker = None
        left = recent
        while left is None or left > 0:
            sql = query
            values = args.copy()
            if start is not None and (not marker or recent is not None):
                sql += f" AND {stamp} >= ?"
                values.append(start)
            if end is not None and (not marker or recent is None):
                sql += f" AND {stamp} < ?"
                values.append(end)
            if marker:
                symbol = "<" if recent is not None else ">"
                # 显式标量下界使表达式索引也能从游标处开始，元组比较则保留同刻的后续行。
                sql += f" AND {stamp}{symbol}=?"
                values.append(marker[0])
                sql += f" AND ({stamp},{seq}){symbol}(?,?)"
                values.extend(marker)
            limit = 512 if left is None else min(left, 512)
            rows = self._read(sql + f" ORDER BY {stamp} {direction},{seq} {direction} LIMIT ?",
                              (*values, limit))
            for at, position, raw, recorded, valid, session, category, closed in rows:
                yield dict(at=at, seq=position, sample=json.loads(raw), recorded_at=recorded,
                           valid=valid is None or valid == "true", session_id=session, kind=category,
                           ended_at=closed, archived=archived)
            if len(rows) < limit:
                return
            marker = rows[-1][:2]
            if left is not None:
                left -= len(rows)
