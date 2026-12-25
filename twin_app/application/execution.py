"""单机执行器。实时与历史各有一条有界队列，订阅分发不做计算或网络调用。"""

import json
import logging
import threading
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor
from uuid import uuid4

from ..domain.core import Conflict, Missing
from ..domain.pipeline import Options
from .calculation import evaluate
from .datasets import DatasetFiles
from .inference import Inference

log = logging.getLogger(__name__)


def _run(flow, options, trigger):
    summary = dict(id="run_" + uuid4().hex, pipeline_id=flow.id, pipeline_name=flow.name,
                   version=flow.version, mode=options.mode, trigger=trigger, status="queued",
                   created_at=time.time(), started_at=None, finished_at=None, row_count=0,
                   dataset_id=None, error="")
    detail = dict(options=options.model_dump(mode="json"), trace={}, columns=[], rows=[],
                  quality={}, outputs={}, logs=[])
    return summary, detail


class Execution:
    def __init__(self, service, reads, settings, infer=None, simulate=None):
        self.service, self.reads, self.simulate = service, reads, simulate
        self.inference = Inference(service, reads.archive, settings.algorithm_ports, infer)
        self.files = DatasetFiles(settings.db)
        self._guard = threading.RLock()
        self._stop = threading.Event()
        self._jobs = {}
        self._triggers = {}
        self._pools = {live: ThreadPoolExecutor(1, thread_name_prefix="flow-live" if live else "flow-history")
                       for live in (True, False)}
        self._clock = threading.Thread(target=self._schedule, name="flow-scheduler", daemon=True)
        self._clock.start()

    def close(self):
        self._stop.set()
        self._clock.join()
        for pool in self._pools.values():
            pool.shutdown(wait=True)
        self.files.close()

    def preview(self, draft, options):
        deadline = time.monotonic() + 30

        def check():
            if self._stop.is_set() or time.monotonic() > deadline:
                raise ValueError("试运行已超过 30 秒或服务正在关闭，请缩小输入范围或提交后台运行")

        plan = self.service.validate_flow(draft)
        summary, detail = _run(draft, options, "manual")
        summary["started_at"] = time.time()
        _, _, action = evaluate(plan, options, summary, detail, snapshot=self.service.snapshot(),
                                reads=self.reads, inference=self.inference, writer=None, simulate=False,
                                preview=True, check=check)
        return dict(summary | detail, status="succeeded", finished_at=time.time(), actions=[action] if action else [])

    def submit(self, key, options, *, trigger="manual"):
        with self._guard:
            if self._stop.is_set() or len(self._jobs) >= 48:
                raise Conflict("运行队列已满或正在关闭")
            plan = self.service.plan_for(key, options.version, scheduled=trigger != "manual")
            if options.mode == "live" and plan.dataset:
                raise ValueError("请选择历史区间或会话生成训练集")
            summary, detail = _run(plan.flow, options, trigger)
            submitted = summary.copy()
            self.service.create_run(summary, detail)
            job = summary["id"]
            self._jobs[job] = (key, threading.Event())
            self._pools[options.mode == "live"].submit(self._execute, plan, options, summary, detail)
            return submitted

    def cancel(self, key):
        with self._guard:
            if key not in self._jobs or self._jobs[key][1] is None:
                raise Conflict("该任务已结束或已进入结果发布阶段")
            self._jobs[key][1].set()
        return self.service.run(key)

    def _execute(self, plan, options, summary, detail):
        job = summary["id"]
        cancel = self._jobs[job][1]

        def check():
            if cancel.is_set() or self._stop.is_set():
                raise CancelledError()

        try:
            check()
            scheduled = summary["trigger"] != "manual"
            summary.update(status="running", started_at=time.time())
            self.service.store_run(summary, detail)
            plan = self.service.plan_for(plan.flow.id, plan.flow.version, scheduled=scheduled)
            with self.files.stage(plan.dataset and options.mode == "history") as writer:
                batch, dataset, action = evaluate(
                    plan, options, summary, detail, snapshot=self.service.snapshot(), reads=self.reads,
                    inference=self.inference, writer=writer, simulate=self.simulate is not None,
                    preview=False, check=check,
                )
                with self._guard:
                    check()
                    self._jobs[job] = (plan.flow.id, None)
                summary.update(status="succeeded", finished_at=time.time())
                if batch or action:
                    self.service.publish_computations(plan, batch, summary, detail, action=action)
                else:
                    self.service.store_run(summary, detail, dataset=dataset)
            if action and action["mode"] == "automatic" and action["status"] == "pending":
                try:
                    self.resolve_action(action["id"], True)
                except Exception:
                    # 已提交的运行不可覆盖。设备执行记录独立，未知结果不重试。
                    log.exception("模拟操作未完成 %s", action["id"])
        except Exception as exc:
            if detail["trace"].pop("published", None):
                detail["logs"].pop()
            if isinstance(exc, CancelledError):
                summary.update(status="cancelled", error="任务已取消")
            elif isinstance(exc, (ValueError, Missing)):
                summary.update(status="failed", error=str(exc)[:1000])
            else:
                log.exception("管道执行异常 %s", job)
                summary.update(status="failed", error="运行异常，请检查存储、算法服务及运行日志")
            summary.update(dataset_id=None, finished_at=time.time())
            try:
                self.service.store_run(summary, detail)
            except Exception:
                log.exception("运行记录写入失败 %s", job)
        finally:
            with self._guard:
                self._jobs.pop(job, None)

    def resolve_action(self, key, approve):
        if self.simulate is None or self._stop.is_set():
            raise Conflict("当前工作台没有可用的隔离仿真执行器")
        item = self.service.claim_action(key, approve=approve)
        if not approve:
            return item
        try:
            reply = self.simulate(item["operation"], item["parameters"], key, item["context"])
            if not isinstance(reply, dict) or type(reply.get("applied")) is not bool:
                raise ValueError("响应格式错误")
            if reply["applied"] and (not reply.get("readback")
                                     or reply.get("verification", {}).get("readback_matches") is not True):
                raise ValueError("缺少匹配的回读")
            json.dumps(reply, allow_nan=False)
            item.update(status="applied" if reply["applied"] else "failed",
                        error=reply.get("reason", ""), result=reply)
        except Exception:
            log.exception("模拟操作回执未知 %s", key)
            item.update(status="unknown", error="未收到可靠回执，请核对模拟器状态，禁止重发")
        return self.service.finish_action(item)

    def enable(self, key, version, enabled):
        with self._guard:
            # 仅消费用户启用后的新批次。暂停、重启和重新发布均不回放控制请求。
            cursor = self.reads.flow.upper()[1]
            flow = self.service.enable_flow(key, version, enabled)
            self._triggers.pop(key, None)
            if enabled:
                self._triggers[key] = (version, cursor, time.monotonic())
            return flow

    def _schedule(self):
        while not self._stop.wait(0.25):
            try:
                with self._guard:
                    if not self._triggers:
                        continue
                    active = {f.id: f for f in self.service.enabled_flows()}
                    for key in list(self._triggers):
                        flow = active.get(key)
                        if not flow or flow.version != self._triggers[key][0]:
                            del self._triggers[key]
                            continue
                        try:
                            self._tick(flow)
                        except (ValueError, Missing):
                            log.exception("流程依赖已改变，暂停 %s", key)
                            self.service.enable_flow(key, flow.version, False)
                            self._triggers.pop(key, None)
            except Exception:
                log.exception("检查流程调度失败")

    def _tick(self, flow):
        if len(self._jobs) >= 48 or any(key == flow.id for key, _ in self._jobs.values()):
            return
        version, cursor, due = self._triggers[flow.id]
        trigger = flow.trigger
        if trigger.kind == "capture":
            events = self.reads.flow.capture_events(cursor, trigger.source_id, trigger.capture_kind)
            if not events:
                return
            cursor, ref = events[0]
            self.submit(flow.id, Options(version=version, capture_id=ref), trigger=trigger.kind)
        elif time.monotonic() >= due:
            self.submit(flow.id, Options(version=version), trigger=trigger.kind)
            due = time.monotonic() + trigger.seconds
        self._triggers[flow.id] = (version, cursor, due)
