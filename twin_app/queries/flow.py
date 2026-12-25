"""批处理只读输入。开始时固定追加序号上界，每页复制完就释放读事务，再计算或调算法。"""

import json

from .base import ReadOnlyQueries


# 普通上报先于完整归档时，去重保留首次入库行。用现有的 original_capture 身份索引
# 找到后来确认的归属，且只查本次快照内的批次，不让归档中的另一份副本重复参与聚合。
_SAMPLES = """samples s LEFT JOIN captures c ON c.seq<=? AND c.capture_id=coalesce(
    json_extract(s.body,'$.capture_id'), (
        SELECT m.capture_id FROM capture_samples m
        WHERE json_extract(s.body,'$.quality')='good' AND json_extract(s.body,'$.observation_id') IS NOT NULL
          AND m.node=s.node AND json_extract(m.body,'$.quality')='good'
          AND json_extract(m.body,'$.source_id')=json_extract(s.body,'$.source_id')
          AND json_extract(m.body,'$.observation_id')=json_extract(s.body,'$.observation_id')
          AND json_extract(m.body,'$.source_at') IS json_extract(s.body,'$.source_at')
          AND json_extract(m.body,'$.value') IS json_extract(s.body,'$.value')
    ))"""


def _event(row, *, archived, replay):
    """还原成员归属。回放区分首次上报和后续追加入档。"""
    (at, position, raw, recorded, valid, session, category, closed, stamp_at, capture,
     capture_recorded, cursor, capture_id, info, first) = row
    sample = json.loads(raw)
    if first is not None:
        sample["first_collected_at"] = first
    derivation = json.loads(info) if info else None
    if derivation:
        session = derivation["session_id"]
    assigned = None
    if not archived and capture_id and not sample.get("capture_id"):
        if replay:
            # 回放首报时追加入档尚未发生，只有到了入档时刻才应停止独立沿用。
            assigned = (capture, capture_recorded)
            capture = capture_recorded = cursor = valid = session = category = closed = None
        else:
            sample["capture_id"] = capture_id
    return dict(at=at, seq=position, sample=sample, recorded_at=recorded, assigned=assigned,
                valid=valid is None or valid == "true", session_id=session, kind=category,
                ended_at=closed, archived=archived, event_at=stamp_at, capture_seq=capture,
                capture_recorded_at=capture_recorded, sample_cursor=cursor, derivation=derivation)


class FlowQueries(ReadOnlyQueries):
    def upper(self):
        with self._snapshot() as db:
            return tuple(db.execute("""SELECT coalesce((SELECT max(seq) FROM samples),0),
                                      coalesce((SELECT max(seq) FROM captures),0)""").fetchone())

    def next_capture(self, after, source, kind):
        rows = self._read("""SELECT seq,capture_id FROM captures
                            WHERE seq>? AND source_id=? AND kind=? ORDER BY seq LIMIT 1""",
                          (after, source, kind))
        return tuple(rows[0]) if rows else None

    def capture_backlog(self, after, source, kind):
        rows = self._read("""SELECT recorded_at FROM captures
                          WHERE seq>? AND source_id=? AND kind=? ORDER BY seq LIMIT 1001""",
                          (after, source, kind))
        return min(len(rows), 1000), len(rows) > 1000, rows[0][0] if rows else None

    def session_bounds(self, session_id, upper, *, replay):
        # 回放可能面对事后导入的旧会话。起止按实际可用时间取，避免生成数年的空时间桶。
        when = "max(ended_at,recorded_at)" if replay else "ended_at"
        return self._read(f"SELECT min({when}),max({when}) FROM captures WHERE session_id=? AND seq<=?",
                          (session_id, upper[1]))[0]

    def derivation(self, node, run_id):
        # 同一运行可写多个互不相干的测点。只读该写入分支真正使用的输入，不套用整次运行的会话。
        rows = self._read("""SELECT d.value FROM flow_runs r, json_each(r.detail,'$.trace.derivations') d
                           WHERE r.id=? AND r.status='succeeded' AND d.key=?""", (run_id, node))
        return json.loads(rows[0][0]) if rows else None

    def series(self, node, start, end, upper, *, session_id=None, kind=None, replay=False, recent=None,
               independent=False, available_by=None, measured_from=None, measured_until=None,
               derived=False, reverse=False, archive_only=False):
        """会话/批次查询走完整归档。普通查询沿用历史策略。回放以实存可用时间决定因果顺序。"""
        archived = not derived and not independent and (archive_only or session_id is not None or kind is not None)
        reverse = reverse or recent is not None
        metadata = first = "NULL"
        if archived:
            first = "s.first_collected_at"
            where = ["s.node=?", "c.seq<=?"]
            args = [node, upper[1]]
            # 先按会话或种类定位时间页，再由 (capture_id,node) 查成员，避免每页按测点重排。
            source = "captures c CROSS JOIN capture_observations s ON c.capture_id=s.capture_id"
            if session_id is None and kind is None:
                source = "capture_observations s JOIN captures c ON c.capture_id=s.capture_id"
            event, seq, received = "c.ended_at", "c.seq", "c.recorded_at"
            if session_id is not None:
                where.append("c.session_id=?")
                args.append(session_id)
            if kind is not None:
                where.append("c.kind=?")
                args.append(kind)
        else:
            where = ["s.node=?", "s.seq<=?"]
            args = [upper[1], node, upper[0]]
            source = _SAMPLES
            event, seq, received = "s.timeline_at", "s.seq", "s.recorded_at"
            if derived:
                # 计算测点靠运行 ID 和测点 ID 追溯来源。未保存历史的读数不会出现在此查询。
                source += """ LEFT JOIN flow_runs r ON r.id=json_extract(s.body,'$.observation_id')
                            AND r.status='succeeded'
                            LEFT JOIN json_each(r.detail,'$.trace.derivations') d ON d.key=s.node"""
                metadata = "d.value"
                if session_id is not None:
                    where.append("json_extract(d.value,'$.session_id')=?")
                    args.append(session_id)
            if independent:
                where.append("json_extract(s.body,'$.capture_id') IS NULL")
                if not replay:
                    where.append("c.capture_id IS NULL")
            if replay or available_by is not None or reverse:
                # 无法证明旧库接收时刻的观测仅供离线分析。
                where.append("s.late=0")
        if measured_from is not None:
            where.append(f"{event}>=?")
            args.append(measured_from)
        if measured_until is not None:
            # 会话可恰在最后一次采集时结束。此处约束测量时刻，回放的入库时刻另行检查。
            where.append(f"{event}<=?")
            args.append(measured_until)
        if available_by is not None:
            where.append(f"{received}<=?")
            args.append(available_by)
        stamp = f"max({event},{received})" if replay else event
        # 流式回放按何时可见排序。倒查某时刻可见的最新读数，仍按测量时间判新旧。
        order = event if recent is not None else stamp
        direction = "DESC" if reverse else "ASC"
        query = f"""SELECT {stamp},{seq},s.body,{received},json_type(c.body,'$.context.valid'),
                           c.session_id,c.kind,c.ended_at,{event},c.seq,c.recorded_at,
                           json_extract(c.body,'$.sample_cursor'),c.capture_id,{metadata},{first}
                    FROM {source} WHERE {" AND ".join(where)}"""
        marker = None
        left = recent
        while left is None or left > 0:
            sql = query
            values = args.copy()
            if start is not None and (not marker or reverse):
                sql += f" AND {stamp} >= ?"
                values.append(start)
            if end is not None and (not marker or not reverse or order != stamp):
                sql += f" AND {stamp} < ?"
                values.append(end)
            if marker:
                symbol = "<" if reverse else ">"
                # 显式标量下界使表达式索引也能从游标处开始，元组比较则保留同刻的后续行。
                sql += f" AND {order}{symbol}=?"
                values.append(marker[0])
                sql += f" AND ({order},{seq}){symbol}(?,?)"
                values.extend(marker)
            limit = 512 if left is None else min(left, 512)
            rows = self._read(sql + f" ORDER BY {order} {direction},{seq} {direction} LIMIT ?",
                              (*values, limit))
            for row in rows:
                event_row = _event(row, archived=archived, replay=replay)
                yield event_row
            if len(rows) < limit:
                return
            marker = (event_row["event_at" if recent is not None else "at"], event_row["seq"])
            if left is not None:
                left -= len(rows)
