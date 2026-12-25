"""TwinService 的流程命令。只把短事务、配置检查与结果发布放进服务临界区。"""

import time
from uuid import uuid4

from ..domain.core import Conflict, Missing
from ..domain.feature_reuse import derive
from ..domain.flow_graph import compile_plan, validate_publish
from ..domain.pipeline import Pipeline
from ..domain.signals import DataSpec
from ..persistence.pipelines import PipelineStore
from . import ingestion
from .archive import prepare_samples
from .flow_time import observed_at


class PipelineCommands:
    def _init_pipelines(self, operations=None):
        self._operations = None if operations is None else {
            op: {key: DataSpec.model_validate(spec) for key, spec in ports.items()}
            for op, ports in operations.items()
        }
        self._flows = PipelineStore(self.store.db)
        self._flows.recover()

    def algorithms(self):
        with self._lock:
            return self._flows.algorithms()

    def input_snapshot(self, plan):
        """按输入取测量基准。重采可刷新界面采集状态，不能延长同一观测的有效期。"""
        with self._lock:
            latest = {}
            for key in plan.sources:
                current = self._latest.get(key)
                if current:
                    # 追加入档的关联可能晚于首报，选样会按归档成员核对时钟和质量。
                    latest[key] = current if current.capture_id else self._order[key]
            return dict(latest=latest, source_errors={k: v.error for k, v in self._sources.items()})

    def register_algorithm(self, algorithm):
        with self._writing():
            self._flows.add_algorithm(algorithm)
            return algorithm

    def flows(self):
        with self._lock:
            return self._flows.definitions()

    def flow_versions(self, key):
        with self._lock:
            versions = self._flows.definitions(key, history=True)
            if not versions:
                raise Missing("流程不存在")
            return versions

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
        algorithms = {(a.id, a.version): a for a in self.algorithms()}
        return compile_plan(flow, self.snapshot(), algorithms, operations=self._operations)

    def validate_flow(self, draft):
        with self._lock:
            plan = self._compile(draft)
            self._check_writers(plan)
            return plan

    def _check_writers(self, plan):
        if plan.writes:
            validate_publish(plan, (p for p in self._flows.published() if p.id != plan.flow.id))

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

    def _assert_current(self, key, version, scheduled, epoch=None):
        head = self._flows.head(key)
        if not head["published"]:
            raise Conflict("请先发布流程")
        if version is not None and head["published"] != version:
            raise Conflict("发布版本已改变，请刷新后重试")
        if scheduled and not head["enabled"]:
            raise Conflict("该流程已暂停")
        if scheduled and epoch is not None and epoch != head["schedule_epoch"]:
            raise Conflict("本次调度授权已结束，请使用恢复后的新任务")
        return head

    def plan_for(self, key, version=None, *, scheduled=False, epoch=None):
        with self._lock:
            head = self._assert_current(key, version, scheduled, epoch)
            flow, bindings = self._flows.version(key, head["published"])
            plan = self._compile(flow)
            if plan.bindings() != bindings:
                raise Conflict("测点定义或来源发生变化，请重新保存并发布")
            # 旧版本可能按未经规范化的标识发布，首次执行前也须复核。
            self._check_writers(plan)
            return plan

    def enable_flow(self, key, version, enabled):
        with self._writing():
            self._assert_current(key, version, False)
            if enabled:
                plan = self.plan_for(key, version)
                if plan.flow.trigger.kind == "manual":
                    raise Conflict("手动流程不需要启用调度")
            cursor = self._flows.enable(key, enabled)
            return self.flow(key), cursor, self._flows.head(key)["schedule_epoch"]

    def archive_flow(self, key, version):
        with self._writing():
            head = self._flows.head(key)
            if head["enabled"] or head["version"] != version:
                raise Conflict("请确认最新版本并先暂停调度")
            self._flows.archive(key)

    def create_run(self, summary, detail):
        with self._writing():
            scheduled = summary["trigger"] != "manual"
            head = self._assert_current(summary["pipeline_id"], summary["version"], scheduled)
            if scheduled:
                summary["schedule_epoch"] = head["schedule_epoch"]
            self._flows.create_run(summary, detail)

    def store_run(self, summary, detail, **effects):
        with self._writing(), self.store.db:
            if summary["status"] == "succeeded" and summary["trigger"] != "manual":
                self._assert_current(summary["pipeline_id"], summary["version"], True, summary["schedule_epoch"])
            self._flows.store_result(summary, detail, **effects)

    def publish_computations(self, plan, batch, summary, detail, *, action=None):
        """锁外准备资源，锁内复核输入。先持久化结果与操作意图，再分发实时读数。"""
        prepared, blobs = prepare_samples(batch)
        with self.store.archive.stage(blobs) as files, self._writing():
            current = self.plan_for(plan.flow.id, plan.flow.version, scheduled=summary["trigger"] != "manual",
                                    epoch=summary.get("schedule_epoch"))
            if current.constants != plan.constants:
                raise Conflict("运行期间实例属性已改变，结果未发布")
            self._check_sources(plan)
            accepted, late = ingestion.samples(self._state, "pipeline", prepared, self._order)
            if len(accepted) != len(batch) or late:
                raise Conflict("计算目标缺失或已有更新的读数，结果未发布")
            self._check_order(accepted, detail["trace"].get("derivations", {}))
            if batch:
                detail["trace"]["published"] = {
                    key: sample.model_dump(mode="json") for key, sample in accepted.items()
                }
                detail["logs"].append(f"已提交 {len(batch)} 个计算测点，历史与告警结果见平台状态")
            with self.store.archive.resources(accepted, blobs, files):
                self._flows.store_result(summary, detail, action=action)
            self._publish_observations("pipeline", accepted, late)

    def _check_order(self, samples, derivations):
        # 推理在锁外运行。会话可能刚刚结束，结束时刻之后的独立读数不能再给本会话写回。
        sessions = {x["session_id"] for x in derivations.values() if x.get("session_id")}
        ends = {key: self.store.archive.session(key)["ended_at"] for key in sessions}
        # 设备时间分辨率不足时，两次曝光可以同刻。旧批次重算不能冲掉后提交批次的输出。
        for key, sample in samples.items():
            info = derivations.get(key, {})
            end = ends.get(info.get("session_id"))
            if end is not None and sample.timeline_at > end:
                raise Conflict("计算依据晚于会话结束时刻，未发布")
            previous = self._order.get(key)
            seq = info.get("latest_capture_seq")
            if (seq is None or previous is None or previous.source_id != "pipeline"
                    or previous.timeline_at != sample.timeline_at):
                continue
            old = self._flows.capture_sequence(previous.observation_id, key)
            if old is not None and old > seq:
                raise Conflict("计算目标已有同刻更新批次的结果，未发布")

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

    def datasets(self, limit, offset=0, q=""):
        with self._lock:
            return self._flows.datasets(limit, offset, q)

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
            return dict(pipeline=draft, warnings=[*manifest.get("warnings", []), *warnings])

    def _authorize_action(self, item):
        run = self._flows.run(item["run_id"])
        if run["status"] != "succeeded":
            raise Conflict("运行结果未完成，拒绝操作")
        plan = self.plan_for(run["pipeline_id"], run["version"], scheduled=run["trigger"] != "manual",
                             epoch=run.get("schedule_epoch"))
        self._check_sources(plan)
        if plan.constants != run["trace"]["constants"]:
            raise Conflict("实例属性已改变，请重新计算")
        session = self.store.archive.session(item["context"]["session_id"])
        if not session or session["status"] != "active":
            raise Conflict("仿真会话已关闭")
        if not plan.action:
            raise Conflict("当前流程不包含仿真操作")
        # 慢帧也可以撤销许可。这里只检查各路当前依据，预热成员另按实际时刻判期。
        evidence = {item["context"]["capture_id"], *item["context"].get("evidence_capture_ids", [])}
        if any(not self._flows.current_capture(key) for key in evidence):
            raise Conflict("已有更新的采集批次，请使用最新建议")
        self._check_action_inputs(plan, run["trace"]["inputs"])
        if self._flows.action_taken(item):
            raise Conflict("同一批次的该项操作已提交，请先重新采集")
        # 所有可能耗时的复核结束后再判断有效期，防止查询期间过期。
        now = time.time()
        if now < item["created_at"]:
            raise Conflict("系统时钟早于建议创建时间，请核对时钟并重新采集")
        if now > item["expires_at"] or time.monotonic() > item.get("_deadline", -1):
            raise Conflict("模拟建议已过期，请重新采集")

    def _check_action_inputs(self, plan, inputs):
        # 最新慢帧也可能在回报撤销前的缓存许可。只核对操作分支的当前成员，不误拦窗口预热。
        for step in plan.ancestors(plan.action):
            if step.op != "signal":
                continue
            ref = inputs[step.id]
            node, stamp = ref["node_id"], observed_at(ref)
            current = self._order.get(node)
            if (current and current.source_id == ref["source_id"] and current.timeline_at >= stamp
                    and (current.quality != "good" or current.observation_id != ref["observation_id"])):
                raise Conflict(f"测点 {node} 有更新的读数或质量状态，请重新采集")
            if self._flows.newer_measurement(ref["capture_id"], node, stamp):
                raise Conflict(f"测点 {node} 在先前批次有更新的读数，请重新采集")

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
