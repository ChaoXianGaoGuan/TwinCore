"""
酷原 (Kuyuan) v2.1 设备 API 客户端。

职责非常单一：
- 输入：你想查什么（健康状态、设备目录树、一组测点 ID）
- 输出：已经解包好的 Python 字典 / 列表（自动带上 Bearer 令牌、自动分批、清晰报错）
"""

from __future__ import annotations

from typing import Any
import httpx


class KuyuanApiError(RuntimeError):
    """封装底层 API 返回的业务错误（如 401/403/409/429），方便排查。"""

    def __init__(self, status_code: int, code: str, message: str, request_id: str = ""):
        self.status_code = status_code
        self.code = code
        self.message = message
        self.request_id = request_id
        super().__init__(f"HTTP {status_code} [{code}]: {message} (requestId={request_id})")


class KuyuanClient:
    """面向酷原 v2.1 API（本地模拟器或真机 8871）的轻量同步客户端。"""

    MAX_BATCH_SIZE = 50      # 协议规定：单次批量查询最多 50 个 signalId
    MAX_IDS_LENGTH = 2000    # 协议规定：逗号拼接后的 ids 总长度不超过 2000 字符

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8790",
        token: str = "simulator-read-token",
        timeout: float = 5.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(base_url=self.base_url, headers=headers, timeout=timeout)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> KuyuanClient:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _get_data(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """发送 GET 请求，检查错误并解包 v2 统一信封里的 data 字段。"""
        resp = self._http.get(path, params=params)
        request_id = resp.headers.get("X-Request-ID", "")

        if resp.status_code >= 400:
            try:
                err = resp.json().get("error", {})
                code = err.get("code", "http_error")
                msg = err.get("message", resp.text)
            except ValueError:
                code, msg = "http_error", resp.text
            raise KuyuanApiError(resp.status_code, code, msg, request_id)

        payload = resp.json()
        return payload.get("data", payload)

    def get_health(self) -> dict[str, Any]:
        """1. 查询底层服务与设备总体健康状态。"""
        return self._get_data("/api/v2/health")

    def get_twin_tree(self) -> dict[str, Any]:
        """2. 动态拉取四级目录树：systems -> modules -> devices -> signals。"""
        return self._get_data("/api/v2/twin")

    def _chunk_signal_ids(self, unique_ids: list[str]) -> list[list[str]]:
        """同时满足“每批 <= 50 个”且“逗号拼接总长度 <= 2000 字符”两个边界条件。"""
        batches: list[list[str]] = []
        current: list[str] = []
        current_len = 0

        for sig_id in unique_ids:
            if len(sig_id) > self.MAX_IDS_LENGTH:
                raise ValueError(f"单个 signalId 长度超过协议上限 {self.MAX_IDS_LENGTH}: {sig_id}")
            added_len = len(sig_id) if not current else len(sig_id) + 1  # +1 是逗号
            if current and (
                len(current) >= self.MAX_BATCH_SIZE
                or current_len + added_len > self.MAX_IDS_LENGTH
            ):
                batches.append(current)
                current = [sig_id]
                current_len = len(sig_id)
            else:
                current.append(sig_id)
                current_len += added_len

        if current:
            batches.append(current)
        return batches

    def get_signals(self, signal_ids: list[str]) -> list[dict[str, Any]]:
        """3. 批量读取测点当前值（自动去重，并同时按个数与字符长度上限分批）。"""
        unique_ids = list(dict.fromkeys(s for s in signal_ids if s))
        if not unique_ids:
            return []

        results: list[dict[str, Any]] = []
        for batch in self._chunk_signal_ids(unique_ids):
            data = self._get_data("/api/v2/signals", params={"ids": ",".join(batch)})
            results.extend(data.get("items", []))
        return results


def _demo() -> None:
    """直接运行本文件时的“量纲检查”：连上本机模拟器，打印设备树与部分实时读数。"""
    with KuyuanClient() as client:
        health = client.get_health()
        dev = health.get("devices", {})
        print(f"[健康检查] status={health.get('status')} | 在线设备={dev.get('online')}/{dev.get('total')}")

        tree = client.get_twin_tree()
        sample_signal_ids: list[str] = []

        print("\n[四级设备目录]")
        for system in tree.get("systems", []):
            print(f"- 系统: {system['name']} ({system['systemId']})")
            for module in system.get("modules", []):
                print(f"  ├─ 模块: {module['name']} ({module['moduleId']})")
                for device in module.get("devices", []):
                    sigs = device.get("signals", [])
                    print(
                        f"  │  └─ 设备: {device['displayName']} "
                        f"[{device['connectionState']}] ({len(sigs)} 个测点)"
                    )
                    # 动态挑几个标量测点（优先挑锁定状态/温度/功率）用于下面演示读取
                    for s in sigs:
                        if s.get("dataType") == "scalar" and len(sample_signal_ids) < 10:
                            sample_signal_ids.append(s["signalId"])

        print(f"\n[实时批量读取前 {len(sample_signal_ids)} 个标量测点]")
        for item in client.get_signals(sample_signal_ids):
            if item.get("ok"):
                unit = item.get("unit") or ""
                print(
                    f"  {item['signalId']:32s} = {str(item.get('value')):10s} {unit:4s} "
                    f"| quality={item.get('quality')} | stale={item.get('stale')}"
                )
            else:
                print(f"  {item['signalId']:32s} = <不可用: {item.get('error', {}).get('code')}>")


if __name__ == "__main__":
    _demo()
