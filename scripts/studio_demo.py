"""运行带有 V2.1 示例模型的真实工作台，每次使用独立临时库。"""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from twin_app.bootstrap import build_service
from twin_app.config import Settings
from twin_app.domain.core import Relation
from twin_app.domain.ontology import TwinSchema
from twin_app.server import create_app
from twin_app.persistence.store import TwinStore


def populate(db: str):
    schema = TwinSchema(
        name="汉原二号 · 示例库",
        entity_types=[
            dict(type_id="system", name="系统"),
            dict(type_id="path", name="光路"),
            dict(type_id="laser", name="激光器"),
            dict(type_id="meter", name="功率计"),
            dict(type_id="mount", name="镜架"),
            dict(type_id="mirror", name="反射镜", properties=[
                dict(property_id="diameter", name="直径", value_type="number", unit="mm"),
                dict(property_id="wavelength", name="设计波长", value_type="number", unit="nm"),
                dict(property_id="reflectivity", name="标称反射率", value_type="number", unit="%"),
                dict(property_id="position", name="安装位置", value_type="text"),
            ]),
            dict(type_id="point", name="数值测点", capabilities={"timeseries_signal": "required"}),
        ],
        relation_types=[
            dict(relation_type_id="measure", name="监测", semantic="measurement"),
            dict(relation_type_id="transmit", name="光路传输",
                 source_types=["laser", "mirror"], target_types=["mirror", "meter"]),
            dict(relation_type_id="mounted", name="安装于",
                 source_types=["mirror"], target_types=["mount"]),
            dict(relation_type_id="pair", name="配对", directed=False,
                 source_types=["mirror"], target_types=["mirror"]),
        ],
    )
    store = TwinStore(db)
    try:
        service = build_service(store, TwinSchema(name="空白模型"))
        service.update_schema(schema)
        folders = {}
        for key, kind, name, parent in [
            ("root", "system", "汉原二号", None),
            ("optics", "path", "840 nm 光路", "root"),
            ("p1", "meter", "功率计 P1", "optics"),
            ("s1", "point", "功率 S1", "p1"),
            ("m1", "mirror", "反射镜 M1", "optics"),
            ("m2", "mirror", "反射镜 M2", "optics"),
            ("h1", "mount", "镜架 H1", "optics"),
            ("h2", "mount", "镜架 H2", "optics"),
            ("l1", "laser", "激光器 L1", "optics"),
            ("output", "point", "输出功率", "l1"),
        ]:
            if kind in ("system", "path", "meter", "laser"):
                folders[key] = service.organize(service.snapshot()["structure_revision"], action="create",
                                                name=name, parent_group_id=folders.get(parent))["group_id"]
                if kind in ("system", "path"):
                    continue
            props = {}
            if kind == "mirror":
                props = dict(diameter=25.4, wavelength=840, reflectivity=99.9 if key == "m1" else 99.8,
                             position="A 区 · 03 号位" if key == "m1" else "A 区 · 04 号位")
            service.create_node(node_id=key, type_id=kind, name=name, group_id=folders.get(key, folders.get(parent)),
                                target_id=parent if kind == "point" else None,
                                properties=props, unit="mW" if kind == "point" else "")
        for rid, kind, source, target in [
            ("beam1", "transmit", "l1", "m1"),
            ("beam2", "transmit", "m1", "m2"),
            ("beam3", "transmit", "m2", "p1"),
            ("mount1", "mounted", "m1", "h1"),
        ]:
            service.change_relation(rid, Relation(relation_id=rid, relation_type_id=kind,
                                    source_id=source, target_id=target, evidence="装配记录",
                                    verification="observed"))
    finally:
        store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8011)
    args = parser.parse_args()
    if not (Path(__file__).resolve().parents[1] / "twin_app/web/studio/index.html").exists():
        parser.error("请先执行 npm --prefix frontend run build")
    with TemporaryDirectory(prefix="twincore-studio-") as directory:
        db = str(Path(directory) / "demo.sqlite3")
        populate(db)
        print(f"示例工作台 http://127.0.0.1:{args.port}/studio/#m1 ，停止后丢弃本次修改。", flush=True)
        uvicorn.run(create_app(Settings(db=db)), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
