"""单机默认离线运行，显式开启只读酷原采集。"""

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

    @classmethod
    def from_env(cls):
        return cls(
            db=os.getenv("TWIN_DB_PATH", cls.db),
            enabled=os.getenv("TWIN_ENABLE_KUYUAN", "0").lower() in {"true", "1"},
            url=os.getenv("TWIN_UPSTREAM_URL", cls.url),
            token=os.getenv("TWIN_UPSTREAM_TOKEN", cls.token),
        )
