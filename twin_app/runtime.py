"""单个后台线程负责同步。线程退出后才可关闭其使用的 HTTP 客户端和 SQLite。"""

import logging
import threading
import time

from .config import Settings
from .connectors import kuyuan
from .connectors.kuyuan_client import KuyuanClient
from .service import TwinService


class Runtime:
    def __init__(self, service: TwinService, settings: Settings):
        self.service = service
        self.settings = settings
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="kuyuan-poll")
        self.next_refresh = 0
        self.schema = None
        self.nodes = []

    def step(self, client: KuyuanClient):
        """网络请求不占用服务锁，目录提交时由服务再次检查模板。"""
        schema = self.service.template()
        if self.schema != schema or time.monotonic() >= self.next_refresh:
            kuyuan.check_schema(schema)
            nodes = kuyuan.translate(client.get_twin_tree(), schema)
            self.service.sync(kuyuan.SOURCE, schema, nodes)
            self.schema, self.nodes = schema, nodes
            self.next_refresh = time.monotonic() + self.settings.refresh
        samples = kuyuan.collect(client, self.nodes)
        self.service.ingest(kuyuan.SOURCE, samples)
        self.service.report(None)

    def poll_once(self, client: KuyuanClient):
        """单次失败不清空结构；下次先刷新目录再恢复采样。"""
        try:
            self.step(client)
        except Exception as exc:
            self.next_refresh = 0
            logging.exception("酷原采集失败，将重试")
            try:
                self.service.report(f"酷原采集失败：{exc}")
            except Exception:
                logging.exception("无法记录上游异常")

    def run(self):
        with KuyuanClient(self.settings.url, self.settings.token) as client:
            while not self.stop.is_set():
                self.poll_once(client)
                self.stop.wait(self.settings.interval)

    def start(self):
        if self.settings.enabled:
            self.thread.start()
        else:
            self.service.report(None)

    def close(self):
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join()
