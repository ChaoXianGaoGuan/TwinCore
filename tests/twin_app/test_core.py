import pytest
from twin_app.core import TwinCore, TwinNode, Missing
from twin_app.connectors.kuyuan import DEFAULT


def test_out_of_order_and_invalid_batch():
    core = TwinCore(DEFAULT)
    root = TwinNode(node_id="a", name="A", type_id="system")
    child = TwinNode(node_id="b", name="B", type_id="module", parent_id="a")
    assert core.changed([child, root]).subtree("a") == ["a", "b"]
    with pytest.raises(Missing):
        core.changed([root, child.model_copy(update={"parent_id": "none"})])
    assert not core.nodes
