"""按 API 十进制秒划分半开区间。比较时不加容差，相邻的可表示时刻仍须可区分。"""

from decimal import Context, Decimal, ROUND_CEILING
from itertools import groupby
from math import inf, nextafter

MAX_BINS = 5_000_000
# 有效 UTC 秒最多 12 位整数，浮点零点相邻值为 5e-324。保留两端相减的最低一位。
_CLOCK = Context(prec=350)


def _seconds(value):
    return Decimal(str(value))


def observed_at(sample):
    value = sample.get("source_at")
    if value is not None:
        return value
    return sample.get("first_collected_at", sample["collected_at"])


def age(event, now):
    # 派生结果按所属帧排列，但缓存测量不会因新帧结束或二次写回而续期。
    measured = (event.get("derivation") or {}).get("measured_at", observed_at(event["sample"]))
    return _CLOCK.subtract(_seconds(now), _seconds(measured))


def timely(event, now, limit):
    elapsed = age(event, now)
    # 下游允许等待更久，也不能延长上游分支明确给出的有效期。
    expiry = (event.get("derivation") or {}).get("expires_at")
    return (elapsed >= 0 and (limit is None or elapsed <= _seconds(limit))
            and (expiry is None or _seconds(now) <= _seconds(expiry)))


def deadline(observed, limit):
    # 有效期保存成浮点秒，下一个可表示时刻若已超过界限，不能多给一次授权。
    exact = _CLOCK.add(_seconds(observed), _seconds(limit))
    stamp = float(exact)
    return nextafter(stamp, -inf) if _seconds(stamp) > exact else stamp


class ReplayFrame:
    """把入库时间和两个提交游标一起固定，系统时钟并列或回拨时仍能还原当时可见范围。"""

    def __init__(self, event, upper):
        self.at = event["at"]
        self.session_id = event["session_id"]
        self.cutoff = min(event["ended_at"], self.at)
        self.received = event["capture_recorded_at"]
        self.cursor = event["sample_cursor"]
        self.upper = (upper[0] if self.cursor is None else min(self.cursor, upper[0]), event["capture_seq"])

    def available_by(self, archived):
        if not archived and self.cursor is None:
            return nextafter(self.received, -inf)
        return self.received

    def visible(self, event):
        if event["assigned"] and event["assigned"][0] <= self.upper[1]:
            return False
        # 普通历史中的本帧成员跟随归档提交，序号会大于本帧的普通历史游标。
        if event["capture_seq"] == self.upper[1]:
            return True
        archived = event["archived"]
        return (event["seq"] <= self.upper[1 if archived else 0]
                and event["recorded_at"] <= self.available_by(archived)
                and event["event_at"] <= self.cutoff)


def bins(events, start, end, step):
    if not step:
        for stamp, group in groupby(events, lambda item: item[0]):
            yield stamp, stamp, group
        return
    start, end, step = map(_seconds, (start, end, step))
    count = int(_CLOCK.divide(_CLOCK.subtract(end, start), step).to_integral_value(rounding=ROUND_CEILING))
    if count > MAX_BINS:
        raise ValueError("时间网格过密，请缩小区间或增大步长")
    iterator = iter(events)
    current = next(iterator, None)

    def take(stop):
        nonlocal current
        while current is not None and _seconds(current[0]) < stop:
            yield current
            current = next(iterator, None)

    # 训练行标记桶起点。时效检查用未转回浮点的桶右边界，避免大时间戳相减丢精度。
    for i in range(count):
        left = _CLOCK.add(start, _CLOCK.multiply(i, step))
        stop = min(end, _CLOCK.add(left, step))
        if float(left) >= float(stop):
            raise ValueError("时间网格过密，请缩小区间或增大步长")
        yield float(left), stop, take(stop)
