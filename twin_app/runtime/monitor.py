"""监测数据库所在卷。探测失败也要能从内存中读取监控状态。"""

import asyncio
import shutil
import time
from pathlib import Path


class StorageMonitor:
    def __init__(self, db: str, thresholds: tuple[float, float, float]):
        """确定数据库路径和分级阈值，内存库无需检查磁盘。"""
        self.path = None if db == ":memory:" else Path(db).absolute()
        self.thresholds = thresholds

    def measure(self):
        """读取主库大小和所在分区的剩余空间，探测失败时返回 unknown。"""
        result = dict(checked_at=time.time(), thresholds_gib=self.thresholds)
        if self.path is None:
            return dict(result, level="memory")
        try:
            usage = shutil.disk_usage(self.path.parent)
            size = self.path.stat().st_size
        except OSError as exc:
            return dict(result, level="unknown", error=type(exc).__name__)
        level = "normal"
        for limit, label in zip(self.thresholds, ("critical", "warning", "notice")):
            if usage.free < limit * 1024**3:
                level = label
                break
        return dict(result, level=level, total_bytes=usage.total,
                    free_bytes=usage.free, database_bytes=size)

    async def run(self, publish, stop: asyncio.Event):
        """等待本轮发布完成后再退出，避免后台线程在数据库关闭后继续写入。"""
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=15)
            except TimeoutError:
                status = await asyncio.to_thread(self.measure)
                await asyncio.to_thread(publish, status)


class SourceMonitor:
    """只检查来源期限，不访问上游，也不改变测点的原始观测。"""

    async def run(self, check, stop: asyncio.Event):
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=2)
            except TimeoutError:
                await asyncio.to_thread(check)
