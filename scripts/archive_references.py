"""停机副本中的直接数组引用与同字节副本。不给出删除判断。"""

import json
import re
import sqlite3
from collections import Counter, defaultdict
from hashlib import file_digest

_LIMIT = 20
_MAX_LINE = 16 * 1024 * 1024
_OBSERVATIONS = {
    "samples": "seq",
    "capture_samples": "rowid,capture_id",
    "incident_samples": "id",
}
_LABELS = {
    "samples": "普通历史序号",
    "capture_samples": "批次成员行号与批次 ID",
    "incident_samples": "告警样本 ID",
    "inputs": "直接输入的运行",
    "warmup": "预热输入的运行",
    "evidence": "计算行证据中的运行",
    "published": "发布该内容的运行",
    "datasets": "直接引用的数据集",
    "lineage.jsonl": "表中数据行",
    "evidence.jsonl": "含丢弃行的计算依据",
    "copies": "裸字节相同的 NPY 成员",
}


def _uses(inputs, uid):
    # 只核对实际取样字段。上下文、端口名或注释里的同名字符串都不是来源证据。
    return any(ref.get("resource_id") == uid for group in inputs.values()
               for ref in group.get("observations", [group]))


def _run_uses(trace, uid):
    if _uses(trace.get("inputs", {}), uid):
        yield "inputs"
    if any(_uses(row, uid) for rows in trace.get("warmup", {}).values() for row in rows):
        yield "warmup"
    if any(_uses(row["inputs"], uid) for row in trace.get("evidence", [])):
        yield "evidence"
    for sample in trace.get("published", {}).values():
        value = sample.get("value")
        if isinstance(value, dict) and value.get("resource_id") == uid:
            yield "published"
            break


def _matching_rows(stream, uid):
    # 单行有大量聚合成员时不能无上限地把整份 JSONL 读入内存。
    number = 0
    while line := stream.readline(_MAX_LINE + 1):
        number += 1
        if len(line) > _MAX_LINE:
            raise ValueError("单行依据超过 16 MiB，资源追溯不完整")
        if _uses(json.loads(line)["inputs"], uid):
            yield number


def _same_bytes(stream, uid):
    # NPY 文件名摘要还包含头部。仅比较原始载荷，不反序列化数据或推断规格与用途。
    prefix = stream.read(10)
    if len(prefix) != 10 or prefix[:8] != b"\x93NUMPY\x01\x00":
        raise ValueError("无法核对非 NPY 1.0 成员")
    length = int.from_bytes(prefix[8:], "little")
    header = stream.read(length)
    if len(header) != length or not header.endswith(b"\n"):
        raise ValueError("NPY 头部不完整")
    return file_digest(stream, "sha256").hexdigest() == uid


class ResourceTrace:
    def __init__(self, target):
        self.target = target
        self.counts = Counter()
        self.examples = defaultdict(list)

    def _hit(self, group, location):
        self.counts[group] += 1
        if len(self.examples[group]) < _LIMIT:
            self.examples[group].append(str(location))

    def _lookup(self, db):
        select = "SELECT object_no,resource_id FROM observation_resources WHERE "
        if re.fullmatch(r"[0-9a-f]{64}", self.target):
            row = db.execute(select + "resource_id=?", (self.target,)).fetchone()
            if row is None:
                # 资源索引可能损坏。给出了内容 ID 时仍有机会找回残存的来源记录。
                return None, self.target
        elif re.fullmatch(r"[1-9][0-9]{0,18}\.bin", self.target) and int(self.target[:-4]) < 2**63:
            row = db.execute(select + "object_no=?", (int(self.target[:-4]),)).fetchone()
            if row is None:
                raise ValueError("索引没有此文件序号，无法确定资源身份")
        else:
            raise ValueError("请给出 64 位小写十六进制资源 ID，或形如 1.bin 的文件名")
        number, uid = row
        if not isinstance(uid, str) or not re.fullmatch(r"[0-9a-f]{64}", uid) or type(number) is not int or number < 1:
            raise ValueError("无法核对资源索引")
        return number, uid

    def database(self, db, tables):
        self.counts.clear()
        self.examples.clear()
        self.number, self.uid = self._lookup(db)
        issues = [] if self.number is not None else ["该内容没有资源索引，仅能查找残存引用"]
        missing = (_OBSERVATIONS.keys() | {"flow_runs", "flow_datasets"}) - tables
        if missing:
            issues.append("缺少引用表，未覆盖 " + "、".join(sorted(missing)))
        for table, columns in _OBSERVATIONS.items():
            if table in tables:
                try:
                    self._observations(db, table, columns)
                except (sqlite3.Error, ValueError, TypeError):
                    issues.append(f"无法完整核对 {table} 的资源引用")
        if "flow_runs" in tables:
            try:
                self._runs(db)
            except (sqlite3.Error, ValueError, KeyError, AttributeError, TypeError, RecursionError):
                issues.append("无法完整核对运行记录的资源引用")
        return issues

    def _observations(self, db, table, columns):
        sql = f"SELECT {columns} FROM {table} WHERE json_extract(body, '$.value.resource_id')=?"
        for position, *extra in db.execute(sql, (self.uid,)):
            if type(position) is not int:
                raise ValueError("缺少可定位的记录序号")
            if extra and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}", extra[0]):
                position = f"{position}（{extra[0]}）"
            self._hit(table, position)

    def _runs(self, db):
        for number, key, detail in db.execute("SELECT rowid,id,detail FROM flow_runs"):
            if not re.fullmatch(r"run_[a-f0-9]{32}", key):
                key = f"flow_runs.rowid={number}"
            for group in _run_uses(json.loads(detail).get("trace", {}), self.uid):
                self._hit(group, key)

    def dataset(self, key, bundle):
        """仅处理已核对文件清单和校验和的 ZIP，分别统计数据行与计算行。"""
        found = False
        for name in ("lineage.jsonl", "evidence.jsonl"):
            if name in bundle.namelist():
                with bundle.open(name) as stream:
                    for number in _matching_rows(stream, self.uid):
                        self._hit(name, f"{key}#{number}")
                        found = True
        if found:
            self._hit("datasets", key)
        for name in bundle.namelist():
            if re.fullmatch(r"arrays/[a-f0-9]{64}\.npy", name):
                with bundle.open(name) as stream:
                    if _same_bytes(stream, self.uid):
                        self._hit("copies", f"{key}/{name}")

    def describe(self, incomplete):
        name = f"{self.number}.bin" if self.number is not None else "未登记"
        yield f"资源 {self.uid}（{name}）。各类位置仅列前 {_LIMIT} 条，类别有重叠，不能相加。"
        for group, label in _LABELS.items():
            suffix = "，" + "、".join(self.examples[group]) if self.counts[group] else ""
            yield f"{label} {self.counts[group]}{suffix}"
        if incomplete:
            yield "核验有异常，上述数字仅代表已读到的位置，覆盖可能不完整。"
        yield "仅统计已留存的直接依据。无训练包的历史运行可能只留有预览范围的证据。"
        yield "同批不等于直接引用，同字节不代表同一测量。未查到引用不能作为删除依据。"
