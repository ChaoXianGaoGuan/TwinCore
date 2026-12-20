import pytest
from twin_app.domain.ontology import TwinSchema


@pytest.mark.parametrize(
    "entity_types",
    [
        [{"type_id": "x", "name": " "}],
        [{"type_id": "x", "name": "X"}] * 2,
        [{"type_id": "x", "name": "X", "parent_id": "x"}],
        [{"type_id": "x", "name": "X", "capabilities": {"timeseries_signal": "unknown"}}],
        [{"type_id": "x", "name": "X", "capabilities": ["timeseries_signal"]}],
    ],
)
def test_invalid_entity_types(entity_types):
    with pytest.raises(ValueError):
        TwinSchema(name="结构", entity_types=entity_types)
