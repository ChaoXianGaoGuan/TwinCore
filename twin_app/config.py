"""单机默认离线运行，显式开启只读酷原采集。"""

import math
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    db: str = "runtime_data/twin_app/phase1.sqlite3"
    enabled: bool = False
    url: str = "http://127.0.0.1:8790"
    token: str = field(default="simulator-read-token", repr=False)
    interval: float = 2
    refresh: float = 30
    disk_thresholds: tuple[float, float, float] = (1, 5, 20)

    def __post_init__(self):
        """检查磁盘阈值是否按严重、警告、提醒的顺序递增。"""
        limits = self.disk_thresholds
        if (len(limits) != 3 or not all(math.isfinite(v) for v in limits)
                or not 0 < limits[0] < limits[1] < limits[2]):
            raise ValueError("TWIN_DISK_THRESHOLDS_GIB 需要三个递增的正数，例如 1,5,20")

    @classmethod
    def from_env(cls):
        """从环境变量读取启动参数，未显式启用时保持离线运行。"""
        return cls(
            disk_thresholds=tuple(
                float(v) for v in os.getenv("TWIN_DISK_THRESHOLDS_GIB", "1,5,20").split(",")
            ),
            db=os.getenv("TWIN_DB_PATH", cls.db),
            enabled=os.getenv("TWIN_ENABLE_KUYUAN", "0").lower() in {"true", "1"},
            url=os.getenv("TWIN_UPSTREAM_URL", cls.url),
            token=os.getenv("TWIN_UPSTREAM_TOKEN", cls.token),
        )
