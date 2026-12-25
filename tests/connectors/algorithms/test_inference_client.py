"""模拟第三方推理服务的传输失败。错误信息不能带回响应正文或地址中的敏感细节。"""

from contextlib import contextmanager

import httpx
import pytest

from connectors.algorithms.client import infer


class Response:
    def __init__(self, chunks, status=200):
        self.status_code = status
        self.chunks = chunks

    def iter_raw(self):
        return iter(self.chunks)


URL = "http://127.0.0.1:9022/predict"


@pytest.mark.parametrize("response,reason", [
    (Response([b"private"], 302), "HTTP 302"),
    (Response([b"private"], 500), "HTTP 500"),
    (Response([b"private"]), "有效 JSON"),
    (Response([b"\xff"]), "有效 JSON"),
    (httpx.ReadTimeout("private"), "超时"),
    (httpx.ConnectError("private"), "连接"),
])
def test_http_failure_is_not_retried(monkeypatch, response, reason):
    sent = []

    @contextmanager
    def fake(method, url, **kwargs):
        sent.append((method, url))
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        assert kwargs["headers"]["Accept-Encoding"] == "identity"
        assert kwargs["timeout"] == 2
        if isinstance(response, Exception):
            raise response
        yield response

    monkeypatch.setattr(httpx, "stream", fake)
    with pytest.raises(ValueError, match=reason) as error:
        infer(URL, {}, 2)
    assert "private" not in str(error.value)
    assert sent == [("POST", URL)]


def test_deadline_across_chunks(monkeypatch):
    from types import SimpleNamespace
    from connectors.algorithms import client

    @contextmanager
    def fake(*args, **kwargs):
        yield Response([b'{"outputs":', b'{"value":2}}'])

    times = iter([10, 11, 12.1])
    monkeypatch.setattr(httpx, "stream", fake)
    monkeypatch.setattr(client, "time", SimpleNamespace(monotonic=lambda: next(times)))
    with pytest.raises(ValueError, match="超时"):
        infer(URL, {}, 2)


def test_oversized_reply_is_blocked(monkeypatch):
    @contextmanager
    def fake(*args, **kwargs):
        yield Response([bytes(1024 * 1024)] * 33)

    monkeypatch.setattr(httpx, "stream", fake)
    with pytest.raises(ValueError, match="32 MiB"):
        infer(URL, {}, 2)
