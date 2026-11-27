from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class SimulatorSettings:
    host: str = "127.0.0.1"
    port: int = 8790
    data_dir: Path = ROOT / "runtime_data" / "kuyuan-simulator"
    archive_file: Path = ROOT / "docs" / "integrations" / "kuyuan-api" / "接口实测样例" / "2026-10-30" / "twin.json"
    refresh_hz: float = 1.0
    request_timeout: float = 8.0
    max_bytes: int = 8 * 1024 * 1024

    def validate(self) -> None:
        if self.host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("模拟器控制台只能监听回环地址")
        if not 1 <= self.port <= 65535:
            raise ValueError("端口必须在 1–65535 之间")
        if self.refresh_hz <= 0 or self.request_timeout <= 0 or self.max_bytes <= 0:
            raise ValueError("采样频率、超时和响应限制必须为正数")

