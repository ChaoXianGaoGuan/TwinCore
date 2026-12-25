"""仅允许应用已批准的本机推理地址，不继承代理、凭据或重定向。"""

import json
import re
import time

import httpx


def infer(endpoint: str, payload: dict, timeout_s: float) -> dict:
    """限制一次响应的体积，错误消息不回显第三方响应或请求数据。"""
    if not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/[a-zA-Z0-9_/-]+", endpoint):
        raise ValueError("仅支持本机算法服务")
    deadline = time.monotonic() + timeout_s
    try:
        with httpx.stream("POST", endpoint, json=payload, timeout=timeout_s,
                          follow_redirects=False, trust_env=False, headers={"Accept-Encoding": "identity"}) as response:
            if response.status_code != 200:
                raise ValueError(f"算法服务返回 HTTP {response.status_code}")
            buf = bytearray()
            for chunk in response.iter_raw():
                if time.monotonic() > deadline:
                    raise ValueError("算法服务响应超时")
                if len(buf) + len(chunk) > 32 * 1024 * 1024:
                    raise ValueError("算法返回内容超过 32 MiB")
                buf.extend(chunk)
            return json.loads(buf)
    except httpx.TimeoutException as exc:
        raise ValueError("算法服务响应超时") from exc
    except httpx.HTTPError as exc:
        raise ValueError("无法连接本机算法服务，请检查端口和服务状态") from exc
    except (json.JSONDecodeError, UnicodeError, RecursionError) as exc:
        raise ValueError("算法服务未返回有效 JSON") from exc
