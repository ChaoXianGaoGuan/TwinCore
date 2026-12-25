"""每次用全新临时库、独立的光镊仿真台和算法进程运行完整工作台。"""

import argparse
import asyncio
from contextlib import ExitStack, asynccontextmanager, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
import webbrowser

from fastapi import FastAPI, HTTPException
import httpx
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

from connectors.algorithms.client import infer
from connectors.optical_tweezers.catalog import PARAMETERS
from connectors.optical_tweezers.demo import Demo
from connectors.optical_tweezers.worker import MissingSDK, algorithm_service, instrument, training_service
from twin_app.config import Settings
from twin_app.server import create_app


class Capture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["fast_loop", "fluorescence", "ramsey"] = "fast_loop"
    advance_s: float = Field(5, ge=0, le=20, strict=True)


class Session(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preset: str


def _wrap(workbench, demo, train=None):
    workbench.state.optical_demo = True

    @asynccontextmanager
    async def lifespan(_):
        # 直接调用本次演示应用的标准 API，不会误向占用同端口的已有服务写入。
        transport = httpx.ASGITransport(app=workbench)
        async with httpx.AsyncClient(transport=transport, base_url="http://demo.local", trust_env=False) as client:
            async with workbench.router.lifespan_context(workbench):
                await demo.initialize(client)
                await demo.install_flows(train)
                if demo.training_example:
                    check = demo.training_example
                    print(f"外部网络已拟合 {check['train_rows']} 行，留出帧离线与在线推理一致 "
                          f"{check['online_estimate']:.7f}。仅验证交接，未执行仿真操作。", flush=True)
                yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/api/optical-demo/status")
    async def status():
        return await demo.status()

    @app.post("/api/optical-demo/capture")
    async def capture(command: Capture):
        try:
            return await demo.collect(command.kind, command.advance_s)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/optical-demo/session")
    async def new_session(command: Session):
        try:
            return await demo.new_session(command.preset)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    app.mount("/", workbench)
    return app


@contextmanager
def demo_app(sdk_python=None, *, algorithm_port=None, with_training_example=False):
    with TemporaryDirectory(prefix="twincore-optical-") as directory:
        with instrument(sdk_python) as rpc, algorithm_service() as port, ExitStack() as extra:
            demo = Demo(rpc, port)
            # 训练示例需要显式启用额外的本机端口。普通演示不继承用户其他工作台的允许列表。
            allowed = (port,) if algorithm_port is None else (port, algorithm_port)
            train = None
            if with_training_example:
                service_port, train = extra.enter_context(training_service(sdk_python))
                allowed += (service_port,)
            settings = Settings(db=str(Path(directory) / "example.sqlite3"), algorithm_ports=allowed)
            workbench = create_app(settings, simulate=demo.simulate, infer=infer, operations=PARAMETERS)
            yield _wrap(workbench, demo, train)


class DemoServer(uvicorn.Server):
    """临时库就绪且绑定成功后才打开画布，避免端口冲突时把用户导向已有服务。"""

    def __init__(self, app, port, open_browser, with_training_example=False):
        super().__init__(uvicorn.Config(app, host="127.0.0.1", port=port))
        self.open_browser = open_browser
        self.with_training_example = with_training_example

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            url = f"http://127.0.0.1:{self.config.port}/#/pipelines"
            if not self.with_training_example:
                url += "?id=optical_control"
            print(f"光镊仿真工作台 {url}", flush=True)
            if self.open_browser:
                try:
                    if not await asyncio.to_thread(webbrowser.open, url):
                        print("请手动访问上方链接。", flush=True)
                except (webbrowser.Error, OSError):
                    print("浏览器未能自动打开，请手动访问上方链接。", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8012)
    parser.add_argument("--sdk-python", help="已安装 numpy、scipy 的 Python 完整路径")
    parser.add_argument("--algorithm-port", type=int, help="额外允许的一个本机推理端口，默认关闭")
    parser.add_argument("--with-training-example", action="store_true", help="独立进程训练网络并复用特征验证留出帧")
    parser.add_argument("--open-browser", action="store_true", help="启动成功后打开演示工作台")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口范围为 1 至 65535")
    if args.algorithm_port is not None and (not 1 <= args.algorithm_port <= 65535 or args.algorithm_port == args.port):
        parser.error("算法端口须在 1 至 65535 之间，且不能与工作台端口相同")
    if not (Path(__file__).resolve().parents[1] / "twin_app/web/studio/index.html").is_file():
        parser.error("请先执行 npm --prefix frontend run build")
    try:
        with demo_app(args.sdk_python, algorithm_port=args.algorithm_port,
                      with_training_example=args.with_training_example) as app:
            print("仅连接本次创建的虚拟台。退出会删除本次演示库和归档，请先下载需要保留的数据集。", flush=True)
            server = DemoServer(app, args.port, args.open_browser, args.with_training_example)
            server.run()
            if not server.started:
                raise SystemExit(3)
    except KeyboardInterrupt:
        pass
    except MissingSDK as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
