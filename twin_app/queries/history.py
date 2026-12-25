"""历史分析只读查询。原始曲线、全区间统计和倒序明细各自有独立的返回预算。"""

import json
import sqlite3
import time
from contextlib import contextmanager
from statistics import median

from .base import ReadOnlyQueries

LIMIT = 10_000
STAMP = "timeline_at"
WINDOW = f"FROM samples WHERE node=? AND {STAMP}>=? AND {STAMP}<?"


def _gaps(db, key, start, end, rows):
    """按来源告警的实际重叠区间断线。规律采样的长间隔只标为疑似缺口。"""
    config = db.execute("SELECT body FROM signal_configs WHERE id=?", (key,)).fetchone()
    signal = json.loads(config[0]) if config else {}
    sources = {r["source_id"] for r in rows} or {signal.get("source_id")}
    if len(sources) != 1 or sources & {None, "manual"}:
        return []
    source = sources.pop()
    gaps = [dict(start=max(a, start), end=min(b, end), kind="source") for a, b in db.execute(
        """SELECT created,coalesce(recovered_at,?) FROM incidents
           WHERE topic=? AND created<? AND (recovered_at>? OR active=1) ORDER BY created""",
        (end, "source/" + source, end, start)) if a < b]
    policy = signal.get("history", {})
    if policy.get("mode") not in ("all", "interval") or signal.get("source_id") != source:
        return gaps
    pairs = [(a["timeline_at"], b["timeline_at"]) for a, b in zip(rows, rows[1:])]
    steps = [b - a for a, b in pairs if b > a]
    if len(steps) >= 5:
        period = median(steps)
        if sum(abs(d - period) <= period * .25 for d in steps) >= .75 * len(steps):
            threshold = 3 * max(period, policy.get("interval_seconds") or 0)
            i = 0
            suspected = []
            for a, b in pairs:
                while i < len(gaps) and gaps[i]["end"] <= a:
                    i += 1
                if b - a > threshold and (i == len(gaps) or gaps[i]["start"] >= b):
                    suspected.append(dict(start=a, end=b, kind="suspected"))
            gaps = sorted(gaps + suspected, key=lambda g: g["start"])
    return gaps


def _series(db, key, start, end):
    """在有序索引上扫描统计值，超限时丢弃绘图数据，极值并列取首次出现。"""
    items = []
    total = good = 0
    low = high = None
    sql = f"SELECT body,late,timeline_at {WINDOW} ORDER BY {STAMP},seq"
    for body, late, timeline_at in db.execute(sql, (key, start, end)):
        row = dict(json.loads(body), timeline_at=timeline_at)
        total += 1
        if total <= LIMIT:
            items.append(dict(row, late=bool(late)))
        elif total == LIMIT + 1:
            items.clear()
        if row["quality"] != "good":
            continue
        good += 1
        value = row["value"]
        if type(value) in (float, int):
            if low is None or value < low["value"]:
                low = dict(value=value, at=row["timeline_at"])
            if high is None or value > high["value"]:
                high = dict(value=value, at=row["timeline_at"])
    gaps = _gaps(db, key, start, end, items) if total <= LIMIT else []
    return dict(items=items, over_limit=total > LIMIT, gaps=gaps,
                stats=dict(total=total, good=good, abnormal=total-good, min=low, max=high))


class HistoryQueries(ReadOnlyQueries):
    @contextmanager
    def _window(self, start, end):
        """限制读事务时长，避免大范围扫描长期阻塞单机采集写入。"""
        if start >= end:
            raise ValueError("结束时间必须晚于开始时间")
        with self._snapshot() as db:
            deadline = time.monotonic() + 3
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 2000)
            try:
                yield db
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_INTERRUPT:
                    raise
                raise ValueError("查询超时，请缩小时间范围") from exc
            finally:
                db.set_progress_handler(None, 0)

    def trends(self, node_ids, start, end):
        """一次请求最多六条曲线，共享同一批次的数据库快照。"""
        with self._window(start, end) as db:
            return {k: _series(db, k, start, end) for k in dict.fromkeys(node_ids)}

    def records(self, node_id, start, end, limit, cursor):
        """首屏固定写入序号上界，按时间轴时间和序号翻页，排除之后补写的迟到记录。"""
        filters = [node_id, start, end]
        with self._window(start, end) as db:
            sql = f"SELECT seq,body,late,timeline_at FROM samples WHERE node=? AND {STAMP}>=?"
            args = [node_id, start]
            if cursor is None:
                upper = db.execute("SELECT max(seq) FROM samples").fetchone()[0]
                sql += f" AND {STAMP}<?"
                args.append(end)
            else:
                try:
                    upper, last, previous = json.loads(cursor)
                    if (previous != filters or type(upper) is not int or type(last) is not int
                            or not 0 < last <= upper < 2**63):
                        raise ValueError
                except (ValueError, TypeError):
                    raise ValueError("分页位置无效，请从首页重新查询") from None
                position = db.execute("SELECT timeline_at FROM samples WHERE node=? AND seq=?",
                                      (node_id, last)).fetchone()
                if not position or not start <= position[0] < end:
                    raise ValueError("分页位置无效，请从首页重新查询")
                # 显式收窄时间索引上界，避免深页重扫已显示的数据。同刻还须按序号分界。
                sql += f" AND {STAMP}<=? AND ({STAMP},seq)<(?,?) AND seq<=?"
                args.extend((position[0], position[0], last, upper))
            rows = db.execute(sql + f" ORDER BY {STAMP} DESC,seq DESC LIMIT ?", (*args, limit+1)).fetchall()
        following = json.dumps([upper, rows[limit-1][0], filters], ensure_ascii=False) if len(rows) > limit else None
        return dict(items=[dict(json.loads(body), late=bool(late), timeline_at=at) for _, body, late, at in rows[:limit]],
                    next_cursor=following)
