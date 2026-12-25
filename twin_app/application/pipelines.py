"""TwinService 的流程命令。只把短事务、配置检查与结果发布放进服务临界区。"""

import time
from uuid import uuid4

from ..domain.core import Conflict, Missing
from ..domain.feature_reuse import derive
from ..domain.flow_graph import compile_plan, validate_publish
from ..domain.pipeline import Pipeline
from ..persistence.pipelines import PipelineStore
from . import ingestion
from .archive import prepare_samples


class PipelineCommands:
    def _init_pipelines(self):
        self._flows = PipelineStore(self.store.db)
        self._flows.recover()

    def algorithms(self):
        with self._lock:
            return self._flows.algorithms()

    def register_algorithm(self, algorithm):
        with self._writing():
            self._flows.add_algorithm(algorithm)
            return algorithm

    def flows(self):
        with self._lock:
            return self._flows.definitions()

    def flow_versions(self, key):
        with self._lock:
            self._flows.head(key)
            return self._flows.definitions(key, history=True)

    def flow(self, key):
        with self._lock:
            self._flows.head(key)
            return self._flows.definitions(key)[0]

    def enabled_flows(self):
        with self._lock:
            return self._flows.published(enabled_only=True)

    def save_flow(self, draft):
        with self._writing():
            self._flows.save(draft)
            return self.flow(draft.id)

    def _compile(self, flow: Pipeline):
        return compile_plan(flow, self.snapshot(), {(a.id, a.version): a for a in self.algorithms()})

    def validate_flow(self, draft):
        with self._lock:
            plan = self._compile(draft)
            validate_publish(draft, [p for p in self._flows.published() if p.id != draft.id])
            return plan

    def publish_flow(self, key, version):
        with self._writing():
            if self._flows.head(key)["version"] != version:
                raise Conflict("只能发布最新草稿，请重新加载")
            flow, previous = self._flows.version(key, version)
            plan = self.validate_flow(flow)
            if previous and previous != plan.bindings():
                raise Conflict("发布绑定已改变，请保存新版本再发布")
            self._flows.publish(flow, plan.bindings())
            return self.flow(key)

    def _assert_current(self, key, version, scheduled):
        head = self._flows.head(key)
        if not head["published"]:
            raise Conflict("请先发布流程")
        if version is not None and head["published"] != version:
            raise Conflict("发布版本已改变，请刷新后重试")
        if scheduled and not head["enabled"]:
            raise Conflict("该流程已暂停")
        return head["published"]

    def plan_for(self, key, version=None, *, scheduled=False):
        with self._lock:
            number = self._assert_current(key, version, scheduled)
            flow, bindings = self._flows.version(key, number)
            plan = self._compile(flow)
            if plan.bindings() != bindings:
                raise Conflict("测点定义或来源发生变化，请重新保存并发布")
            return plan

    def enable_flow(self, key, version, enabled):
        with self._writing():
            self._assert_current(key, version, False)
            if enabled:
                plan = self.plan_for(key, version)
                if plan.flow.trigger.kind == "manual":
                    raise Conflict("手动流程不需要启用调度")
            self._flows.enable(key, enabled)
            return self.flow(key)

    def archive_flow(self, key, version):
        with self._writing():
            head = self._flows.head(key)
            if head["enabled"] or head["version"] != version:
                raise Conflict("请确认最新版本并先暂停调度")
            self._flows.archive(key)

    def create_run(self, summary, detail):
        with self._writing():
            self._assert_current(summary["pipeline_id"], summary["version"], summary["trigger"] != "manual")
            self._flows.create_run(summary, detail)

    def store_run(self, summary, detail, **effects):
        with self._writing():
            self._flows.store_result(summary, detail, **effects)

    def publish_computations(self, plan, batch, summary, detail, *, action=None):
        """锁外准备资源，锁内复核输入。先持久化结果与操作意图，再分发实时读数。"""
        prepared, blobs = prepare_samples(batch)
        with self.store.archive.stage(blobs) as files, self._writing():
            current = self.plan_for(plan.flow.id, plan.flow.version, scheduled=summary["trigger"] != "manual")
            if current.constants != plan.constants:
                raise Conflict("运行期间实例属性已改变，结果未发布")
            self._check_sources(plan)
            accepted, late = ingestion.samples(self._state, "pipeline", prepared, self._order)
            if len(accepted) != len(batch) or late:
                raise Conflict("计算目标缺失或已有更新的读数，结果未发布")
            if blobs:
                self.store.archive.save(accepted, blobs, files)
            if batch:
                detail["trace"]["published"] = {
                    key: sample.model_dump(mode="json") for key, sample in accepted.items()
                }
                detail["logs"].append(f"已提交 {len(batch)} 个计算测点，历史与告警结果见平台状态")
            self._flows.store_result(summary, detail, action=action)
            self._publish_observations("pipeline", accepted, late)

    def _check_sources(self, plan):
        for config in plan.sources.values():
            status = self._sources.get(config.source_id)
            if status and status.error:
                raise Conflict(f"来源 {config.source_id} 状态异常")

    def runs(self, key, limit):
        with self._lock:
            return self._flows.runs(key, limit)

    def run(self, key):
        with self._lock:
            return self._flows.run(key)

    def datasets(self, limit):
        with self._lock:
            return self._flows.datasets(limit)

    def dataset(self, key):
        with self._lock:
            return self._flows.dataset(key)

    def derive_flow(self, key, request):
        with self._lock:
            manifest = self._flows.dataset(key)["manifest"]
            algorithm = next((a for a in self.algorithms()
                              if (a.id, a.version) == (request.model_id, request.version)), None)
            if not algorithm:
                raise Missing("算法版本不存在")
            draft, warnings = derive(manifest, algorithm, request, "flow_" + uuid4().hex)
            plan = self.validate_flow(draft)
            signals = manifest["trace"]["bindings"]["signals"]
            if any(signals.get(k) != v for k, v in plan.bindings()["signals"].items()):
                raise Conflict("选中测点的来源、单位或数据定义已改变，请重新核对特征")
            return dict(pipeline=draft, warnings=warnings)

    def _authorize_action(self, item):
        run = self._flows.run(item["run_id"])
        self._assert_current(run["pipeline_id"], run["version"], run["trigger"] != "manual")
        if run["status"] != "succeeded":
            raise Conflict("运行结果未完成，拒绝操作")
        plan = self.plan_for(run["pipeline_id"], run["version"])
        self._check_sources(plan)
        if plan.constants != run["trace"]["constants"]:
            raise Conflict("实例属性已改变，请重新计算")
        session = self.store.archive.session(item["context"]["session_id"])
        if not session or session["status"] != "active":
            raise Conflict("仿真会话已关闭")
        if not plan.action or time.time() > item["expires_at"]:
            raise Conflict("模拟建议已过期，请重新采集")
        if not self._flows.current_capture(item["context"]["capture_id"]):
            raise Conflict("已有更新的采集批次，请使用最新建议")
        if self._flows.action_taken(item):
            raise Conflict("同一批次的该项操作已提交，请先重新采集")

    def claim_action(self, key, *, approve):
        """先以持久化状态抢占一次执行权。拒绝或已经执行中的请求不能再次下发。"""
        with self._writing():
            item = self._flows.action(key)
            if item["status"] != "pending":
                raise Conflict("操作请求已处理或无需确认")
            if approve:
                try:
                    self._authorize_action(item)
                except (ValueError, Missing) as exc:
                    item.update(status="rejected", error=str(exc))
                    self._flows.update_action(item)
                    raise Conflict(str(exc)) from exc
            item.update(status="executing" if approve else "rejected")
            self._flows.update_action(item)
            return item

    def finish_action(self, item):
        with self._writing():
            if self._flows.action(item["id"])["status"] != "executing":
                raise Conflict("操作请求状态已经改变")
            self._flows.update_action(item)
            return item
