"""
轻量化本地存储模块（基于 Python 自带 SQLite，零额外依赖）。

职责非常单一，只维护 2 张表：
1. signal_samples : 测点历史采样记录（用于画历史曲线、排查漂移）
2. alerts         : 告警记录（用于记录失锁、离线、超阈值等异常事件）
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Sequence


class TwinStore:
    """面向监控历史曲线与告警记录的轻量 SQLite 存储。"""

    def __init__(self, db_path: str | Path = "runtime_data/twin_app/history.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False 方便 FastAPI 后台采集线程与接口读取线程共用连接；
        # 同时配一把线程锁 _lock，确保多线程同时读写时不会发生事务交错冲突。
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> TwinStore:
        return self
 
    def __exit__(self, *args: Any) -> None:
        self.close()

    def _init_schema(self) -> None:
        """建表与建索引；开启 WAL 模式避免“边写边读”互相卡锁。"""
        self._conn.executescript(
            """
            PRAGMA journal_mode = WAL;
            PRAGMA synchronous = NORMAL;

            CREATE TABLE IF NOT EXISTS signal_samples (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                signal_id  TEXT    NOT NULL,
                device_id  TEXT    NOT NULL,
                ts         REAL    NOT NULL,
                source_at  TEXT,
                value_num  REAL,
                value_type TEXT    NOT NULL,
                quality    TEXT    NOT NULL,
                stale      INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_samples_signal_ts
                ON signal_samples (signal_id, ts);

            CREATE TABLE IF NOT EXISTS alerts (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                ts           REAL    NOT NULL,
                level        TEXT    NOT NULL,
                device_id    TEXT    NOT NULL,
                signal_id    TEXT    NOT NULL,
                code         TEXT    NOT NULL,
                message      TEXT    NOT NULL,
                acknowledged INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_alerts_ts
                ON alerts (ts DESC);

            -- 第 3 张表：保存用户当前生效的类型模板骨架与外部数据源映射（单行配置，重启不丢失）
            CREATE TABLE IF NOT EXISTS schema_config (
                id           INTEGER PRIMARY KEY CHECK (id = 1),
                schema_json  TEXT NOT NULL,
                mapping_json TEXT NOT NULL,
                updated_at   REAL NOT NULL
            );

            -- 第 4 张表：持久化中枢里的具体对象节点（支持无酷原离线建对象，重启后自动恢复）
            CREATE TABLE IF NOT EXISTS nodes (
                node_id         TEXT PRIMARY KEY,
                type_id         TEXT NOT NULL,
                name            TEXT NOT NULL,
                parent_id       TEXT,
                attributes_json TEXT NOT NULL,
                updated_at      REAL NOT NULL
            );
            """
        )

    @staticmethod
    def _extract_numeric(item: dict[str, Any]) -> tuple[float | None, str]:
        """把标量读数统一转成可画图的浮点数（True->1.0, False->0.0），同时保留原类型。"""
        if not item.get("ok"):
            return None, "unavailable"
        val = item.get("value")
        # 注意：Python 里 bool 是 int 的子类，必须先判断 bool！
        if isinstance(val, bool):
            return (1.0 if val else 0.0), "boolean"
        if isinstance(val, (int, float)):
            return float(val), "number"
        if item.get("dataType") == "waveform":
            return None, "waveform"
        return None, "unknown"

    def save_samples(self, items: list[dict[str, Any]], collected_at: float | None = None) -> int:
        """1. 批量写入 KuyuanClient.get_signals() 返回的一批测点快照。"""
        if not items:
            return 0
        ts = time.time() if collected_at is None else float(collected_at)
        rows = []
        for item in items:
            signal_id = item.get("signalId", "")
            if not signal_id:
                continue
            device_id = item.get("deviceId") or signal_id.split(":", 1)[0]
            value_num, value_type = self._extract_numeric(item)
            quality = item.get("quality", "good") if item.get("ok") else "unavailable"
            stale = 1 if item.get("stale") else 0
            rows.append((signal_id, device_id, ts, item.get("at"), value_num, value_type, quality, stale))

        with self._lock, self._conn:
            self._conn.executemany(
                """
                INSERT INTO signal_samples
                    (signal_id, device_id, ts, source_at, value_num, value_type, quality, stale)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        return len(rows)

    def query_history(
        self,
        signal_id: str,
        since_ts: float | None = None,
        until_ts: float | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """2. 按时间范围查询某个测点的历史曲线（按时间正序返回最新 limit 条）。"""
        clauses = ["signal_id = ?"]
        params: list[Any] = [signal_id]
        if since_ts is not None:
            clauses.append("ts >= ?")
            params.append(float(since_ts))
        if until_ts is not None:
            clauses.append("ts <= ?")
            params.append(float(until_ts))
        params.append(max(1, int(limit)))

        where_sql = " AND ".join(clauses)
        # 先倒序取最新的 limit 条，再翻回正序，保证画曲线时永远看到最近窗口
        with self._lock:
            cur = self._conn.execute(
                f"""
                SELECT ts, source_at, value_num, value_type, quality, stale
                FROM (
                    SELECT ts, source_at, value_num, value_type, quality, stale
                    FROM signal_samples
                    WHERE {where_sql}
                    ORDER BY ts DESC
                    LIMIT ?
                )
                ORDER BY ts ASC
                """,
                params,
            )
            rows = cur.fetchall()
        return [
            {
                "ts": row["ts"],
                "sourceAt": row["source_at"],
                "value": (bool(row["value_num"]) if row["value_type"] == "boolean" and row["value_num"] is not None else row["value_num"]),
                "valueType": row["value_type"],
                "quality": row["quality"],
                "stale": bool(row["stale"]),
            }
            for row in rows
        ]

    def add_alert(
        self,
        level: str,
        device_id: str,
        signal_id: str,
        code: str,
        message: str,
        ts: float | None = None,
    ) -> int:
        """3. 写入一条告警记录，返回自增告警 ID。"""
        now = time.time() if ts is None else float(ts)
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO alerts (ts, level, device_id, signal_id, code, message)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (now, level, device_id, signal_id, code, message),
            )
            return int(cur.lastrowid)

    def list_alerts(self, limit: int = 50, only_unacked: bool = False) -> list[dict[str, Any]]:
        """4. 查询最近的告警记录（最新在前）。"""
        where_sql = "WHERE acknowledged = 0" if only_unacked else ""
        with self._lock:
            cur = self._conn.execute(
                f"""
                SELECT id, ts, level, device_id, signal_id, code, message, acknowledged
                FROM alerts
                {where_sql}
                ORDER BY ts DESC, id DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            )
            rows = cur.fetchall()
        return [
            {
                "id": row["id"],
                "ts": row["ts"],
                "level": row["level"],
                "deviceId": row["device_id"],
                "signalId": row["signal_id"],
                "code": row["code"],
                "message": row["message"],
                "acknowledged": bool(row["acknowledged"]),
            }
            for row in rows
        ]

    def ack_alert(self, alert_id: int) -> bool:
        """5. 确认（消除）一条告警。"""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE alerts SET acknowledged = 1 WHERE id = ? AND acknowledged = 0",
                (int(alert_id),),
            )
            return cur.rowcount > 0

    def prune_old_samples(self, keep_seconds: float = 7 * 86400) -> int:
        """6. 清理超过保留期的旧采样数据，防止数据库文件无限膨胀。"""
        cutoff = time.time() - float(keep_seconds)
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM signal_samples WHERE ts < ?", (cutoff,))
            return cur.rowcount

    def save_schema_config(self, schema_dict: dict[str, Any], mapping: dict[str, str]) -> None:
        """7. 持久化当前生效的类型模板与酷原映射配置（覆盖保存 id=1 这一行）。"""
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO schema_config (id, schema_json, mapping_json, updated_at)
                VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    schema_json  = excluded.schema_json,
                    mapping_json = excluded.mapping_json,
                    updated_at   = excluded.updated_at
                """,
                (json.dumps(schema_dict, ensure_ascii=False), json.dumps(mapping, ensure_ascii=False), now),
            )

    def load_schema_config(self) -> tuple[dict[str, Any], dict[str, str]] | None:
        """8. 读取已保存的类型模板与映射；若尚未自定义则返回 None（由上层回退到默认酷原模板）。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT schema_json, mapping_json FROM schema_config WHERE id = 1"
            ).fetchone()
        if not row:
            return None
        return json.loads(row["schema_json"]), json.loads(row["mapping_json"])

    def save_node(
        self,
        node_id: str,
        type_id: str,
        name: str,
        parent_id: str | None,
        attributes: dict[str, Any],
        updated_at: float | None = None,
    ) -> None:
        """9. 持久化单个中枢对象节点（存在则更新，不存在则插入）。"""
        now = time.time() if updated_at is None else float(updated_at)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO nodes (node_id, type_id, name, parent_id, attributes_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    type_id         = excluded.type_id,
                    name            = excluded.name,
                    parent_id       = excluded.parent_id,
                    attributes_json = excluded.attributes_json,
                    updated_at      = excluded.updated_at
                """,
                (node_id, type_id, name, parent_id, json.dumps(attributes, ensure_ascii=False), now),
            )

    def save_nodes_batch(
        self,
        nodes: Sequence[dict[str, Any]],
        updated_at: float | None = None,
    ) -> int:
        """9b. 批量持久化多个中枢对象节点（1 次事务完成，避免目录同步触发 I/O 风暴）。"""
        if not nodes:
            return 0
        now = time.time() if updated_at is None else float(updated_at)
        rows = [
            (
                str(n["nodeId"]),
                str(n["typeId"]),
                str(n["name"]),
                n.get("parentId"),
                json.dumps(n.get("attributes") or {}, ensure_ascii=False),
                now,
            )
            for n in nodes
        ]
        with self._lock, self._conn:
            self._conn.executemany(
                """
                INSERT INTO nodes (node_id, type_id, name, parent_id, attributes_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    type_id         = excluded.type_id,
                    name            = excluded.name,
                    parent_id       = excluded.parent_id,
                    attributes_json = excluded.attributes_json,
                    updated_at      = excluded.updated_at
                """,
                rows,
            )
        return len(rows)

    def delete_nodes(self, node_ids: list[str] | tuple[str, ...]) -> int:
        """10. 从 nodes 表删除指定对象（绝不动 signal_samples 和 alerts 里的历史审计记录）。"""
        if not node_ids:
            return 0
        placeholders = ",".join("?" for _ in node_ids)
        with self._lock, self._conn:
            cur = self._conn.execute(f"DELETE FROM nodes WHERE node_id IN ({placeholders})", list(node_ids))
            return cur.rowcount

    def clear_nodes(self) -> None:
        """11. 切换不兼容类型模板时清空旧对象表（历史曲线和告警表原封不动保留）。"""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM nodes")

    def load_nodes(self) -> list[dict[str, Any]]:
        """12. 启动恢复时读取全部持久化对象节点（按父子拓扑序返回，保证父节点永远在子节点之前）。"""
        with self._lock:
            rows = self._conn.execute(
                "SELECT node_id, type_id, name, parent_id, attributes_json FROM nodes ORDER BY rowid ASC"
            ).fetchall()
        raw_nodes = [
            {
                "nodeId": row["node_id"],
                "typeId": row["type_id"],
                "name": row["name"],
                "parentId": row["parent_id"],
                "attributes": json.loads(row["attributes_json"]),
            }
            for row in rows
        ]

        children: dict[str | None, list[dict[str, Any]]] = {}
        for node in raw_nodes:
            children.setdefault(node["parentId"], []).append(node)

        ordered: list[dict[str, Any]] = []
        visited: set[str] = set()
        queue: deque[dict[str, Any]] = deque(children.get(None, []))
        while queue:
            node = queue.popleft()
            nid = node["nodeId"]
            if nid in visited:
                continue
            visited.add(nid)
            ordered.append(node)
            queue.extend(children.get(nid, []))

        # 孤儿节点或异常残余按原 rowid 顺序附在末尾，便于上层恢复逻辑记录 warning
        for node in raw_nodes:
            if node["nodeId"] not in visited:
                ordered.append(node)
        return ordered


def _demo() -> None:
    """量纲检查：从本地模拟器连采 3 次，写入临时 SQLite，再查历史曲线和告警验证。"""
    from twin_app.client import KuyuanClient

    demo_db = Path("runtime_data/twin_app/demo_check.db")
    if demo_db.exists():
        demo_db.unlink()

    target_ids = ["2-1544.amp:amp_current_power", "precilock-com5:is_lock"]
    with KuyuanClient() as client, TwinStore(demo_db) as store:
        for round_idx in range(1, 4):
            items = client.get_signals(target_ids)
            saved = store.save_samples(items)
            print(f"[第 {round_idx} 次采集] 写入 {saved} 条样本")
            time.sleep(0.3)

        print("\n[回查历史曲线: 2-1544.amp:amp_current_power]")
        for pt in store.query_history("2-1544.amp:amp_current_power", limit=10):
            print(f"  ts={pt['ts']:.2f} | value={pt['value']} | quality={pt['quality']}")

        print("\n[回查布尔测点: precilock-com5:is_lock]")
        for pt in store.query_history("precilock-com5:is_lock", limit=10):
            print(f"  ts={pt['ts']:.2f} | value={pt['value']!r} ({pt['valueType']})")

        aid = store.add_alert("critical", "precilock-com5", "precilock-com5:is_lock", "unlock", "演练：840 PreciLock 失锁")
        print(f"\n[告警测试] 新增告警 id={aid}, 未确认数={len(store.list_alerts(only_unacked=True))}")
        store.ack_alert(aid)
        print(f"[告警确认] 确认后未确认数={len(store.list_alerts(only_unacked=True))}")


if __name__ == "__main__":
    _demo()
