"""仿真确认的只读依据。调用者持服务锁，完成检查后再领取一次执行权。"""

from typing import NamedTuple

from .archive import UNCERTAIN_ORDER


_ORDER = """
    c.seq,json_extract(c.body,'$.sample_cursor'),
    (SELECT p.seq FROM samples p WHERE p.node=m.node AND json_extract(p.body,'$.quality')='good'
     AND json_extract(p.body,'$.source_id')=json_extract(m.body,'$.source_id')
     AND json_extract(p.body,'$.observation_id')=json_extract(m.body,'$.observation_id')
     AND json_extract(p.body,'$.capture_id') IS NULL AND json_extract(m.body,'$.quality')='good' LIMIT 1),
    EXISTS(SELECT 1 FROM json_each(c.body,'$.superseded_nodes') WHERE value=m.node),
    EXISTS(SELECT 1 FROM json_each(c.body,'$.unrecorded_ties') WHERE value=m.node)
"""


class _Member(NamedTuple):
    sequence: int
    cursor: int | None
    first: int | None
    superseded: bool
    gap: bool

    @property
    def order(self):
        """普通首报排在同游标的所有批次之前。后补归档不改变首次可见顺序。"""
        if self.cursor is None:
            return None
        if self.first is not None and self.first <= self.cursor:
            return self.first, 0
        return self.cursor, self.sequence


class ActionEvidence:
    def __init__(self, db):
        self.db = db

    def current_capture(self, key):
        row = self.db.execute("""
            SELECT 1 FROM captures c WHERE c.capture_id=? AND NOT EXISTS (
                SELECT 1 FROM captures newer WHERE newer.session_id=c.session_id
                AND newer.source_id=c.source_id AND newer.kind=c.kind
                AND (newer.seq>c.seq OR newer.ended_at>c.ended_at)
            )""", (key,)).fetchone()
        return row is not None

    def _member(self, node, capture_id):
        row = self.db.execute(f"""SELECT {_ORDER}
            FROM captures c JOIN capture_samples m ON m.capture_id=c.capture_id
            WHERE c.capture_id=? AND m.node=?""", (capture_id, node)).fetchone()
        return _Member(*row) if row else None

    def _current_order(self, node, current):
        if current.capture_id:
            member = self._member(node, current.capture_id)
            return member.order if member else None
        if current.quality != "good" or current.observation_id is None:
            return None
        row = self.db.execute("""
            SELECT seq FROM samples WHERE node=? AND json_extract(body,'$.quality')='good'
            AND json_extract(body,'$.source_id')=? AND json_extract(body,'$.observation_id')=?
        """, (node, current.source_id, current.observation_id)).fetchone()
        return (row[0], 0) if row else None

    def _tied_members(self, node, capture_id, stamp, direct):
        # 直接归档时，更早批次的同刻成员必定在先，仅需核对游标缺失和首报丢失。
        # 追加入档时则需比较观察顺序。在一次查询内取全，避免每遇到同刻成员就再查一次。
        if direct:
            prior = f"(SELECT * FROM captures WHERE {UNCERTAIN_ORDER}) c CROSS JOIN capture_observations m"
        else:
            prior = "captures c JOIN capture_observations m"
        rows = self.db.execute(f"""
            SELECT {_ORDER} FROM captures base JOIN {prior} ON m.capture_id=c.capture_id
            WHERE base.capture_id=? AND c.session_id=base.session_id AND c.source_id=base.source_id
              AND c.kind=base.kind AND c.seq<base.seq AND m.node=?
              AND m.reported_at>=? AND coalesce(m.first_collected_at,m.reported_at)=?
        """, (capture_id, node, stamp, stamp))
        return (_Member(*row) for row in rows)

    def superseded(self, ref, stamp, current):
        """过滤保存的上一条历史不一定比当前帧更新。同刻按首次可证的提交顺序判断。"""
        node, capture_id = ref["node_id"], ref["capture_id"]
        member = self._member(node, capture_id)
        if not member or member.superseded or member.gap:
            return True
        order = member.order
        if (current and current.source_id == ref["source_id"]
                and (current.quality != "good" or current.observation_id != ref["observation_id"])):
            if current.timeline_at > stamp:
                return True
            if current.timeline_at == stamp:
                other = self._current_order(node, current)
                if not order or not other or other >= order:
                    return True
        # 不能用批次结束时刻预筛。早批次也可能记录了稍后才到达的撤销或质量变化。
        newer = self.db.execute("""
            SELECT 1 FROM captures base
            JOIN capture_observations m ON m.session_id=base.session_id AND m.source_id=base.source_id
                                       AND m.kind=base.kind AND m.seq<base.seq
            WHERE base.capture_id=? AND m.node=? AND m.reported_at>?
              AND coalesce(m.first_collected_at,m.reported_at)>? LIMIT 1
        """, (capture_id, node, stamp, stamp)).fetchone()
        if newer:
            return True
        direct = order is not None and order[1] != 0
        return any(m.gap or not order or not m.order or m.order > order
                   for m in self._tied_members(node, capture_id, stamp, direct))
