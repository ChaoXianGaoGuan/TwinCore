"""提交后通知。版本号只用于告知客户端重新取快照，慢客户端可跳过中间版本。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Change:
    revision: int
    kind: str
