"""应用唯一写入口。结构检查、持久化和发布在同一临界区完成，锁内没有网络请求。

结构变更提交后才可见。实时采样先更新内存，历史和告警各自提交并报告失败。
模型始终由用户管理，数据来源仅约束运行数据写入。
"""

import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from types import MappingProxyType
from uuid import uuid4

from ..domain.alerts import AlarmRule
from ..domain.archive import SampleInput
from ..domain.core import Conflict, Missing, Relation, TwinNode
from ..domain.signals import LatestValue
from ..domain.state import NewNode, State
from ..events.bus import EventBus
from ..events.contracts import (
    Change, SourceReported, ModelChanged, SamplesUpdated, StorageStatusUpdated, UpstreamStatusChanged,
)
from ..domain.ontology import EntityType, TwinSchema
from ..persistence.store import TwinStore
from . import groups as grouping, ingestion, nodes, relations, rules
from . import schema as templates
from .archive import ArchiveCommands
from .pipelines import PipelineCommands
from .changes import plan_changes


class TwinService(ArchiveCommands, PipelineCommands):
    def __init__(self, store: TwinStore, default: TwinSchema, bus: EventBus, *, lock=None, operations=None):
        """恢复结构与实时读数，具体订阅关系由启动入口装配。"""
        self.store = store
        self._lock = threading.RLock() if lock is None else lock
        self._state = store.restore(default)
        self._init_pipelines(operations)
        # 最新轮询与上一次独立观测分开。重复轮询只刷新采集状态。
        self._latest, self._order = {}, {}
        with store.sample_snapshot():
            for key, config in self._state.signals.items():
                if config.history.mode == "disabled":
                    continue
                sample, basis = store.latest_with_order(key)
                if sample:
                    self._latest[key] = sample
                    self._order[key] = basis
        self.change = Change(0, "startup")
        self._structure_revision = store.structure_revision
        self._sources: dict[str, SourceReported] = {}
        self._deadlines: dict[str, float] = {}
        self._bus = bus
        self._storage = {}
        self._dispatching = False

    def history_policy(self, key: str):
        """历史订阅者每轮读取已提交的实例策略。"""
        with self._lock:
            return self._state.signals[key].history

    def observation_context(self, key: str):
        """给同步处理器提供节点名称和当前规则，避免暴露可变索引。"""
        with self._lock:
            state = self._state
            rules = tuple(state.rules[rid] for rid in sorted(state.rules_by_node.get(key, ())))
            return state.core.get(key).name, rules

    @contextmanager
    def _writing(self, *, expected: tuple[str, int] | None = None):
        """串行执行写操作，禁止订阅者在分发途中再次写入或注册订阅。"""
        # RLock 允许回调读取快照，但嵌套写入会让后续订阅者先看到下一批。
        with self._lock:
            if self._dispatching:
                raise RuntimeError("同步订阅者不能回写服务或注册新订阅")
            # 条件检查和创建候选状态共用写锁。旧接口允许完全省略，不接受半组条件。
            if expected is not None:
                model_id, revision = expected
                if not isinstance(model_id, str) or type(revision) is not int:
                    raise ValueError("编辑条件 model_id 和 revision 必须同时提供")
                if model_id != self.store.model_id or revision != self._structure_revision:
                    raise Conflict("模型已变化，请刷新后核对修改")
            yield

    def _dispatch(self, *events):
        """在重入保护下分发一个事件，退出时恢复服务的写入权限。"""
        self._dispatching = True
        try:
            return self._bus.publish(*events)
        finally:
            self._dispatching = False

    def subscribe(self, event_type, name, handler):
        """在启动时注册同步订阅者，网络推送仅在此安排异步通知。"""
        with self._writing():
            self._bus.subscribe(event_type, name, handler)

    def status(self):
        """返回当前版本和订阅者健康快照，读取时无需访问数据库。"""
        with self._lock:
            return dict(revision=self.change.revision, subscribers=self._bus.health(),
                        storage=self._storage.copy(), sources=self._sources.copy())

    def _publish(self, kind: str, *events):
        """推送序号仅供当前进程的订阅者检测漏帧，与持久化的结构版本独立。"""
        self.change = Change(self.change.revision + 1, kind)
        delivered = self._dispatch(*events)
        self._dispatch(Change(self.change.revision, kind, delivered))

    def update_storage(self, status: dict):
        """保留最近一次磁盘探测结果，即使告警存储失败也能推送给前端。"""
        with self._writing():
            self._storage = status.copy()
            self._publish("storage", StorageStatusUpdated(MappingProxyType(self._storage)))

    def snapshot(self, *, include_status=False):
        """在同一把锁下组装前端快照，复制可变容器以隔离外部修改。"""
        with self._lock:
            return dict(
                **({"health": self.status()} if include_status else {}),
                template=self._state.core.schema,
                groups=list(self._state.core.groups.values()),
                nodes=list(self._state.core.nodes.values()),
                property_values={k: v.copy() for k, v in self._state.property_values.items()},
                relations=self._state.core.relations.copy(),
                signals=self._state.signals.copy(),
                connections=self._state.connections.copy(),
                model_id=self.store.model_id,
                rules=self._state.rules.copy(),
                latest=self._latest.copy(),
                revision=self.change.revision,
                structure_revision=self._structure_revision,
                source_errors={k: v.error for k, v in self._sources.items()},
            )

    def template(self) -> TwinSchema:
        """返回当前生效的模板，供编辑器和采集线程读取。"""
        with self._lock:
            return self._state.core.schema

    def preview_schema(self, schema: TwinSchema):
        """展示属性删除范围，冲突时不给确认令牌。"""
        with self._lock:
            return templates.preview(self._state, schema, self._structure_revision, model_id=self.store.model_id)

    def update_schema(self, schema: TwinSchema, confirmation=None):
        """在写锁内重新计算影响范围，防止预览过期或被其他草稿复用。"""
        with self._writing():
            candidate, changed = templates.prepare(self._state, schema, self._structure_revision, confirmation,
                                                   model_id=self.store.model_id)
            self._commit(candidate, changed, "schema")

    def _commit(self, candidate: State, keys, kind="nodes", *, event_key=None):
        """校验候选状态并持久化，提交成功后才替换内存状态和发布通知。"""
        candidate.validate()
        # 规则也属于删除范围。只有运行期连接状态切换无需使结构预览失效。
        revision = None if kind == "connections" else self._structure_revision + 1
        plan = plan_changes(self._state, candidate, keys, schema=kind == "schema", structure_revision=revision)
        alarms = self.store.commit(plan)
        self._state = candidate
        if revision is not None:
            self._structure_revision = revision
        for item in plan.nodes:
            if item.key not in candidate.signals:
                self._bus.forget("alerts", item.key)
            if item.retire:
                self._latest.pop(item.key, None)
                self._order.pop(item.key, None)
        affected = (event_key,) if event_key else tuple(item.key for item in plan.nodes)
        self._publish(kind, ModelChanged(kind, affected), *alarms)

    def organize(self, revision, *, model_id=None, **command):
        """组合命令绑定结构版本，避免拖放覆盖其他窗口的修改。"""
        with self._writing():
            if revision != self._structure_revision or (model_id is not None and model_id != self.store.model_id):
                raise Conflict("结构已变化，请刷新后重试")
            candidate, key = grouping.organize(self._state, **command)
            self._commit(candidate, (), "groups", event_key=key)
            return {"group_id": key, "structure_revision": self._structure_revision}

    def create_node(
        self,
        *,
        type_id: str,
        name: str,
        group_id: str | None = None,
        node_id: str | None = None,
        unit: str = "",
        value_type: str | None = None,
        connection: bool = False,
        properties=None,
        source_id="manual",
        history=None,
        display=None,
        target_id=None,
        measurement_type=None,
        data_spec=None,
        origin=None,
        expected=None,
    ) -> TwinNode:
        """创建人工节点并按类型配备能力，拒绝重复或已封存的标识。"""
        with self._writing(expected=expected):
            entry = nodes.manual_entry(
                self._state, node_id=uuid4().hex if node_id is None else node_id,
                type_id=type_id, name=name, group_id=group_id,
                unit=unit, value_type=value_type, connection=connection, properties=properties,
                source_id=source_id, history=history, display=display,
                data_spec=data_spec, origin=origin,
            )
            edges = []
            if target_id is not None:
                target = self._state.core.get(target_id)
                choices = [r.relation_type_id for r in self._state.core.schema.relation_types
                           if r.semantic == "measurement" and r.accepts(type_id, target.type_id)]
                if measurement_type is None and len(choices) == 1:
                    measurement_type = choices[0]
                if measurement_type not in choices:
                    raise Conflict("请先创建或选择适用的监测关系类型")
                edges.append(Relation(relation_id="r" + uuid4().hex, relation_type_id=measurement_type,
                                      source_id=entry.node.node_id, target_id=target_id))
            elif measurement_type is not None:
                raise ValueError("缺少监测目标")
            self._add([entry], (), (), relations=edges)
            return entry.node

    def add_batch(self, model_id: str, revision: int, entity_types: list[EntityType],
                  entries: list[NewNode], rules: list[AlarmRule], groups=(), relations=(), relation_types=()):
        """批量追加新类型、实体及初始规则，拒绝错库、过期预览或覆盖。"""
        with self._writing():
            if model_id != self.store.model_id or revision != self._structure_revision:
                raise Conflict("模型已变化，请重新预览")
            if entries or entity_types or rules or groups or relations or relation_types:
                self._add(entries, entity_types, rules, groups=groups, relations=relations, relation_types=relation_types)
            return {"created": len(entries), "structure_revision": self._structure_revision}

    def _add(self, entries, entity_types, rules, **extras):
        """单条和批量创建共用一条事务路径，先合并拓扑再校验属性。"""
        candidate, keys = nodes.append(self._state, entries, entity_types, rules, retired=self.store.retired, **extras)
        self._commit(candidate, keys, "schema" if entity_types or extras.get("relation_types") else "nodes")

    def edit_node(self, key: str, **fields):
        """编辑任意节点，变更测点来源不影响已经保存的历史来源。"""
        expected = None
        if "model_id" in fields or "revision" in fields:
            expected = fields.pop("model_id", None), fields.pop("revision", None)
        with self._writing(expected=expected):
            candidate, node = nodes.edit(
                self._state, key, fields, latest=self._latest,
                has_history=lambda: self.store.has_signal_evidence(key),
            )
            if set(fields) == {"group_id"}:
                self._commit(candidate, (), "groups", event_key=key)
            else:
                self._commit(candidate, [key])
            return node

    def related(self, key: str, direction: str):
        """查询直接相邻的入边、出边或全部关系。"""
        with self._lock:
            core = self._state.core
            core.get(key)
            ids = {"in": core.incoming.get(key, ()), "out": core.outgoing.get(key, ()),
                   "both": core.incident([key])}[direction]
            return [core.relations[rid] for rid in sorted(ids)]

    def change_relation(self, rid: str, relation: Relation | None, *, expected=None):
        """新增、替换或解除关系，不改变端点归属或来源。"""
        with self._writing(expected=expected):
            candidate = relations.change(self._state, rid, relation)
            self._commit(candidate, (), "relations", event_key=rid)
            return relation

    def preview(self, key: str, points=()):
        """返回拟删除实例、所选测点和结构版本，供用户确认范围。"""
        with self._lock:
            ids = nodes.deletion_ids(self._state, key, points)
            measurements = self._state.core.measurements
            linked = measurements.get(key, set())
            shared = {p for target, sources in measurements.items() if target != key for p in sources & linked}
            return dict(ids=ids, points=sorted(linked), shared=sorted(shared), model_id=self.store.model_id,
                        relations=self._state.core.incident(ids), structure_revision=self._structure_revision)

    def delete(self, key: str, revision: int, points=(), *, model_id: str | None = None):
        """核对预览版本并删除实例，返回已删标识。采样刷新不影响删除预览。"""
        with self._writing():
            if model_id is not None and model_id != self.store.model_id:
                raise Conflict("删除预览来自其他模型，请刷新后重新核对")
            candidate, ids = nodes.delete(self._state, key, self._structure_revision, revision, points)
            self._commit(candidate, ids)
            return ids

    def targets(self, source_id, *, include_specs=False):
        """适配器可在同一快照下核对可写标识和量纲，无需读取历史与其他来源。"""
        with self._lock:
            signals = {k: v for k, v in self._state.signals.items() if v.source_id == source_id}
            result = dict(model_id=self.store.model_id,
                          signals=[k for k, v in signals.items() if v.value_type != "waveform"],
                          connections=[k for k, v in self._state.connections.items() if v.source_id == source_id])
            if include_specs:
                result["specifications"] = {
                    key: cfg.model_dump(mode="json", include={"value_type", "origin", "unit", "data_spec"})
                    for key, cfg in signals.items()
                }
            return result

    def update_connections(self, source_id, states):
        """只更新连接状态变化的节点，不移动、删除或创建任何实体。"""
        with self._writing():
            candidate, keys = ingestion.connections(self._state, source_id, states)
            if candidate is not None:
                self._commit(candidate, keys, "connections")
            return {"changed": len(keys)}

    def rules(self):
        """返回以规则标识为键的规则副本，供界面查询。"""
        with self._lock:
            return self._state.rules.copy()

    def put_rule(self, rule: AlarmRule, *, expected=None):
        """校验并保存规则，同时更新按测点查找规则的辅助索引。"""
        with self._writing(expected=expected):
            candidate = rules.put(self._state, rule)
            self._commit(candidate, (), "rules", event_key=rule.rule_id)
            return rule

    def delete_rule(self, rule_id: str, *, expected=None):
        """从两个索引中移除规则，提交时关闭对应的活动告警。"""
        with self._writing(expected=expected):
            candidate = rules.delete(self._state, rule_id)
            self._commit(candidate, (), "rules", event_key=rule_id)

    def ingest(self, source: str, batch: dict[str, LatestValue | SampleInput], *, internal=False) -> int:
        """校验整批读数、更新实时值并通知订阅者，返回跳过数量。订阅失败不撤销实时值。"""
        accepted = self._accept_observations(source, batch, internal=internal)
        return len(batch) - len(accepted)

    def _publish_observations(self, source, accepted, late, *, restored=None):
        """调用方持服务锁，所需采集归档和二进制资源已提交。"""
        if accepted:
            linked = []
            for key, sample in accepted.items():
                if key in late:
                    # 同一读数可能先轮询后补归档。只补身份，不倒退采集时间或重放告警。
                    current = self._latest.get(key)
                    if (sample.capture_id and sample.quality == "good" and current and not current.capture_id
                            and sample.repeats(current) and sample.same_measurement(current)):
                        self._latest[key] = current.model_copy(update={"capture_id": sample.capture_id})
                        if sample.timeline_at < self._order[key].timeline_at:
                            self._order[key] = sample
                        linked.append((key, self._latest[key]))
                    continue
                previous = self._order.get(key)
                if previous is None or not sample.repeats(previous):
                    self._order[key] = restored.get(key, sample) if restored else sample
                self._latest[key] = sample
            self._publish("samples", SamplesUpdated(source, MappingProxyType(accepted), late, tuple(linked)))

    def history(self, key: str, limit: int, *, include_late=False):
        """按采样写入顺序返回最近若干条已保存记录，最早的排在前面。"""
        with self._lock:
            return self.store.history(key, limit, include_late=include_late)

    def _source_update(self, status: SourceReported):
        """普通心跳只推送时间。来源切换或此前未能写入时才重新评估告警。"""
        key = status.source_id
        old = self._sources.get(key)
        self._sources[key] = status
        events = [status]
        if old is None or old.error != status.error or self._bus.pending("upstream_alerts", key):
            events.append(UpstreamStatusChanged(key, status.error))
        self._publish("status", *events)

    def report(self, source_id: str, error: str | None, timeout_seconds: float | None = None):
        """使用本机接收时间，单次报告不注册持续采集超时。"""
        with self._writing():
            now = time.time()
            previous = self._sources.get(source_id)
            success = now if error is None else (previous.last_success_at if previous else None)
            if timeout_seconds is None:
                self._deadlines.pop(source_id, None)
            else:
                self._deadlines[source_id] = time.monotonic() + timeout_seconds
            self._source_update(SourceReported(source_id, now, success, timeout_seconds, error))

    def check_sources(self):
        """在写锁内复核超时，避免监控线程覆盖刚刚收到的新报告。"""
        with self._writing():
            now = time.monotonic()
            for key, status in list(self._sources.items()):
                deadline = self._deadlines.get(key)
                if deadline is not None and now >= deadline and not status.timed_out:
                    self._source_update(replace(status, timed_out=True, error="采集报告超时"))
                elif self._bus.pending("upstream_alerts", key):
                    # 来源停止后不会再有报告，只复核当前状态，不重放样本。
                    self._source_update(status)

    def incidents(self):
        """返回最近 100 条告警事件及可用的触发规则快照。"""
        with self._lock:
            return self.store.incidents()

    def ack(self, alert_id: int):
        """确认指定告警并通知界面刷新，保留故障的活动状态。"""
        with self._writing():
            events = self.store.ack(alert_id)
            if events is None:
                raise Missing("告警不存在")
            if events:
                self._publish("ack", *events)
