"""应用唯一写入口。结构检查、持久化和发布在同一临界区完成，锁内没有网络请求。

服务持有核心快照。提交失败沿调用栈返回，客户端只会看到已提交状态。
手工编辑仅限人工节点，外部同步只处理其名下的节点。
"""

import threading
from uuid import uuid4

from .alerts import AlarmRule
from .core import Conflict, Missing, TwinCore, TwinNode
from .signals import LatestValue, SignalConfig
from .state import ConnectionState, Discovery, State
from .events import Change
from .ontology import TwinSchema
from .store import TwinStore


class TwinService:
    def __init__(self, store: TwinStore, default: TwinSchema):
        self.store = store
        self._lock = threading.RLock()
        self._state = store.restore(default)
        self._latest = {}
        for key in self._state.signals:
            if rows := store.history(key, 1):
                self._latest[key] = rows[0]
        self.change = Change(0, "startup")
        self._structure_revision = 0
        self._error = None
        self._reported = False

    def _publish(self, kind: str):
        self.change = Change(self.change.revision + 1, kind)
        if kind in ("schema", "nodes"):
            self._structure_revision += 1

    def snapshot(self):
        with self._lock:
            return dict(
                template=self._state.core.schema,
                nodes=list(self._state.core.nodes.values()),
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
        with self._lock:
            return self._state.core.schema

    def conflicts(self, schema: TwinSchema):
        with self._lock:
            return self._state.core.conflicts(schema)

    def update_schema(self, schema: TwinSchema):
        with self._lock:
            issues = self.conflicts(schema)
            if issues:
                raise Conflict("；".join(issues))
            original = self._state.core
            candidate = self._state.candidate(TwinCore(schema, original.nodes))
            changed = []
            for key, node in candidate.core.nodes.items():
                old_caps = original.schema.level(node.type_id).capabilities
                if schema.level(node.type_id).capabilities != old_caps:
                    candidate.provision(key)
                    changed.append(key)
            self._commit(candidate, changed, "schema")

    def _commit(self, candidate: State, keys, kind="nodes"):
        candidate.validate()
        self.store.commit(self._state, candidate, keys, schema=kind == "schema")
        self._state = candidate
        self._publish(kind)

    def create_node(
        self,
        *,
        type_id: str,
        name: str,
        parent_id: str | None = None,
        node_id: str | None = None,
        unit: str = "",
        value_type: str | None = None,
    ) -> TwinNode:
        with self._lock:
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
            candidate.provision(node.node_id, config)
            self._commit(candidate, [node.node_id])
            return node

    def _manual(self, key: str) -> TwinNode:
        node = self._state.core.get(key)
        if key in self._state.bindings:
            raise Conflict("外部同步节点由连接器维护")
        return node

    def rename(self, key: str, name: str):
        with self._lock:
            node = TwinNode.model_validate(
                {**self._manual(key).model_dump(), "name": name}
            )
            candidate = self._state.candidate(self._state.core.changed([node]))
            self._commit(candidate, [key])
            return node

    def preview(self, key: str):
        with self._lock:
            ids = self._state.core.subtree(key)
            return dict(ids=ids, structure_revision=self._structure_revision)

    def delete(self, key: str, revision: int):
        """预览后若树有变化，要求重新确认。采样刷新不影响删除预览。"""
        with self._lock:
            if revision != self._structure_revision:
                raise Conflict("结构已变化，请重新预览")
            ids = self._state.core.subtree(key)
            nodes = self._state.core.nodes.copy()
            for item in ids:
                self._manual(item)
                del nodes[item]
            candidate = self._state.candidate(TwinCore(self._state.core.schema, nodes))
            for item in ids:
                candidate.remove(item)
            self._commit(candidate, ids)
            for item in ids:
                self._latest.pop(item, None)
            return ids

    def sync(self, source: str, schema: TwinSchema, entries: list[Discovery]):
        """仅首次发现时创建默认规则，后续同步尊重用户编辑、停用和删除。"""
        with self._lock:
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
        with self._lock:
            return self._state.rules.copy()

    def put_rule(self, rule: AlarmRule):
        with self._lock:
            candidate = self._state.candidate(self._state.core)
            candidate.put_rule(rule)
            self._commit(candidate, (), "rules")
            return rule

    def delete_rule(self, rule_id: str):
        with self._lock:
            if rule_id not in self._state.rules:
                raise Missing("告警规则不存在")
            candidate = self._state.candidate(self._state.core)
            candidate.drop_rule(rule_id)
            self._commit(candidate, (), "rules")

    def ingest(self, source: str, batch: dict[str, LatestValue]) -> int:
        """只更新本来源拥有的测点。完整验证后批量写入历史，返回跳过数量。"""
        with self._lock:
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
                    raise ValueError("该层级没有时序数据能力")
                self._state.signals[key].check_sample(sample)
                accepted[key] = sample
            if accepted:
                self.store.save_samples(self._state, accepted)
                self._latest.update(accepted)
                self._publish("samples")
            return len(batch) - len(accepted)

    def history(self, key: str, limit: int):
        with self._lock:
            return self.store.history(key, limit)

    def report(self, error: str | None):
        with self._lock:
            if self._error != error or not self._reported:
                self.store.upstream(error)
                self._reported = True
                self._error = error
                self._publish("status")

    def incidents(self):
        with self._lock:
            return self.store.incidents()

    def ack(self, alert_id: int):
        with self._lock:
            if not self.store.ack(alert_id):
                raise Missing("告警不存在")
            self._publish("ack")
