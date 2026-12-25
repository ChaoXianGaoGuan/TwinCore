"""酷原目录与批量读数共用的协议校验。上报工作台时只发送固定诊断。"""


class IncompleteResponse(ValueError):
    report = "上游目录或批量响应不完整"


class SignalMismatch(ValueError):
    report = "上游测点单位或类型与绑定不一致"


def check_count(raw, field, actual):
    """旧目录可省略统计字段。显式声明的数量必须与实际内容完全相符。"""
    if field in raw and (type(raw[field]) is not int or raw[field] != actual):
        raise IncompleteResponse(f"{field} 与实际数量 {actual} 不一致")


def check_endpoints(raw, devices):
    """端点按设备条目计数。相同资产可有多个端点，空资产标识各按独立设备计。"""
    total = len(devices)
    check_count(raw, "endpointCount", total)
    if "physicalDeviceCount" in raw:
        physical = set()
        for device in devices:
            asset = device.get("assetId")
            if isinstance(asset, (list, dict)):
                raise IncompleteResponse("设备 assetId 格式无效")
            physical.add(("asset", asset) if asset else ("device", device["deviceId"]))
        check_count(raw, "physicalDeviceCount", len(physical))
    if "connection" in raw:
        summary = raw["connection"]
        if not isinstance(summary, dict):
            raise IncompleteResponse("目录 connection 必须为对象")
        connected = sum(device["connectionState"] == "running" for device in devices)
        check_count(summary, "total", total)
        check_count(summary, "connected", connected)
        state = "disconnected" if not connected else "connected" if connected == total else "partial"
        if summary.get("state", state) != state:
            raise IncompleteResponse("目录 connection.state 与端点在线状态不一致")


def signal_spec(raw, bound=None):
    """只对新测点使用默认值。已有绑定允许省略元数据，显式空单位仍必须匹配。"""
    sid = raw["signalId"]
    default = "waveform" if raw.get("dataType") == "waveform" else "number"
    kind = raw.get("valueType", bound["value_type"] if bound else default)
    unit = raw.get("unit", bound["unit"] if bound else "")
    wire = "waveform" if kind == "waveform" else "scalar"
    if kind not in ("number", "boolean", "string", "waveform") or raw.get("dataType", wire) != wire:
        raise SignalMismatch(f"{sid} 的 dataType 和 valueType 不匹配或不支持")
    if not isinstance(unit, str):
        raise SignalMismatch(f"{sid} 的 unit 必须为字符串")
    if bound and (kind, unit) != (bound["value_type"], bound["unit"]):
        raise SignalMismatch(f"{sid} 上游为 {kind} {unit!r}，工作台为 {bound['value_type']} {bound['unit']!r}")
    return dict(value_type=kind, unit=unit)


def scalar_quality(item, bound):
    """成功项仍可能带异常质量。先校验整批标量，避免错误类型在连接状态提交后才被发现。"""
    quality = item.get("quality", "good")
    if quality not in ("good", "bad", "stale", "unavailable") or type(item.get("stale", False)) is not bool:
        raise IncompleteResponse(f"{item['signalId']} 读数质量字段无效")
    if item.get("stale"):
        quality = "stale"
    value = item.get("value")
    if bound is not None:
        signal_spec(item, bound)
        types = {"number": (float, int), "boolean": (bool,), "string": (str,)}
        if value is not None and type(value) not in types.get(bound["value_type"], ()):
            raise SignalMismatch(f"{item['signalId']} 读数类型与工作台不符")
    if quality == "good" and value is None:
        raise IncompleteResponse(f"{item['signalId']} 正常响应缺少读数")
    return quality


def checked_items(requested, items):
    """响应顺序可变。只有明确的 ok=false 才代表单点失败，缺项不能冒充缺测。"""
    if not isinstance(items, list):
        raise IncompleteResponse("上游批量响应缺少 items 列表")
    expected = set(requested)
    result = {}
    for item in items:
        if not isinstance(item, dict) or type(item.get("ok")) is not bool:
            raise IncompleteResponse("上游批量响应项缺少有效的 ok 标志")
        sid = item.get("signalId")
        if not isinstance(sid, str) or sid not in expected or sid in result:
            raise IncompleteResponse("上游批量响应含未请求或重复的 signalId")
        result[sid] = item
    if result.keys() != expected:
        raise IncompleteResponse(f"上游批量响应缺少 {len(expected) - len(result)} 项")
    return result
