from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

from .app import create_app
from .config import SimulatorSettings


def main() -> None:
    parser = argparse.ArgumentParser(description="酷原兼容模拟器控制台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--data-dir", default="runtime_data/kuyuan-simulator")
    args = parser.parse_args()
    settings = SimulatorSettings(host=args.host, port=args.port, data_dir=Path(args.data_dir).resolve())
    settings.validate()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, workers=1, use_colors=False)


if __name__ == "__main__":
    main()
