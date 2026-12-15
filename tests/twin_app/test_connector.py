import json
from pathlib import Path
from twin_app.connectors.kuyuan import DEFAULT, translate


def test_real_directory(service):
    fixture = next(
        (Path(__file__).parents[2] / "docs/integrations").rglob("2026-10-30/twin.json")
    )
    tree = json.loads(fixture.read_text(encoding="utf8"))["data"]
    nodes = translate({"systems": tree["systems"][:1]}, DEFAULT)
    assert len(nodes) == 99
    assert sum(n.node.type_id == "signal" for n in nodes) == 86

    entries = translate(tree, DEFAULT)
    service.sync("kuyuan", DEFAULT, entries)
    snapshot = service.snapshot()
    assert len(snapshot["bindings"]) == len(entries)
    assert len(snapshot["rules"]) == 3
    assert all(snapshot["signals"][r.node_id].value_type == "boolean"
               for r in snapshot["rules"].values())
