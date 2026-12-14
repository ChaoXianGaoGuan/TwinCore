import pytest
from twin_app.ontology import TwinSchema


@pytest.mark.parametrize(
    "levels",
    [
        [],
        [{"type_id": "x", "name": " "}],
        [{"type_id": "x", "name": "X"}] * 2,
        [{"type_id": "x", "name": "X", "parent_id": "x"}],
        [{"type_id": "x", "name": "X", "capabilities": ["unknown"]}],
    ],
)
def test_invalid_levels(levels):
    with pytest.raises(ValueError):
        TwinSchema(name="结构", levels=levels)
