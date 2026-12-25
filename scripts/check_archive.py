"""停机核对 TwinCore 归档和训练文件。只读现有数据库，不迁移、不写入、不删除。"""

import argparse
import json
import lzma
import re
import sqlite3
import zlib
from collections.abc import Callable
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from zipfile import BadZipFile, ZipFile


class _Mismatch(ValueError):
    """仅携带本工具生成的诊断，外部异常可能包括整段业务原文。"""


def _digest(stream):
    digest = sha256()
    while data := stream.read(1024 * 1024):
        digest.update(data)
    return digest.hexdigest()


def _file(path, size=None):
    if path.is_symlink() or not path.is_file():
        raise _Mismatch(f"{path.name} 缺失或为符号链接")
    if size is not None and path.stat().st_size != size:
        raise _Mismatch(f"{path.name} 文件长度不符")
    return path


def _dataset(root, key, summary, detail, trace):
    meta, manifest = json.loads(summary), json.loads(detail)["manifest"]
    if key != meta["id"] or key != manifest["dataset_id"]:
        raise _Mismatch("数据库内的数据集标识不一致")
    files = manifest["files"]
    with _file(root / f"{key}.csv").open("rb") as raw:
        if _digest(raw) != files["data.csv"]:
            raise _Mismatch("独立 CSV 校验失败")
    with ZipFile(_file(root / f"{key}.zip", meta["size_bytes"])) as bundle:
        names = set(bundle.namelist())
        if len(names) != len(bundle.infolist()) or not {"data.csv", "lineage.jsonl"} <= files.keys():
            raise _Mismatch("数据集清单缺项或包含重名成员")
        # 只读压缩包，不向磁盘解压。清单大小应受数据库中同一份详情限制。
        if bundle.getinfo("manifest.json").file_size > len(detail.encode("utf-8")):
            raise _Mismatch("ZIP 清单大小异常")
        if json.loads(bundle.read("manifest.json")) != manifest:
            raise _Mismatch("ZIP 清单与数据库不一致")
        expected = dict(files)
        arrays = names - files.keys() - {"manifest.json"}
        for name in arrays:
            match = re.fullmatch(r"arrays/([a-f0-9]{64})\.npy", name)
            if not match:
                raise _Mismatch("ZIP 中存在未声明的文件")
            expected[name] = match[1]
        if "array_count" in manifest or "array_index_sha256" in manifest:
            listing = "".join(name + "\n" for name in sorted(arrays)).encode("ascii")
            if len(arrays) != manifest["array_count"] or sha256(listing).hexdigest() != manifest["array_index_sha256"]:
                raise _Mismatch("ZIP 数组文件列表与清单不一致")
        elif bool(arrays) != meta.get("has_arrays", bool(arrays)):
            raise _Mismatch("ZIP 数组文件与数据集记录不符")
        for name, digest in expected.items():
            with bundle.open(name) as stream:
                if _digest(stream) != digest:
                    raise _Mismatch("ZIP 成员内容校验失败")
        if trace is not None:
            try:
                trace.dataset(key, bundle)
            except (KeyError, AttributeError, TypeError, ValueError, RecursionError):
                raise _Mismatch("训练包中的引用格式无法核对，资源追溯不完整") from None


def _datasets(db, root, issues, trace):
    exports = set()
    for row, key, summary, detail in db.execute("SELECT rowid,id,summary,detail FROM flow_datasets"):
        exports.add(key)
        if not isinstance(key, str) or not re.fullmatch(r"ds_[0-9a-f]{32}", key):
            issues.append(f"数据集标识无效（flow_datasets.rowid={row}）")
            continue
        try:
            _dataset(root, key, summary, detail, trace)
        except _Mismatch as exc:
            issues.append(f"数据集 {key}，{exc}")
        except (BadZipFile, zlib.error, lzma.LZMAError, EOFError):
            issues.append(f"数据集 {key}，ZIP 损坏或压缩内容无法读取")
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, OverflowError):
            issues.append(f"数据集 {key}，文件或清单无法解析")
    return exports


def _check_identities(db):
    # 默认文件核验保持仅依赖标准库。扩展核验与写入路径共用对布尔、数组和时间的判断。
    try:
        from twin_app.domain.signals import LatestValue
    except ImportError:
        raise ValueError("请在仓库根目录用项目虚拟环境运行 python -m scripts.check_archive") from None

    # 从完整批次出发，按普通历史的 by_identity 索引查交集，不将两张历史表装入内存。
    pairs = db.execute("""
        SELECT s.seq, m.rowid, s.body, m.body
        FROM capture_samples AS m CROSS JOIN samples AS s
          ON m.node=s.node
         AND json_extract(m.body,'$.source_id')=json_extract(s.body,'$.source_id')
         AND json_extract(m.body,'$.observation_id')=json_extract(s.body,'$.observation_id')
        WHERE json_extract(m.body,'$.quality')='good'
          AND json_extract(s.body,'$.quality')='good'
          AND json_extract(s.body,'$.observation_id') IS NOT NULL
    """)
    issues = []
    checked = failures = 0
    for seq, row, sample, member in pairs:
        if not isinstance(seq, int) or not isinstance(row, int):
            raise ValueError("历史表缺少可定位记录的整数序号")
        checked += 1
        try:
            ordinary = LatestValue.model_validate_json(sample)
            archived = LatestValue.model_validate_json(member)
            if ordinary.same_measurement(archived):
                continue
            reason = "同一观测的读数或源测量时间冲突"
        except ValueError:
            # 校验异常可能回显业务文本。只报告这份停机副本中的整数位置。
            reason = "同一观测的记录格式无法核对"
        failures += 1
        if len(issues) < 20:
            issues.append(f"{reason}（samples.seq={seq}，capture_samples.rowid={row}）")
    if failures > len(issues):
        issues.append(f"另有 {failures - len(issues)} 对异常未列出")
    return checked, failures, issues


def inspect_archive(database: Path, *, check_identities=False, trace=None, report: Callable[[str], None] | None = None):
    database = _file(database).resolve()
    for suffix in ("-journal", "-wal", "-shm"):
        if Path(str(database) + suffix).exists():
            raise ValueError("检测到 SQLite 日志或共享内存，请停机并核实数据库状态后检查")
    objects, datasets = Path(f"{database}.objects"), Path(f"{database}.datasets")
    if objects.is_symlink() or datasets.is_symlink():
        raise ValueError("不跟随归档目录符号链接")
    issues, known, exports = [], set(), set()
    # immutable 模式不创建 WAL 辅助文件，不提供在线一致性保证，只能用于停机副本。
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "observation_resources" not in tables:
            raise ValueError("所选文件没有 TwinCore 归档索引")
        if trace is not None:
            issues.extend(trace.database(db, tables))
        if check_identities:
            if not {"samples", "capture_samples"} <= tables:
                raise ValueError("缺少普通历史或批次成员表，无法核对观测身份")
            try:
                checked, failures, details = _check_identities(db)
            except sqlite3.Error:
                # SQLite 的文本解码错误也可能包含原始观测内容。
                raise ValueError("观测身份核对未完成，请核实历史表结构与记录格式") from None
            issues.extend(details)
            if report:
                report(f"普通历史与批次归档匹配 {checked} 对正常观测，发现 {failures} 对异常。")
        for number, uid, size in db.execute("SELECT object_no,resource_id,nbytes FROM observation_resources"):
            if not isinstance(number, int) or number < 1:
                issues.append("资源序号无效")
                continue
            name = f"{number}.bin"
            known.add(name)
            if not isinstance(uid, str) or not re.fullmatch(r"[0-9a-f]{64}", uid):
                issues.append(f"资源 {name}，内容标识无效")
                continue
            try:
                with _file(objects / name, size).open("rb") as raw:
                    if _digest(raw) != uid:
                        raise _Mismatch("内容校验失败")
            except _Mismatch as exc:
                issues.append(f"资源 {uid}，{exc}")
            except OSError:
                issues.append(f"资源 {uid}，{name} 无法读取")
        if "flow_datasets" in tables:
            exports = _datasets(db, datasets, issues, trace)
    if objects.is_dir():
        for file in objects.iterdir():
            if file.name not in known and file.suffix in {".bin", ".part"}:
                issues.append(f"未登记的资源或暂存文件 {file.name}")
    if datasets.is_dir():
        for file in datasets.iterdir():
            if file.name.startswith("build-") or (file.suffix in {".csv", ".zip"} and file.stem not in exports):
                issues.append(f"未登记的数据集或暂存目录 {file.name}")
    if trace is not None and report:
        for message in trace.describe(incomplete=bool(issues)):
            report(message)
    return len(known), len(exports), issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="已停机数据库的路径，需同目录备有 .objects 与 .datasets")
    parser.add_argument("--check-identities", action="store_true", help="同时核对普通历史与批次归档中同一正常观测的内容")
    parser.add_argument("--trace-resource", metavar="ID_OR_BIN", help="按资源 ID 或 1.bin 这样的文件名追溯引用")
    args = parser.parse_args()
    trace = None
    if args.trace_resource is not None:
        if __package__:
            from .archive_references import ResourceTrace
        else:
            from archive_references import ResourceTrace
        trace = ResourceTrace(args.trace_resource)
    try:
        objects, datasets, issues = inspect_archive(
            args.database, check_identities=args.check_identities, trace=trace, report=print)
    except sqlite3.Error:
        parser.error("数据库核对未完成，请检查停机副本中的表结构与文本编码")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    result = f"列出 {len(issues)} 条诊断" if args.check_identities else f"发现 {len(issues)} 项异常"
    print(f"已核对 {objects} 项资源、{datasets} 份数据集，{result}。")
    for problem in issues:
        print(problem)
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
