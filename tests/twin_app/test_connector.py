import json
from pathlib import Path
from twin_app.connectors.kuyuan import DEFAULT, translate


def test_real_directory():
    fixture = next(
        (Path(__file__).parents[2] / "docs/integrations").rglob("2026-10-30/twin.json")
    )
    tree = json.loads(fixture.read_text(encoding="utf8"))["data"]
    nodes = translate({"systems": tree["systems"][:1]}, DEFAULT)
    assert len(nodes) == 99
    assert sum(n.type_id == "signal" for n in nodes) == 86
