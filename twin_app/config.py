"""工作台配置。算法端口须显式列入允许列表，默认不发起网络调用。"""

import math
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    db: str = "runtime_data/twin_app/phase1.sqlite3"
    disk_thresholds: tuple[float, float, float] = (1, 5, 20)
    algorithm_ports: tuple[int, ...] = ()

    def __post_init__(self):
        """检查磁盘阈值是否按严重、警告、提醒的顺序递增。"""
        limits = self.disk_thresholds
        if any(type(port) is not int or not 1 <= port <= 65535 for port in self.algorithm_ports):
            raise ValueError("TWIN_ALGORITHM_PORTS 只支持本机端口 1 至 65535")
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
            algorithm_ports=tuple(int(v) for v in os.getenv("TWIN_ALGORITHM_PORTS", "").split(",") if v.strip()),
        )
