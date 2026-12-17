"""通用模型回归。覆盖模板迁移、索引恢复、连接器边界与关系约束。"""

import json
import sqlite3

import pytest

from twin_app.bootstrap import build_service
from twin_app.connectors.kuyuan import DEFAULT, translate
from twin_app.core import Conflict, Relation
from twin_app.ontology import TwinSchema


def template():
    return dict(name="实验室", levels=[
        dict(type_id="optic", name="镜片", properties=[
            dict(property_id="size", name="直径", value_type="number", unit="mm"),
            dict(property_id="enabled", name="启用", value_type="boolean"),
            dict(property_id="day", name="日期", value_type="date"),
            dict(property_id="color", name="颜色", value_type="enum", choices=["红", "蓝"]),
        ], capabilities=dict(timeseries_signal="optional", connection_status="optional")),
        dict(type_id="stand", name="支架", allowed_children=[]),
    ], relation_types=[dict(relation_type_id="mount", name="安装于",
                            source_types=["optic"], target_types=["stand"])])


def test_properties_migration(client):
    schema = template()
    assert client.put("/api/schema", json=schema).is_success
    node = dict(name="M", node_id="m", type_id="optic")
    for invalid in ({"size": True}, {"enabled": 1}, {"missing": 1}, {"day": "2026-02-29"}, {"color": "绿"}):
        assert client.post("/api/nodes", json=dict(node, properties=invalid)).status_code == 422
    values = dict(size=0, enabled=False, day="2026-12-16", color="蓝")
    assert client.post("/api/nodes", json=dict(node, properties=values)).is_success
    props = schema["levels"][0]["properties"]
    props[0]["name"] = "镜片直径"
    props.append(dict(property_id="extra", name="备注", value_type="text"))
    assert client.put("/api/schema", json=schema).is_success
    service = client.app.state.service
    assert service.store.restore(DEFAULT).property_values == {"m": values}
    for field, value in [("unit", "cm"), ("required", True)]:
        target = props[0 if field == "unit" else -1]
        old = target.get(field, False)
        target[field] = value
        assert client.put("/api/schema", json=schema).status_code == 409
        target[field] = old
    props.pop(0)
    preview = client.post("/api/schema/validate", json=schema).json()
    assert preview["removed"][0]["ids"] == ["m"]
    assert client.put("/api/schema", json=schema).status_code == 409
    values["size"] = 25.4
    assert client.patch("/api/nodes/m", json=dict(properties=values)).is_success
    params = dict(confirmation=preview["confirmation"])
    assert client.put("/api/schema", params=params, json=schema).status_code == 409
    preview = client.post("/api/schema/validate", json=schema).json()
    params["confirmation"] = preview["confirmation"]
    assert client.put("/api/schema", params=params, json=schema).is_success
    del values["size"]
    assert service.store.restore(DEFAULT).property_values == {"m": values}


def test_tree_and_relation_constraints(client):
    schema = template()
    assert client.put("/api/schema", json=schema).is_success
    for key, kind, parent in [("a","optic",None), ("b","optic","a"), ("c","stand",None)]:
        assert client.post("/api/nodes", json=dict(name=key, node_id=key, type_id=kind, parent_id=parent)).is_success
    for target in ["a","b","c"]:
        assert client.patch("/api/nodes/a", json=dict(parent_id=target)).status_code == 422
    assert client.patch("/api/nodes/b", json=dict(parent_id=None)).is_success
    url = "/api/relations/link"
    edge = dict(relation_id="link", relation_type_id="mount", source_id="b", target_id="a")
    assert client.put(url, json=edge).status_code == 422
    edge["target_id"] = "c"
    assert client.put(url, json=edge).is_success
    assert client.get("/api/nodes/b/relations?direction=out").json()[0]["target_id"] == "c"
    assert not client.get("/api/nodes/b/relations?direction=in").json()
    schema["relation_types"][0]["source_types"] = ["stand"]
    assert client.put("/api/schema", json=schema).status_code == 409
    schema["relation_types"][0].update(source_types=[], directed=False)
    assert client.put("/api/schema", json=schema).is_success
    assert client.get("/api/nodes/c/relations?direction=out").json()
    reverse = dict(edge, relation_id="dup", source_id="c", target_id="b")
    assert client.put("/api/relations/dup", json=reverse).status_code == 409
    service = client.app.state.service
    assert service.store.restore(DEFAULT).core.incoming["b"] == {"link"}
    preview = client.get("/api/nodes/b/delete-preview").json()
    assert preview["relations"] == ["link"]
    assert client.delete("/api/nodes/b", params=dict(revision=preview["structure_revision"])).is_success
    restored = service.store.restore(DEFAULT)
    assert not restored.core.relations and set(restored.core.roots()) == {"a","c"}


def test_capability_lifecycle(client):
    schema = template()
    assert client.put("/api/schema", json=schema).is_success
    assert client.post("/api/nodes", json=dict(node_id="m", name="镜片", type_id="optic")).is_success
    assert not client.get("/api/tree").json()["signals"]
    assert client.patch("/api/nodes/m", json=dict(signal={"unit":"V"}, connection=True)).is_success
    tree = client.get("/api/tree").json()
    assert tree["signals"]["m"]["unit"] == "V" and "m" in tree["connections"]
    assert client.patch("/api/nodes/m", json=dict(signal=False, connection=False)).is_success
    assert not client.get("/api/tree").json()["signals"]
    caps = schema["levels"][0]["capabilities"]
    caps["timeseries_signal"] = "required"
    assert client.put("/api/schema", json=schema).is_success
    assert client.patch("/api/nodes/m", json=dict(signal=False)).status_code == 422
    caps["timeseries_signal"] = "optional"
    assert client.put("/api/schema", json=schema).is_success
    assert client.post("/api/nodes/m/property", json=dict(value=1)).is_success
    assert client.patch("/api/nodes/m", json=dict(signal=False)).status_code == 409
    caps["external_binding"] = "required"
    assert client.put("/api/schema", json=schema).status_code == 409


def test_external_attributes_and_type_order(service):
    draft = DEFAULT.model_dump(mode="json")
    draft["levels"].reverse()
    draft["levels"].insert(0,template()["levels"][0])
    draft["levels"][-1]["properties"] = [dict(name="说明", property_id="note", value_type="text")]
    schema = TwinSchema.model_validate(draft)
    service.update_schema(schema)
    entries = translate({"systems":[dict(systemId="lab", modules=[])]}, schema)
    assert entries[0].node.type_id == "system"
    key = entries[0].node.node_id
    service.sync("kuyuan",schema,entries)
    service.edit_node(key,properties={"note":"保留"})
    with pytest.raises(Conflict):
        service.edit_node(key,parent_id=None)
    service.sync("kuyuan",schema,[])
    service.sync("kuyuan",schema,entries)
    assert service.store.restore(DEFAULT).property_values[key]["note"] == "保留"


def test_failure_rolls_back_model(service):
    schema = template()
    service.update_schema(TwinSchema.model_validate(schema))
    service.create_node(node_id="m", name="镜片", type_id="optic", properties={"size":10})
    service.create_node(node_id="h", name="支架", type_id="stand")
    service.change_relation("r", Relation(relation_id="r", relation_type_id="mount",
                                          source_id="m", target_id="h"))
    before = service.snapshot()
    service.store.db.execute("""CREATE TRIGGER fail BEFORE DELETE ON property_values
        BEGIN SELECT RAISE(ABORT,'failed'); END""")
    with pytest.raises(sqlite3.Error):
        service.delete("m", before["structure_revision"])
    assert service.snapshot() == before
    assert service.store.restore(DEFAULT).core.relations == before["relations"]

def test_previous_template_and_samples_survive_reopen(service):
    """直接恢复原版数组格式，验证实例身份与历史在模板扩展后保持不变。"""
    db = service.store.db
    legacy = dict(name="旧模板", levels=[
        dict(type_id="system", name="系统", capabilities=["run_operation"]),
        dict(type_id="signal", name="测点", capabilities=["timeseries_signal"]),
    ])
    with db:
        db.execute("UPDATE template SET body=?", (json.dumps(legacy),))
        db.execute("INSERT INTO instances VALUES('s',?)", (
            json.dumps(dict(node_id="s", type_id="signal", name="电流", parent_id="root")),))
        db.execute("INSERT INTO instances VALUES('root',?)", (
            json.dumps(dict(node_id="root", type_id="system", name="平台")),))
        db.execute("INSERT INTO signal_configs VALUES('s',?)", (json.dumps(dict(unit="A")),))
        db.execute("INSERT INTO samples(node,body) VALUES('s',?)",
                   (json.dumps(dict(value=0, collected_at=1)),))
    restored = build_service(service.store, DEFAULT)
    draft = restored.template().model_dump(mode="json")
    assert draft["levels"][0]["run_operation"]
    draft["levels"].append(template()["levels"][0])
    restored.update_schema(TwinSchema.model_validate(draft))
    restored.edit_node("s", parent_id=None)
    snapshot = build_service(service.store, DEFAULT).snapshot()
    assert snapshot["signals"]["s"].unit == "A"
    assert snapshot["latest"]["s"].value == 0
    assert snapshot["template"].level("signal").capabilities.timeseries_signal == "required"


def test_unrestricted_edges_and_stale_preview(client):
    """不配置端点时允许跨类型关系和反馈，关系变动也会使删除预览过期。"""
    schema = template()
    schema["relation_types"] = [dict(relation_type_id="link", name="关联")]
    assert client.put("/api/schema", json=schema).is_success
    for key in ("a", "b"):
        assert client.post("/api/nodes", json=dict(name=key, node_id=key, type_id="stand")).is_success
    revision = client.get("/api/nodes/a/delete-preview").json()["structure_revision"]
    for a,b in [("a","b"),("b","a")]:
        edge = dict(relation_id=a, relation_type_id="link", source_id=a, target_id=b)
        assert client.put("/api/relations/" + a, json=edge).is_success
    assert client.delete("/api/nodes/a", params=dict(revision=revision)).status_code == 409
    assert len(client.get("/api/nodes/a/relations").json()) == 2
    assert client.delete("/api/relations/a").is_success
    assert len(client.get("/api/nodes/a/relations").json()) == 1
