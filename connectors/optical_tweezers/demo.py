"""演示连接器。只向启动器提供的隔离工作台提交标准 HTTP 请求，绝不接触运行库。"""

import asyncio
from concurrent.futures import TimeoutError
from math import isclose
import time

from .algorithms import definitions
from .catalog import SOURCE, catalog
from .flows import flows
from .rig import SCENES


class Demo:
    def __init__(self, rpc, port):
        self.rpc, self.port = rpc, port
        self.lock = asyncio.Lock()
        self.session_id = None
        self.latest = None
        self.last_archived = None
        self.training_example = None

    async def _api(self, path, data=None, *, method=None):
        response = await self.client.request(method or ("GET" if data is None else "POST"),
                                             "/api/" + path, json=data)
        if not response.is_success:
            raise ValueError(f"工作台 {path} 拒绝请求（{response.status_code}）: {response.text[:300]}")
        return response.json()

    async def _active(self):
        session = await self._api(f"sessions/{self.session_id}")
        return session["status"] == "active"

    async def status(self):
        async with self.lock:
            status = await asyncio.to_thread(self.rpc, "status")
            return dict(status, active=await self._active(), presets=SCENES, latest_capture_id=self.last_archived,
                        training_example=self.training_example)

    async def _archive(self, capture):
        self.latest = None
        result = await self._api("captures", capture)
        self.last_archived = result["capture_id"]
        if capture["kind"] == "fast_loop" and result["context"]["valid"]:
            self.latest = result["capture_id"]
        return result

    async def _record(self, kind, advance_s=0, noise=True):
        frame = await asyncio.to_thread(self.rpc, "capture", kind=kind, advance_s=advance_s, noise=noise)
        return await self._archive(frame)

    async def collect(self, kind, advance_s=0):
        async with self.lock:
            if not await self._active():
                raise ValueError("演示会话已关闭，请创建新会话")
            return await self._record(kind, advance_s)

    async def _start(self, preset):
        if preset not in SCENES:
            raise ValueError("光镊演示没有该预设")
        if self.session_id and await self._active():
            await self._api(f"sessions/{self.session_id}/close", dict(ended_at=time.time()))
        self.latest = None
        self.last_archived = None
        session = await asyncio.to_thread(self.rpc, "start", preset=preset)
        await self._api("sessions", session)
        self.session_id = session["session_id"]

    async def new_session(self, preset):
        async with self.lock:
            await self._start(preset)
            return await self._record("fast_loop")

    async def initialize(self, client):
        self.client = client
        self.loop = asyncio.get_running_loop()
        await self._api("model/batch", catalog(await self._api("tree")))
        template = await self._api("schema")
        await self._api("schema", dict(template, name="光镊阵列 · 仿真"), method="PUT")
        # 相同种子、相同虚拟时刻、无相机噪声。两次采集的物理时钟与本机 UTC 各自记录。
        for preset in ("ideal_clean", "rear_lens_false_fault", "coma_4f_cancel_trap"):
            await self._start(preset)
            await self._record("fast_loop", 79.95, noise=False)
            await self._record("fluorescence")
            await self._record("ramsey")
        await self._start("thermal_slow_drift")
        for _ in range(4):
            await self._record("fast_loop", 15.95)
        await self._record("fluorescence")
        await self._record("fast_loop", 11.95)
        await self._api(f"sources/{SOURCE}/status", {"error": None}, method="PUT")

    async def _publish_and_run(self, flow, options, *, enable=False):
        route = "pipelines/" + flow["id"]
        draft = await self._api(route, flow, method="PUT")
        await self._api(route + "/publish", dict(version=draft["version"]))
        if enable:
            await self._api(route + "/enabled", dict(enabled=True, version=draft["version"]))
        run = await self._api(route + "/runs", options)
        deadline = time.monotonic() + 30
        while run["status"] in ("queued", "running") and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
            run = await self._api("runs/" + run["id"])
        if run["status"] != "succeeded":
            raise RuntimeError(f"演示流程 {flow['name']} 初始化失败，{run.get('error') or run['status']}")
        return run

    async def install_flows(self, train=None):
        for algorithm in definitions(self.port):
            await self._api("algorithms", algorithm)
        dataset_id = None
        latest = dict(mode="live", session_id=self.session_id, capture_id=self.latest)
        for flow in flows():
            triggered = flow.get("trigger", {}).get("kind") == "capture"
            options = latest if triggered else dict(mode="history", session_id=self.session_id, missing="drop")
            run = await self._publish_and_run(flow, options, enable=triggered)
            if run.get("dataset_id"):
                dataset_id = run["dataset_id"]
        if train:
            await self._training_exchange(train, dataset_id, latest)

    async def _training_exchange(self, train, dataset_id, latest):
        """只走公开数据集与算法接口，复用训练特征后用留出帧对照，永不向这条图加操作节点。"""
        response = await self.client.get(f"/api/datasets/{dataset_id}/download?format=zip")
        result = await asyncio.to_thread(train, response.raise_for_status().content)
        check = result["check"]
        if check["dataset_id"] != dataset_id:
            raise RuntimeError("外部训练结果与本次数据集不一致")
        model = await self._api("algorithms", result["registration"])
        draft = await self._api(f"datasets/{dataset_id}/derive", dict(model_id=model["id"], version=model["version"]))
        graph = draft["pipeline"]
        if draft["warnings"] or any(n["op"] not in ("signal", "convert", "model") for n in graph["nodes"]):
            raise RuntimeError("示例模型的特征变换已变化，请手动检查")
        graph.update(id="optical_estimate", name="光镊 · 外部网络估计",
                     description="复用训练集中的 PD、主镜温度和功率倍率，估计平均相对阱深。只读推理，无设备操作。")
        run = await self._publish_and_run(graph, latest)
        stamp, estimate = run["rows"][0]
        if stamp != check["held_out_timestamp"] or not isclose(estimate, check["estimated"], rel_tol=1e-12):
            raise RuntimeError("平台推理与外部留出帧结果不一致，请核对特征和模型版本")
        capture = await self._api("captures/" + latest["capture_id"])
        self.training_example = dict(check, model_id=model["id"], version=model["version"], pipeline_id=graph["id"],
                                     run_id=run["id"], capture_id=latest["capture_id"], online_estimate=estimate,
                                     image=capture["samples"]["ot_ccd"]["value"])

    async def _apply(self, operation, parameters, request_id, context):
        async with self.lock:
            if (not self.latest or context.get("capture_id") != self.latest
                    or context.get("session_id") != self.session_id or not await self._active()):
                raise ValueError("操作需要当前活动会话中最新的快环采集，请重新采集")
            result = await asyncio.to_thread(self.rpc, "apply", operation=operation, parameters=parameters,
                                             request_id=request_id, context=context)
            if "capture" in result:
                # 成功调节后的回读是另一条观测。禁止再次命中 fast_loop 触发器。
                try:
                    await self._archive(result["capture"])
                except Exception as exc:
                    raise RuntimeError("虚拟设备已响应但复测归档失败，禁止重复执行") from exc
            return result["result"]

    def simulate(self, operation, parameters, request_id, context):
        """由工作台独立执行线程调用。拒绝记录和未知结果分别处理。"""
        pending = asyncio.run_coroutine_threadsafe(self._apply(operation, parameters, request_id, context), self.loop)
        try:
            return pending.result(timeout=20)
        except ValueError as exc:
            return dict(applied=False, readback={}, verification={}, reason=str(exc))
        except TimeoutError:
            pending.cancel()
            raise RuntimeError("操作超时，结果未知，请检查仿真台") from None
