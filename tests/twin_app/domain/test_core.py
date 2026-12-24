import pytest
from twin_app.domain.core import Group, TwinCore, TwinNode, Missing


def test_out_of_order_and_invalid_batch(example):
    core = TwinCore(example, groups={"g": Group(group_id="g", name="G")})
    root = TwinNode(node_id="a", name="A", type_id="system")
    child = TwinNode(node_id="b", name="B", type_id="module", group_id="g")
    assert core.changed([child, root]).group_members["g"] == ["b"]
    with pytest.raises(Missing):
        core.changed([root, child.model_copy(update={"group_id": "none"})])
    assert not core.nodes
