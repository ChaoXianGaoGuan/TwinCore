"""停机核对 TwinCore 归档和训练文件。只读现有数据库，不迁移、不写入、不删除。"""

import argparse
import json
import re
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from zipfile import BadZipFile, ZipFile


def _digest(stream):
    digest = sha256()
    while data := stream.read(1024 * 1024):
        digest.update(data)
    return digest.hexdigest()


def _file(path, size=None):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path.name} 缺失或为符号链接")
    if size is not None and path.stat().st_size != size:
        raise ValueError(f"{path.name} 文件长度不符")
    return path


def _dataset(root, key, summary, detail):
    if not re.fullmatch(r"ds_[0-9a-f]{32}", key):
        raise ValueError("数据集标识无效")
    meta, manifest = json.loads(summary), json.loads(detail)["manifest"]
    if key != meta["id"] or key != manifest["dataset_id"]:
        raise ValueError("数据库内的数据集标识不一致")
    files = manifest["files"]
    with _file(root / f"{key}.csv").open("rb") as raw:
        if _digest(raw) != files["data.csv"]:
            raise ValueError("独立 CSV 校验失败")
    with ZipFile(_file(root / f"{key}.zip", meta["size_bytes"])) as bundle:
        names = set(bundle.namelist())
        if len(names) != len(bundle.infolist()) or not {"data.csv", "lineage.jsonl"} <= files.keys():
            raise ValueError("数据集清单缺项或包含重名成员")
        # 只读压缩包，不向磁盘解压。清单大小应受数据库中同一份详情限制。
        if bundle.getinfo("manifest.json").file_size > len(detail.encode("utf-8")):
            raise ValueError("ZIP 清单大小异常")
        if json.loads(bundle.read("manifest.json")) != manifest:
            raise ValueError("ZIP 清单与数据库不一致")
        expected = dict(files)
        arrays = names - files.keys() - {"manifest.json"}
        for name in arrays:
            match = re.fullmatch(r"arrays/([a-f0-9]{64})\.npy", name)
            if not match:
                raise ValueError("ZIP 中存在未声明的文件")
            expected[name] = match[1]
        if "array_count" in manifest or "array_index_sha256" in manifest:
            listing = "".join(name + "\n" for name in sorted(arrays)).encode("ascii")
            if len(arrays) != manifest["array_count"] or sha256(listing).hexdigest() != manifest["array_index_sha256"]:
                raise ValueError("ZIP 数组文件列表与清单不一致")
        elif bool(arrays) != meta.get("has_arrays", bool(arrays)):
            raise ValueError("ZIP 数组文件与数据集记录不符")
        for name, digest in expected.items():
            with bundle.open(name) as stream:
                if _digest(stream) != digest:
                    raise ValueError(f"ZIP 成员 {name} 校验失败")


def inspect_archive(database: Path):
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
        for number, uid, size in db.execute("SELECT object_no,resource_id,nbytes FROM observation_resources"):
            if not isinstance(number, int) or number < 1:
                issues.append("资源序号无效")
                continue
            name = f"{number}.bin"
            known.add(name)
            try:
                with _file(objects / name, size).open("rb") as raw:
                    if _digest(raw) != uid:
                        raise ValueError(f"{name} 内容校验失败")
            except (OSError, ValueError) as exc:
                issues.append(f"资源 {uid}，{exc}")
        if "flow_datasets" in tables:
            for key, summary, detail in db.execute("SELECT id,summary,detail FROM flow_datasets"):
                exports.add(key)
                try:
                    _dataset(datasets, key, summary, detail)
                except (OSError, ValueError, KeyError, TypeError, BadZipFile, RuntimeError) as exc:
                    issues.append(f"数据集 {key}，{exc}")
    if objects.is_dir():
        for file in objects.iterdir():
            if file.name not in known and file.suffix in {".bin", ".part"}:
                issues.append(f"未登记的资源或暂存文件 {file.name}")
    if datasets.is_dir():
        for file in datasets.iterdir():
            if file.name.startswith("build-") or (file.suffix in {".csv", ".zip"} and file.stem not in exports):
                issues.append(f"未登记的数据集或暂存目录 {file.name}")
    return len(known), len(exports), issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="已停机数据库的路径，需同目录备有 .objects 与 .datasets")
    args = parser.parse_args()
    try:
        objects, datasets, issues = inspect_archive(args.database)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(f"已核对 {objects} 项资源、{datasets} 份数据集，发现 {len(issues)} 项异常。")
    for problem in issues:
        print(problem)
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
