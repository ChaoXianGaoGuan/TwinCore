"""不改变资源本身的 JSON 结构，按客户端读到的模型和结构版本提交。"""

from typing import Annotated

from fastapi import Depends, Query

from ..domain.ontology import Name


def _expected_model(model_id: Name | None = None, revision: int | None = Query(None, ge=0)):
    if model_id is None and revision is None:
        return None
    return model_id, revision


ExpectedModel = Annotated[tuple[str, int] | None, Depends(_expected_model)]
