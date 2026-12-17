"""应用唯一写入口。结构检查、持久化和发布在同一临界区完成，锁内没有网络请求。

结构变更提交后才可见。实时采样先更新内存，历史和告警各自提交并报告失败。
手工编辑仅限人工节点，外部同步只处理其名下的节点。
"""

import hashlib
import threading
from contextlib import contextmanager
from types import MappingProxyType
from uuid import uuid4

from .alerts import AlarmRule
from .core import Conflict, Missing, Relation, TwinCore, TwinNode
from .signals import LatestValue, SignalConfig, is_late
from .state import ConnectionState, Discovery, State
from .events import (
    Change, EventBus, ModelChanged, SamplesUpdated, StorageStatusUpdated, UpstreamStatusChanged,
)
from .ontology import TwinSchema
from .store import TwinStore


class TwinService:
    def __init__(self, store: TwinStore, default: TwinSchema, bus: EventBus):
        """恢复结构与实时读数，具体订阅关系由启动入口装配。"""
        self.store = store
        self._lock = threading.RLock()
        self._state = store.restore(default)
        self._latest = {}
        for key in self._state.signals:
            if sample := store.latest(key):
                self._latest[key] = sample
        self.change = Change(0, "startup")
        self._structure_revision = 0
        self._error = None
        self._reported = False
        self._bus = bus
        self._storage = {}
        self._dispatching = False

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
                bindings=self._state.bindings.copy(),
                missing=sorted(self._state.missing),
                rules=self._state.rules.copy(),
                latest=self._latest.copy(),
                revision=self.change.revision,
                structure_revision=self._structure_revision,
                error=self._error,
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
        alarms = self.store.commit(self._state, candidate, keys, schema=kind == "schema")
        self._state = candidate
        for key in keys:
            if key not in candidate.core.nodes:
                self._latest.pop(key, None)
        affected = (event_key,) if event_key else tuple(keys)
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
    ) -> TwinNode:
        """创建人工节点并按类型配备能力，拒绝重复或已封存的标识。"""
        with self._writing():
            node = TwinNode(
                node_id=node_id or uuid4().hex,
                type_id=type_id,
                name=name,
                parent_id=parent_id,
            )
            if node.node_id in self._state.core.nodes or self.store.retired(node.node_id):
                raise Conflict("该标识已使用或已封存")
            candidate = self._state.candidate(self._state.core.changed([node]))
            config = None
            if unit or value_type is not None:
                config = SignalConfig(unit=unit, value_type=value_type or "number")
            candidate.provision(node.node_id, config, ConnectionState() if connection else None)
            candidate.set_values(node.node_id, properties or {})
            self._commit(candidate, [node.node_id])
            return node

    def _manual(self, key: str) -> TwinNode:
        """取出可由用户编辑的节点，拒绝人工修改外部绑定节点。"""
        node = self._state.core.get(key)
        if key in self._state.bindings:
            raise Conflict("外部同步节点由连接器维护")
        return node

    def edit_node(self, key: str, **fields):
        """外部节点可补录本地属性，只有人工节点能改名、移动和选择能力。"""
        with self._writing():
            old = self._state
            node = old.core.get(key)
            properties = fields.pop("properties", None)
            if fields:
                self._manual(key)
            signal = fields.pop("signal", None)
            connection = fields.pop("connection", None)
            node = TwinNode.model_validate({**node.model_dump(), **fields})
            candidate = old.candidate(old.core.changed([node]))
            if properties is not None:
                candidate.set_values(key, properties)
            if signal is not None:
                if signal is False:
                    if old.core.schema.level(node.type_id).capabilities.timeseries_signal == "required":
                        raise ValueError("不能关闭必需的时序数据能力")
                    if key in old.rules_by_node or key in self._latest or self.store.history(key, 1):
                        raise Conflict("已有观测或告警规则，不能关闭时序数据")
                    candidate.signals.pop(key, None)
                else:
                    if key in old.signals:
                        raise Conflict("已有测点不能重设时序配置")
                    candidate.provision(key, SignalConfig.model_validate(signal))
            if connection is True:
                candidate.provision(key, connection=ConnectionState())
            elif connection is False:
                candidate.connections.pop(key, None)
            self._commit(candidate, [key])
            return node

    def rename(self, key: str, name: str):
        """保留单独改名入口。"""
        return self.edit_node(key, name=name)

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
        """核对预览版本并删除人工子树，返回已删标识。采样刷新不影响删除预览。"""
        with self._writing():
            if revision != self._structure_revision:
                raise Conflict("结构已变化，请重新预览")
            ids = self._state.core.subtree(key)
            nodes = self._state.core.nodes.copy()
            for item in ids:
                self._manual(item)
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

    def sync(self, source: str, schema: TwinSchema, entries: list[Discovery]):
        """同步指定来源的完整目录，标记缺失节点并保留人工子树。仅首次发现时添加默认规则。"""
        with self._writing():
            old = self._state
            if schema != old.core.schema:
                raise Conflict("采集期间模板发生变化，请重试")
            if source == "manual" or any(e.binding.source != source for e in entries):
                raise Conflict("批次来源错误")
            nodes = [e.node for e in entries]
            seen = {n.node_id for n in nodes}
            if any(n.parent_id is not None and n.parent_id not in seen for n in nodes):
                raise Conflict("外部目录缺少父节点")
            candidate = old.candidate(old.core.changed(nodes))
            changed = []
            for entry in entries:
                node = entry.node
                key = node.node_id
                if key in old.core.nodes:
                    if old.bindings.get(key) != entry.binding:
                        raise Conflict("不能覆盖已有节点的来源或外部标识")
                elif self.store.retired(key):
                    raise Conflict("上游标识与已封存节点冲突")
                candidate.bindings[key] = entry.binding
                candidate.missing.discard(key)
                candidate.provision(key, entry.signal, entry.connection)
                if key not in old.core.nodes:
                    for rule in entry.initial_rules:
                        if rule.node_id != key or rule.rule_id in candidate.rules:
                            raise Conflict("默认规则标识冲突")
                        candidate.put_rule(rule)
                if (node != old.core.nodes.get(key) or key in old.missing
                        or candidate.signals.get(key) != old.signals.get(key)
                        or candidate.connections.get(key) != old.connections.get(key)):
                    changed.append(key)
            for key, binding in old.bindings.items():
                if binding.source == source and key not in seen and key not in old.missing:
                    candidate.missing.add(key)
                    if key in candidate.connections:
                        candidate.connections[key] = ConnectionState(online=False)
                    changed.append(key)
            if changed:
                self._commit(candidate, changed)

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
                if source != "manual" and key not in self._state.core.nodes:
                    continue
                self._state.core.get(key)
                binding = self._state.bindings.get(key)
                if (binding.source if binding else "manual") != source:
                    raise Conflict("禁止跨来源写入")
                if key in self._state.missing:
                    continue
                if key not in self._state.signals:
                    raise ValueError("该实例没有时序数据能力")
                self._state.signals[key].check_sample(sample)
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

    def report(self, error: str | None):
        """首次报告或上游错误变化时同步故障状态，避免每轮重复写入。"""
        with self._writing():
            if self._error != error or not self._reported:
                self._reported = True
                self._error = error
                self._publish("status", UpstreamStatusChanged(error))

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
