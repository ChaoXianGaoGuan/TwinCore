"""应用唯一写入口。结构检查、持久化和发布在同一临界区完成，锁内没有网络请求。

结构变更提交后才可见。实时采样先更新内存，历史和告警各自提交并报告失败。
模型始终由用户管理，数据来源仅约束运行数据写入。
"""

import hashlib
import threading
from contextlib import contextmanager
from types import MappingProxyType
from uuid import uuid4

from ..domain.alerts import AlarmRule
from ..domain.core import Conflict, Missing, Relation, TwinCore, TwinNode
from ..domain.signals import LatestValue, SignalConfig, is_late
from ..domain.state import ConnectionState, NewNode, State
from ..events.bus import EventBus
from ..events.contracts import (
    Change, ModelChanged, SamplesUpdated, StorageStatusUpdated, UpstreamStatusChanged,
)
from ..domain.ontology import EntityType, TwinSchema
from ..persistence.store import TwinStore
from ..queries.monitor import MonitorQueries
from ..queries.alarms import AlarmQueries
from .changes import plan_changes


class TwinService:
    def __init__(self, store: TwinStore, default: TwinSchema, bus: EventBus):
        """恢复结构与实时读数，具体订阅关系由启动入口装配。"""
        self.store = store
        self._lock = threading.RLock()
        self.monitor_queries = MonitorQueries(store.path, store.db, self._lock)
        self.alarm_queries = AlarmQueries(store.path, store.db, self._lock)
        self._state = store.restore(default)
        self._latest = {}
        for key, config in self._state.signals.items():
            if config.history.mode == "disabled":
                continue
            if sample := store.latest(key):
                self._latest[key] = sample
        self.change = Change(0, "startup")
        self._structure_revision = 0
        self._errors = {}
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
    def _writing(self):
        """串行执行写操作，禁止订阅者在分发途中再次写入或注册订阅。"""
        # RLock 允许回调读取快照，但嵌套写入会让后续订阅者先看到下一批。
        with self._lock:
            if self._dispatching:
                raise RuntimeError("同步订阅者不能回写服务或注册新订阅")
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
                        storage=self._storage.copy())

    def _publish(self, kind: str, *events):
        """递增全局版本并通知订阅者，模板、节点和关系变化使删除预览失效。"""
        self.change = Change(self.change.revision + 1, kind)
        if kind in ("schema", "nodes", "relations"):
            self._structure_revision += 1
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
                source_errors=self._errors.copy(),
            )

    def template(self) -> TwinSchema:
        """返回当前生效的模板，供编辑器和采集线程读取。"""
        with self._lock:
            return self._state.core.schema

    def _schema_token(self, schema, removed):
        """确认只适用于同一份草稿、结构版本和受影响的属性值。"""
        values = [(k, self._state.property_values[k][item["property_id"]])
                  for item in removed for k in item["ids"]]
        data = (self._structure_revision, schema.model_dump_json(), removed, values)
        return hashlib.sha256(repr(data).encode()).hexdigest()

    def preview_schema(self, schema: TwinSchema):
        """展示属性删除范围，冲突时不给确认令牌。"""
        with self._lock:
            try:
                _, _, removed = self._state.with_schema(schema)
            except ValueError as exc:
                return dict(conflicts=[str(exc)], removed=[])
            return dict(conflicts=[], removed=removed, confirmation=self._schema_token(schema, removed))

    def update_schema(self, schema: TwinSchema, confirmation=None):
        """在写锁内重新计算影响范围，防止预览过期或被其他草稿复用。"""
        with self._writing():
            try:
                candidate, changed, removed = self._state.with_schema(schema)
            except ValueError as exc:
                raise Conflict(str(exc)) from exc
            if (removed or confirmation is not None) and confirmation != self._schema_token(schema, removed):
                raise Conflict("请重新预览并确认属性删除范围")
            self._commit(candidate, changed, "schema")

    def _commit(self, candidate: State, keys, kind="nodes", *, event_key=None):
        """校验候选状态并持久化，提交成功后才替换内存状态和发布通知。"""
        candidate.validate()
        plan = plan_changes(self._state, candidate, keys, schema=kind == "schema")
        alarms = self.store.commit(plan)
        self._state = candidate
        for item in plan.nodes:
            if item.retire:
                self._latest.pop(item.key, None)
        affected = (event_key,) if event_key else tuple(item.key for item in plan.nodes)
        self._publish(kind, ModelChanged(kind, affected), *alarms)

    def create_node(
        self,
        *,
        type_id: str,
        name: str,
        parent_id: str | None = None,
        node_id: str | None = None,
        unit: str = "",
        value_type: str | None = None,
        connection: bool = False,
        properties=None,
        source_id="manual",
        history=None,
    ) -> TwinNode:
        """创建人工节点并按类型配备能力，拒绝重复或已封存的标识。"""
        with self._writing():
            node = TwinNode(
                node_id=node_id or uuid4().hex,
                type_id=type_id,
                name=name,
                parent_id=parent_id,
            )
            config = None
            # 只有类型策略能隐式启用测点。附加配置不能替用户决定启用可选能力。
            if value_type is None and (unit or source_id != "manual" or history is not None):
                policy = self._state.core.schema.get_type(type_id).capabilities.timeseries_signal
                if policy == "optional":
                    raise ValueError("配置可选时序数据时请显式指定 value_type（number、boolean 或 string）")
                if policy == "disabled":
                    raise ValueError("该类型没有时序数据能力")
                value_type = "number"
            if value_type is not None:
                config = SignalConfig(unit=unit, value_type=value_type, source_id=source_id,
                                      history={} if history is None else history)
            entry = NewNode(node=node, signal=config, properties=properties or {},
                            connection=ConnectionState() if connection else None)
            self._add([entry], (), ())
            return node

    def add_batch(self, model_id: str, revision: int, entity_types: list[EntityType],
                  entries: list[NewNode], rules: list[AlarmRule]):
        """批量追加新类型、实体及初始规则，拒绝错库、过期预览或覆盖。"""
        with self._writing():
            if model_id != self.store.model_id or revision != self._structure_revision:
                raise Conflict("模型已变化，请重新预览")
            if entries or entity_types or rules:
                self._add(entries, entity_types, rules)
            return {"created": len(entries), "structure_revision": self._structure_revision}

    def _add(self, entries, entity_types, rules):
        """单条和批量创建共用一条事务路径，先合并拓扑再校验属性。"""
        core = self._state.core
        if entity_types:
            schema = TwinSchema(name=core.schema.name, relation_types=core.schema.relation_types,
                                entity_types=(*core.schema.entity_types, *entity_types))
            core = TwinCore(schema, core.nodes, core.relations)
        keys = [e.node.node_id for e in entries]
        for key in keys:
            if key in core.nodes or self.store.retired(key):
                raise Conflict(f"标识已使用或已封存：{key}")
        candidate = self._state.candidate(core.changed([e.node for e in entries]))
        for e in entries:
            key = e.node.node_id
            candidate.provision(key, e.signal, e.connection)
            candidate.set_values(key, e.properties)
        for rule in rules:
            if rule.node_id not in keys or rule.rule_id in candidate.rules:
                raise Conflict("只能给新节点追加未使用的规则")
            candidate.put_rule(rule)
        self._commit(candidate, keys, "schema" if entity_types else "nodes")

    def edit_node(self, key: str, **fields):
        """编辑任意节点，变更测点来源不影响已经保存的历史来源。"""
        with self._writing():
            old = self._state
            node = old.core.get(key)
            properties = fields.pop("properties", None)
            updates = {}
            for field in ("source_id", "history"):
                value = fields.pop(field, None)
                if value is not None:
                    updates[field] = value
            signal = fields.pop("signal", None)
            connection = fields.pop("connection", None)
            node = TwinNode.model_validate({**node.model_dump(), **fields})
            candidate = old.candidate(old.core.changed([node]))
            if properties is not None:
                candidate.set_values(key, properties)
            if signal is not None:
                if signal is False:
                    if old.core.schema.get_type(node.type_id).capabilities.timeseries_signal == "required":
                        raise ValueError("不能关闭必需的时序数据能力")
                    if key in old.rules_by_node or key in self._latest or self.store.history(key, 1):
                        raise Conflict("已有观测或告警规则，不能关闭时序数据")
                    candidate.signals.pop(key, None)
                else:
                    if key in old.signals:
                        raise Conflict("已有测点不能重设时序配置")
                    candidate.provision(key, SignalConfig.model_validate(signal))
            if connection is True:
                candidate.provision(key, connection=old.connections.get(key, ConnectionState()))
            elif connection is False:
                candidate.connections.pop(key, None)
            if updates:
                if key not in candidate.signals:
                    raise ValueError("仅测点可以配置采样来源和历史策略")
                candidate.signals[key] = SignalConfig.model_validate(
                    candidate.signals[key].model_dump() | updates
                )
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

    def change_relation(self, rid: str, relation: Relation | None):
        """新增、替换或解除关系，不改变端点归属或来源。"""
        with self._writing():
            core = self._state.core
            edges = core.relations.copy()
            if relation is None:
                if rid not in edges:
                    raise Missing("关系不存在")
                del edges[rid]
            else:
                edges[rid] = relation
            candidate = self._state.candidate(TwinCore(core.schema, core.nodes, edges))
            self._commit(candidate, (), "relations", event_key=rid)
            return relation

    def preview(self, key: str):
        """返回拟删除的整棵子树及结构版本，供用户确认范围。"""
        with self._lock:
            ids = self._state.core.subtree(key)
            return dict(ids=ids, relations=self._state.core.incident(ids), structure_revision=self._structure_revision)

    def delete(self, key: str, revision: int):
        """核对预览版本并删除子树，返回已删标识。采样刷新不影响删除预览。"""
        with self._writing():
            if revision != self._structure_revision:
                raise Conflict("结构已变化，请重新预览")
            ids = self._state.core.subtree(key)
            nodes = self._state.core.nodes.copy()
            for item in ids:
                del nodes[item]
            core = self._state.core
            edges = core.relations.copy()
            for rid in core.incident(ids):
                del edges[rid]
            candidate = self._state.candidate(TwinCore(core.schema, nodes, edges))
            for item in ids:
                candidate.remove(item)
            self._commit(candidate, ids)
            return ids

    def targets(self, source_id):
        """脚本只需比对仍然可写的内部 ID，无需读取整棵树或历史。"""
        with self._lock:
            return dict(model_id=self.store.model_id,
                        signals=[k for k, v in self._state.signals.items() if v.source_id == source_id
                                 and v.value_type != "waveform"],
                        connections=[k for k, v in self._state.connections.items() if v.source_id == source_id])

    def update_connections(self, source_id, states):
        """只更新连接状态变化的节点，不移动、删除或创建任何实体。"""
        with self._writing():
            changed = {}
            for key, online in states.items():
                current = self._state.connections.get(key)
                if not current:
                    raise Missing(f"连接节点不存在：{key}")
                if current.source_id != source_id:
                    raise Conflict("禁止跨来源更新连接状态")
                if online != current.online:
                    changed[key] = ConnectionState(source_id=source_id, online=online)
            if changed:
                candidate = self._state.candidate(self._state.core)
                candidate.connections.update(changed)
                self._commit(candidate, list(changed), "connections")
            return {"changed": len(changed)}

    def rules(self):
        """返回以规则标识为键的规则副本，供界面查询。"""
        with self._lock:
            return self._state.rules.copy()

    def put_rule(self, rule: AlarmRule):
        """校验并保存规则，同时更新按测点查找规则的辅助索引。"""
        with self._writing():
            candidate = self._state.candidate(self._state.core)
            candidate.put_rule(rule)
            self._commit(candidate, (), "rules", event_key=rule.rule_id)
            return rule

    def delete_rule(self, rule_id: str):
        """从两个索引中移除规则，提交时关闭对应的活动告警。"""
        with self._writing():
            if rule_id not in self._state.rules:
                raise Missing("告警规则不存在")
            candidate = self._state.candidate(self._state.core)
            candidate.drop_rule(rule_id)
            self._commit(candidate, (), "rules", event_key=rule_id)

    def ingest(self, source: str, batch: dict[str, LatestValue]) -> int:
        """校验整批读数、更新实时值并通知订阅者，返回跳过数量。订阅失败不撤销实时值。"""
        with self._writing():
            accepted = {}
            for key, sample in batch.items():
                # 省略来源时 LatestValue 也有 manual 默认值，只有显式声明才参与一致性校验。
                if "source_id" in sample.model_fields_set and sample.source_id != source:
                    raise ValueError(f"测点 {key} 的 source_id 与批次来源不一致，请省略单条来源或填写相同值")
                if source != "manual" and key not in self._state.core.nodes:
                    continue
                self._state.core.get(key)
                config = self._state.signals.get(key)
                if not config:
                    raise ValueError("该实例没有时序数据能力")
                if config.source_id != source:
                    raise Conflict("禁止跨来源写入")
                config.check_sample(sample)
                sample = sample.model_copy(update={"source_id": source})
                accepted[key] = sample
            if accepted:
                late = frozenset(
                    key for key, value in accepted.items() if is_late(value, self._latest.get(key))
                )
                self._latest.update((k, v) for k, v in accepted.items() if k not in late)
                self._publish("samples", SamplesUpdated(source, MappingProxyType(accepted), late))
            return len(batch) - len(accepted)

    def history(self, key: str, limit: int, *, include_late=False):
        """按采样写入顺序返回最近若干条已保存记录，最早的排在前面。"""
        with self._lock:
            return self.store.history(key, limit, include_late=include_late)

    def report(self, source_id: str, error: str | None):
        """各来源独立报告，避免一个脚本恢复时解除其他来源的故障。"""
        with self._writing():
            if source_id not in self._errors or self._errors[source_id] != error:
                self._errors[source_id] = error
                self._publish("status", UpstreamStatusChanged(source_id, error))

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
