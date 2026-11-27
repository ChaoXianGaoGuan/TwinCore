import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


from elementary.services.kuyuan_catalog import normalize_legacy_catalog as normalize_catalog


class CatalogStore:
    """SQLite only contains catalog metadata and versioned overview settings."""

    def __init__(self, path: Path, namespace: str = "test"):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self.namespace = path, namespace
        with self.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS documents (namespace TEXT, key TEXT, value TEXT, "
                "PRIMARY KEY(namespace,key))"
            )

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def get(self, key, default=None):
        with self.connect() as db:
            row = db.execute(
                "SELECT value FROM documents WHERE namespace=? AND key=?", (self.namespace, key)
            ).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO documents VALUES(?,?,?)",
                (self.namespace, key, json.dumps(value, ensure_ascii=False)),
            )

    def read(self):
        return self.get(
            "catalog", {"system": {"name": "酷原数字孪生"}, "modules": [], "devices": [], "points": []}
        )

    def sync(self, catalog):
        for collection in ("modules", "devices", "points"):
            catalog[collection] = [{**item, "active": True} for item in catalog[collection]]
            if len(catalog[collection]) > 5000:
                raise ValueError("目录超过 5000 项保护上限")
        self.put("catalog", catalog)
        return catalog

    def overview(self):
        return self.get("overview", {"version": 0, "pointIds": []})

    def save_overview(self, version, point_ids):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT value FROM documents WHERE namespace=? AND key='overview'", (self.namespace,)
            ).fetchone()
            current = json.loads(row[0]) if row else {"version": 0}
            if current["version"] != version:
                raise ValueError("配置已被其他窗口更新，请重新加载后保存")
            value = {"version": version + 1, "pointIds": point_ids}
            db.execute(
                "INSERT OR REPLACE INTO documents VALUES(?,?,?)",
                (self.namespace, "overview", json.dumps(value)),
            )
        return value
