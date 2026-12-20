"""文件库与内存库共用的只读查询边界。"""

import sqlite3
from contextlib import closing
from pathlib import Path


class ReadOnlyQueries:
    def __init__(self, path, db, lock):
        self._uri = None if str(path) == ":memory:" else Path(path).resolve().as_uri() + "?mode=ro"
        self._memory = db if not self._uri else None
        self._lock = lock

    def _read(self, sql, args):
        if self._memory is not None:
            with self._lock:
                return self._memory.execute(sql, args).fetchall()
        with closing(sqlite3.connect(self._uri, uri=True, timeout=3)) as reader:
            return reader.execute(sql, args).fetchall()
