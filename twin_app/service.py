"""应用唯一写入口。结构检查、持久化和发布在同一临界区完成，锁内没有网络请求。

服务持有核心快照。提交失败沿调用栈返回，客户端只会看到已提交状态。
手工编辑仅限人工节点，外部同步只处理其名下的节点。
"""

import threading
from uuid import uuid4

from .core import Conflict, LatestValue, Missing, TwinCore, TwinNode
from .events import Change
from .ontology import TwinSchema
from .store import TwinStore


class TwinService:
    def __init__(self, store: TwinStore, default: TwinSchema):
        self.store = store
        self._lock = threading.RLock()
        self._core = store.restore(default)
        self._latest = {}
        for key in self._core.nodes:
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
                template=self._core.schema,
                nodes=list(self._core.nodes.values()),
                latest=self._latest.copy(),
                revision=self.change.revision,
                structure_revision=self._structure_revision,
                error=self._error,
            )

    def template(self) -> TwinSchema:
        with self._lock:
            return self._core.schema

    def conflicts(self, schema: TwinSchema):
        with self._lock:
            return self._core.conflicts(schema)

    def update_schema(self, schema: TwinSchema):
        with self._lock:
            issues = self.conflicts(schema)
            if issues:
                raise Conflict("；".join(issues))
            candidate = TwinCore(schema, self._core.nodes)
            self.store.save_schema(schema)
            self._core = candidate
            self._publish("schema")

    def _write(self, batch: list[TwinNode]):
        if not batch:
            return
        candidate = self._core.changed(batch)
        self.store.save_nodes(batch)
        self._core = candidate
        self._publish("nodes")

    def create_node(
        self,
        *,
        type_id: str,
        name: str,
        parent_id: str | None = None,
        node_id: str | None = None,
        unit: str = "",
        value_type: str = "number",
    ) -> TwinNode:
        with self._lock:
            node = TwinNode(
                node_id=node_id or uuid4().hex,
                source="manual",
                type_id=type_id,
                name=name,
                parent_id=parent_id,
                unit=unit,
                value_type=value_type,
            )
            if node.node_id in self._core.nodes or self.store.retired(node.node_id):
                raise Conflict("该标识已使用或已封存")
            self._write([node])
            return node

    def _manual(self, key: str) -> TwinNode:
        node = self._core.get(key)
        if node.source != "manual":
            raise Conflict("外部同步节点由连接器维护")
        return node

    def rename(self, key: str, name: str):
        with self._lock:
            node = TwinNode.model_validate(
                {**self._manual(key).model_dump(), "name": name}
            )
            self._write([node])
            return node

    def preview(self, key: str):
        with self._lock:
            ids = self._core.subtree(key)
            return dict(ids=ids, structure_revision=self._structure_revision)

    def delete(self, key: str, revision: int):
        """预览后若树有变化，要求重新确认。采样刷新不影响删除预览。"""
        with self._lock:
            if revision != self._structure_revision:
                raise Conflict("结构已变化，请重新预览")
            ids = self._core.subtree(key)
            nodes = self._core.nodes.copy()
            for item in ids:
                self._manual(item)
                del nodes[item]
            candidate = TwinCore(self._core.schema, nodes)
            self.store.remove(ids)
            self._core = candidate
            for item in ids:
                self._latest.pop(item, None)
            self._publish("nodes")
            return ids

    def sync(self, source: str, schema: TwinSchema, nodes: list[TwinNode]):
        """只接收一次完整发现。缺失节点标记失联，永不自动删除子树。"""
        with self._lock:
            if schema != self._core.schema:
                raise Conflict("采集期间模板发生变化，请重试")
            if source == "manual" or any(n.source != source for n in nodes):
                raise Conflict("批次来源错误")
            seen = {n.node_id for n in nodes}
            if len(seen) != len(nodes):
                raise Conflict("外部目录中存在重复标识")
            if any(n.parent_id is not None and n.parent_id not in seen for n in nodes):
                raise Conflict("外部目录缺少父节点")
            changes = [n for n in nodes if self._core.nodes.get(n.node_id) != n]
            changes.extend(
                n.model_copy(update={"missing": True, "online": False})
                for n in self._core.nodes.values()
                if n.source == source and n.node_id not in seen and not n.missing
            )
            if any(
                self.store.retired(n.node_id)
                for n in changes
                if n.node_id not in self._core.nodes
            ):
                raise Conflict("上游标识与已封存节点冲突")
            self._write(changes)

    def ingest(self, source: str, batch: dict[str, LatestValue]) -> int:
        """只更新本来源拥有的测点。完整验证后批量写入历史，返回跳过数量。"""
        with self._lock:
            accepted = {}
            for key, sample in batch.items():
                if source != "manual" and key not in self._core.nodes:
                    continue
                node = self._core.get(key)
                if node.source != source:
                    raise Conflict("禁止跨来源写入")
                if node.missing:
                    continue
                self._core.check_value(key, sample)
                accepted[key] = sample
            if accepted:
                self.store.save_samples(self._core, accepted)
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
