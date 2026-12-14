"""无状态告警判断。数据库在写入同一事务内对持续异常去重，恢复后允许再次触发。"""

from .core import LatestValue, TwinNode


def connection(node: TwinNode) -> str | None:
    if node.missing:
        return f"{node.name} 已从上游目录消失"
    if node.online is False:
        return f"{node.name} 离线"
    return None


def observation(node: TwinNode, sample: LatestValue) -> str | None:
    if sample.quality != "good":
        return f"{node.name} 数据异常 · {sample.quality}"
    if node.alarm_when_false and sample.value is False:
        return f"{node.name} 失锁"
    return None
