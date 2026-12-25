"""不可变训练文件。逐行落地 CSV 和追溯记录，数组以无对象的小端 NPY 存入 ZIP。"""

import csv
import json
import os
import struct
import tempfile
import time
import zipfile
from hashlib import sha256
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4


def npy(spec, data):
    """NumPy v1.0 的简单数值数组格式，不接受 pickle 或用户提供的头部。"""
    descriptors = {"bool": "|b1", "uint8": "|u1", "uint16": "<u2", "int32": "<i4",
                   "float32": "<f4", "float64": "<f8"}
    meta = repr(dict(descr=descriptors[spec.dtype], fortran_order=False, shape=tuple(spec.shape)))
    header = (meta + " " * (-(len(meta) + 11) % 64) + "\n").encode("ascii")
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header + data


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class DatasetFiles:
    def __init__(self, db_path):
        self._temp = tempfile.TemporaryDirectory(prefix="twin-datasets-") if str(db_path) == ":memory:" else None
        self.root = Path(self._temp.name if self._temp else f"{db_path}.datasets").resolve()

    def close(self):
        if self._temp:
            self._temp.cleanup()

    def download(self, key, fmt):
        # 只有已在数据库中找到对应记录的服务端标识才会进入此方法。
        path = self.root / f"{key}.{fmt}"
        if not path.is_file():
            raise ValueError("已归档的数据集文件缺失，请检查存储或恢复备份")
        return path

    @contextmanager
    def stage(self, enabled):
        if not enabled:
            yield None
            return
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.root, prefix="build-") as folder:
            writer = DatasetWriter(Path(folder), self.root)
            try:
                with writer.stack:
                    writer.open()
                    yield writer
            except BaseException:
                # 发布目录中只撤回本次新建的文件。其他会话、其他数据集不参与清理。
                for path in writer.created:
                    path.unlink(missing_ok=True)
                raise


class DatasetWriter:
    def __init__(self, path, root):
        self.path, self.root = path, root
        self.key = "ds_" + uuid4().hex
        self.stack = ExitStack()
        self.created = []
        self.arrays = set()

    def open(self):
        self.csv = self.stack.enter_context((self.path / "data.csv").open("w", encoding="utf-8-sig", newline=""))
        self.lines = self.stack.enter_context((self.path / "lineage.jsonl").open("w", encoding="utf-8"))
        self.writer = csv.writer(self.csv)
        self.zip = self.stack.enter_context(zipfile.ZipFile(self.path / "bundle.zip", mode="x"))

    def write(self, stamp, fields, specs, refs, windows):
        row = [stamp]
        escaped = []
        for name, value in fields.items():
            if isinstance(value, bytes):
                buf = npy(specs[name], value)
                filename = f"arrays/{sha256(buf).hexdigest()}.npy"
                if filename not in self.arrays:
                    self.zip.writestr(filename, buf)
                    self.arrays.add(filename)
                value = filename
            elif isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "'")):
                # 避免表格软件把目录文本解释成公式。标记被转义的列，训练程序可无损还原。
                escaped.append(name)
                value = "'" + value
            row.append(value)
        self.writer.writerow(row)
        self.lines.write(_json(dict(timestamp=stamp, inputs=refs, windows=windows, escaped=escaped,
                                    missing=[k for k, v in fields.items() if v is None])) + "\n")
        return row

    def publish(self, plan, summary, detail, specs, check):
        for f in (self.csv, self.lines):
            f.flush()
            os.fsync(f.fileno())
            f.close()
        inputs = plan.dataset.inputs
        columns = detail["columns"][1:]
        manifest = dict(
            schema_version=1, dataset_id=self.key, run_id=summary["id"], pipeline=plan.flow.model_dump(mode="json"),
            features=[k for k in columns if inputs[k].node not in plan.labels],
            labels=[k for k in columns if inputs[k].node in plan.labels],
            field_specs={name: spec.model_dump(mode="json") for name, spec in specs.items()},
            options=detail["options"], columns=detail["columns"], row_count=summary["row_count"],
            quality=detail["quality"], trace=detail["trace"], time_unit="UTC Unix seconds",
            timestamp_role="bucket_start" if detail["options"]["step_s"] else "event_time",
            lineage="lineage.jsonl 按 CSV 行记录观测依据、窗口范围、缺失与转义列",
            array_format="NPY 1.0, little endian, C order",
            array_count=len(self.arrays),
            array_index_sha256=sha256("".join(name + "\n" for name in sorted(self.arrays)).encode("ascii")).hexdigest(),
            csv_escape="lineage.jsonl 的 escaped 列表标记加前导单引号的字符串列",
        )
        manifest["files"] = {}
        for name in ("data.csv", "lineage.jsonl"):
            digest = sha256()
            with (self.path / name).open("rb") as src, self.zip.open(name, "w", force_zip64=True) as dest:
                while block := src.read(1024 * 1024):
                    check()
                    digest.update(block)
                    dest.write(block)
            manifest["files"][name] = digest.hexdigest()
        self.zip.writestr("manifest.json", _json(manifest).encode("utf-8"))
        self.zip.close()
        with (self.path / "bundle.zip").open("r+b") as archive:
            os.fsync(archive.fileno())
        for src, ext in (("data.csv", "csv"), ("bundle.zip", "zip")):
            target = self.root / f"{self.key}.{ext}"
            os.replace(self.path / src, target)
            self.created.append(target)
        meta = dict(id=self.key, name=plan.params[plan.dataset.id].name, run_id=summary["id"],
                    pipeline_id=plan.flow.id, version=plan.flow.version, created_at=time.time(),
                    row_count=summary["row_count"], columns=detail["columns"],
                    has_arrays=bool(self.arrays), size_bytes=self.created[1].stat().st_size)
        return meta, dict(manifest=manifest, rows=detail["rows"], quality=detail["quality"])
