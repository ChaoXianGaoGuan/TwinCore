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
        """准备采集线程和目录缓存，实际启动由应用生命周期控制。"""
        self.service = service
        self.settings = settings
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="kuyuan-poll")
        self.next_refresh = 0
        self.schema = None
        self.nodes = []

    def step(self, client: KuyuanClient):
        """按需刷新目录，再采集并提交读数。网络请求在服务锁外执行。"""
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
        """执行一轮采集，失败时报告错误并安排下轮重新发现目录。"""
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
        """复用同一个上游客户端轮询，等待期间收到停止信号即可退出。"""
        with KuyuanClient(self.settings.url, self.settings.token) as client:
            while not self.stop.is_set():
                self.poll_once(client)
                self.stop.wait(self.settings.interval)

    def start(self):
        """启用采集时启动后台线程，离线运行时清除上次遗留的上游故障。"""
        if self.settings.enabled:
            self.thread.start()
        else:
            self.service.report(None)

    def close(self):
        """通知采集线程停止并等待其退出，确保关闭数据库后不再有采集写入。"""
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join()
