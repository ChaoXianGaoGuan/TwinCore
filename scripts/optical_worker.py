"""仅由 optical_demo 以 -I -B 启动。算法和实验仪器各自拥有独立进程，父进程关闭管道后退出。"""

import json
from pathlib import Path
import sys
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]


def reply(**payload):
    print(json.dumps(payload, allow_nan=False, separators=(",", ":")), flush=True)


def instrument():
    sdk = ROOT / "docs/integrations/optical-tweezers/v1/光镊虚拟仿真机_满血交付包_v1"
    if not (sdk / "tweezer_sim_core/rig.py").is_file():
        raise FileNotFoundError(f"缺少光镊 v1 SDK，检查 {sdk}")
    sys.path.insert(0, str(sdk))
    from tweezer_sim_core import VirtualTweezerRig
    from connectors.optical_tweezers.rig import Simulator

    simulator = Simulator(VirtualTweezerRig)
    methods = {"start": simulator.start, "capture": simulator.capture, "status": simulator.status,
               "apply": simulator.apply}
    reply(data=True)
    for line in sys.stdin:
        try:
            message = json.loads(line)
            reply(data=methods[message["method"]](**message["arguments"]))
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            reply(error=str(exc))
        except RuntimeError as exc:
            reply(error=str(exc), uncertain=True)


def serve_until_eof(server, data):
    # 等监听线程完成再关闭套接字，避免停止演示时恰好仍在轮询端口。
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        reply(data=data)
        sys.stdin.read()
    finally:
        server.shutdown()
        thread.join()


def algorithms():
    from connectors.optical_tweezers.algorithms import make_server

    with make_server() as server:
        serve_until_eof(server, server.server_port)


def training():
    # 先在独立进程确认依赖并持有随机回环端口，后续只接受一次来自父进程的训练请求。
    import numpy  # noqa: F401
    from examples.optical_training.__main__ import make_server
    from examples.optical_training.training import train

    with make_server(0) as server:
        reply(data=server.server_port)
        line = sys.stdin.readline()
        if not line:
            return
        command = json.loads(line)
        if command["method"] != "train":
            reply(error="演示模型只接受一次训练请求")
            return
        try:
            bundle = Path(command["arguments"]["path"])
            output = bundle.parent / "model"
            check = train(bundle, output, server.server_port)
            server.model = json.loads((output / "model.json").read_text(encoding="utf-8"))
            registration = json.loads((output / "registration.json").read_text(encoding="utf-8"))
        except (OSError, KeyError, ValueError, TypeError, ArithmeticError) as exc:
            reply(error=f"外部示例训练失败，{exc}")
            return
        serve_until_eof(server, dict(check=check, registration=registration))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    if sys.argv[1:] in (["rig"], ["training"]):
        try:
            if sys.argv[1] == "rig":
                instrument()
            else:
                training()
        except (ImportError, FileNotFoundError) as exc:
            optional = isinstance(exc, ModuleNotFoundError) and exc.name in ("numpy", "scipy")
            reply(error=str(exc), missing_sdk=optional)
    elif sys.argv[1:] == ["algorithms"]:
        algorithms()
    else:
        sys.exit("请从 python -m scripts.optical_demo 启动")
