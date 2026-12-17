"""工作台只配置本地存储和磁盘监控。"""

import math
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    db: str = "runtime_data/twin_app/phase1.sqlite3"
    disk_thresholds: tuple[float, float, float] = (1, 5, 20)

    def __post_init__(self):
        """检查磁盘阈值是否按严重、警告、提醒的顺序递增。"""
        limits = self.disk_thresholds
        if (len(limits) != 3 or not all(math.isfinite(v) for v in limits)
                or not 0 < limits[0] < limits[1] < limits[2]):
            raise ValueError("TWIN_DISK_THRESHOLDS_GIB 需要三个递增的正数，例如 1,5,20")

    @classmethod
    def from_env(cls):
        """从环境变量读取数据库路径和磁盘提醒阈值。"""
        return cls(
            disk_thresholds=tuple(
                float(v) for v in os.getenv("TWIN_DISK_THRESHOLDS_GIB", "1,5,20").split(",")
            ),
            db=os.getenv("TWIN_DB_PATH", cls.db),
        )
