"""按需查看工作台文件量。只读已知目录，采集期间的结果是最近一次扫描的近似值。"""

import os
import time
from pathlib import Path


def footprint(database, *, budget_s=3.0):
    if str(database) == ":memory:":
        return None
    path = Path(database).absolute()
    deadline = time.monotonic() + budget_s
    totals = dict(database_bytes=0, objects_bytes=0, datasets_bytes=0, staging_bytes=0, partial=False)

    def measure(directory, category):
        if directory.is_symlink() or directory.is_junction():
            totals["partial"] = True
            return
        if not directory.is_dir():
            return
        with os.scandir(directory) as entries:
            for file in entries:
                # 文件系统扫描有独立预算，不占服务写锁，不跟随重解析点。
                if time.monotonic() >= deadline:
                    totals["partial"] = True
                    return
                try:
                    if file.is_symlink() or file.is_junction():
                        totals["partial"] = True
                    elif file.is_file(follow_symlinks=False):
                        bucket = "staging_bytes" if file.name.endswith(".part") else category
                        totals[bucket] += file.stat(follow_symlinks=False).st_size
                    elif category == "datasets_bytes" and file.name.startswith("build-"):
                        measure(Path(file.path), "staging_bytes")
                except FileNotFoundError:
                    # 暂存文件可能已完成原子发布。
                    totals["partial"] = True

    try:
        totals["database_bytes"] = path.stat().st_size
        measure(Path(f"{path}.objects"), "objects_bytes")
        measure(Path(f"{path}.datasets"), "datasets_bytes")
    except OSError:
        totals["partial"] = True
    return totals
