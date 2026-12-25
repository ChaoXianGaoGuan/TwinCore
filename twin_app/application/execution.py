"""单机执行器。实时与历史各有一条有界队列，订阅分发不做计算或网络调用。"""

import json
import logging
import threading
import time
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, field
from uuid import uuid4

from ..domain.core import Conflict, Missing
from .calculation import evaluate
from .datasets import DatasetFiles
from .inference import Inference
from .scheduler import Scheduler

log = logging.getLogger(__name__)
MAX_JOBS = 48
RESERVED_LIVE = 8


@dataclass
class _Job:
    summary: dict
    detail: dict
    cancel: threading.Event = field(default_factory=threading.Event)
    future: Future | None = None
    publishing: bool = False

    @property
    def live(self):
        return self.summary["mode"] == "live"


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
        self.files = DatasetFiles(settings.db, reads.archive)
        self._guard = threading.RLock()
        self._stop = threading.Event()
        self._jobs: dict[str, _Job] = {}
        self._pools = {live: ThreadPoolExecutor(1, thread_name_prefix="flow-live" if live else "flow-history")
                       for live in (True, False)}
        self.scheduler = Scheduler(service, reads.flow, self._guard, self._ready, self.submit)

    def close(self):
        self._stop.set()
        self.scheduler.close()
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
        detail["logs"].extend(plan.warnings)
        summary["started_at"] = time.time()
        _, _, action = evaluate(plan, options, summary, detail, snapshot=self.service.input_snapshot(plan),
                                reads=self.reads, inference=self.inference, writer=None, simulate=False,
                                preview=True, check=check)
        return dict(summary | detail, status="succeeded", finished_at=time.time(), actions=[action] if action else [])

    def _ready(self, key):
        return (not self._stop.is_set() and len(self._jobs) < MAX_JOBS and
                not any(job.live and job.summary["pipeline_id"] == key for job in self._jobs.values()))

    def workload(self):
        with self._guard:
            active = sum(job.live for job in self._jobs.values())
            history = len(self._jobs) - active
            waiting = [job.summary["created_at"] for job in self._jobs.values() if job.summary["started_at"] is None]
        return dict(live=active, history=history, limit=MAX_JOBS, reserved_live=RESERVED_LIVE,
                    queued=len(waiting), oldest_s=max(0, time.time() - min(waiting)) if waiting else None,
                    captures=self.scheduler.backlog())

    def submit(self, key, options, *, trigger="manual"):
        with self._guard:
            live = options.mode == "live"
            if self._stop.is_set() or len(self._jobs) >= MAX_JOBS:
                raise Conflict("运行队列已满或正在关闭")
            if not live and sum(not job.live for job in self._jobs.values()) >= MAX_JOBS - RESERVED_LIVE:
                raise Conflict("历史运行队列已满，请等待或取消排队任务")
            plan = self.service.plan_for(key, options.version, scheduled=trigger != "manual")
            if live and plan.dataset:
                raise ValueError("请选择历史区间或会话生成训练集")
            summary, detail = _run(plan.flow, options, trigger)
            detail["logs"].extend(plan.warnings)
            self.service.create_run(summary, detail)
            submitted = summary.copy()
            job = self._jobs[summary["id"]] = _Job(summary, detail)
            job.future = self._pools[live].submit(self._execute, job, options)
            return submitted

    def cancel(self, key):
        with self._guard:
            job = self._jobs.get(key)
            if not job or job.publishing:
                raise Conflict("该任务已结束或已进入结果发布阶段")
            job.cancel.set()
            if job.future.cancel():
                # 仍在排队时 worker 不再接手，由取消方记录终态并立即释放名额。
                self._jobs.pop(key)
                job.summary.update(status="cancelled", finished_at=time.time(), error="任务已取消")
                self.service.store_run(job.summary, job.detail)
                self.scheduler.wake()
        return self.service.run(key)

    def _execute(self, job, options):
        summary, detail = job.summary, job.detail

        def check():
            if job.cancel.is_set() or self._stop.is_set():
                raise CancelledError()

        try:
            check()
            scheduled = summary["trigger"] != "manual"
            summary.update(status="running", started_at=time.time())
            self.service.store_run(summary, detail)
            plan = self.service.plan_for(summary["pipeline_id"], summary["version"], scheduled=scheduled,
                                         epoch=summary.get("schedule_epoch"))
            with self.files.stage(plan.dataset and options.mode == "history") as writer:
                batch, dataset, action = evaluate(
                    plan, options, summary, detail, snapshot=self.service.input_snapshot(plan), reads=self.reads,
                    inference=self.inference, writer=writer, simulate=self.simulate is not None,
                    preview=False, check=check,
                )
                with self._guard:
                    check()
                    job.publishing = True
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
                log.exception("管道执行异常 %s", summary["id"])
                summary.update(status="failed", error="运行异常，请检查存储、算法服务及运行日志")
            summary.update(dataset_id=None, finished_at=time.time())
            try:
                self.service.store_run(summary, detail)
            except Exception:
                log.exception("运行记录写入失败 %s", summary["id"])
        finally:
            with self._guard:
                self._jobs.pop(summary["id"], None)
            self.scheduler.wake()

    def resolve_action(self, key, approve):
        if self.simulate is None or self._stop.is_set():
            raise Conflict("当前工作台没有可用的隔离仿真执行器")
        item = self.service.claim_action(key, approve=approve)
        if not approve:
            return item
        try:
            # 适配器组装请求时可能就地修改字典。保留原始参数与批次，用于核对回读和防重。
            reply = self.simulate(item["operation"], deepcopy(item["parameters"]), key, deepcopy(item["context"]))
            if not isinstance(reply, dict) or type(reply.get("applied")) is not bool:
                raise ValueError("响应格式错误")
            reply = json.loads(json.dumps(reply, allow_nan=False))
            item["result"] = reply
            if reply["applied"]:
                # 量纲、容差和读回表示由执行器比对。缺项或复测无效时保留原回执供人工核对。
                actual, check = reply.get("readback"), reply.get("verification")
                if (not isinstance(actual, dict) or any(actual.get(k) is None for k in item["parameters"])
                        or not isinstance(check, dict) or check.get("readback_matches") is not True):
                    raise ValueError("缺少匹配的回读")
                if check.get("valid", True) is not True:
                    item.update(status="unknown", error="执行器报告已应用，但复测无效，请核查，禁止重发")
                else:
                    item.update(status="applied")
            else:
                item.update(status="failed", error=reply.get("reason", ""))
        except Exception:
            log.exception("模拟操作回执未知 %s", key)
            item.update(status="unknown", error="未收到可靠回执，请核对模拟器状态，禁止重发")
        return self.service.finish_action(item)

    def enable(self, key, version, enabled):
        return self.scheduler.enable(key, version, enabled)
