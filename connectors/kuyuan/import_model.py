"""手动导入，只追加新内容。默认预览，显式 --apply 才提交。"""

import json
from uuid import NAMESPACE_URL, uuid5

import httpx

from .client import KuyuanClient
from .mapping import Mapping, directory, parser, request, token

TYPES = (
    dict(type_id="system", name="系统"),
    dict(type_id="module", name="模块"),
    dict(type_id="device", name="设备", capabilities=dict(connection_status="required")),
    dict(type_id="signal", name="测点", capabilities=dict(timeseries_signal="required")),
)


def plan(snapshot, mapping, rows, with_rules=False):
    """本地存在即保留；已映射后被删除的实体及缺少父对象的新子项均不重建。"""
    types = {t["type_id"]: t for t in snapshot["template"]["entity_types"]}
    nodes = {n["node_id"]: n for n in snapshot["nodes"]}
    ids = mapping.ids.copy()
    # 上次请求超时或在响应后中断时，按预先记录的 ID 找回已经提交的实体。
    ids.update({key: uid for key, uid in mapping.pending.items() if uid in nodes})
    entries, rules, deleted, blocked, renamed = [], [], [], [], []
    for key, row in rows.items():
        kind, raw = row["kind"], row["raw"]
        if key in ids:
            existing = nodes.get(ids[key])
            if not existing:
                deleted.append(key)
            elif existing["name"] != row["name"] or existing["parent_id"] != ids.get(row["parent"]):
                renamed.append(key)
            continue
        parent = ids.get(row["parent"])
        if row["parent"] and parent not in nodes:
            blocked.append(key)
            continue
        uid = "n" + uuid5(NAMESPACE_URL, f"{mapping.model_id}/{mapping.source}/{key}").hex
        if uid in nodes:
            raise ValueError(f"本地标识已存在但无映射，请检查映射文件 {mapping.path}")
        ids[key] = uid
        nodes[uid] = dict(node_id=uid, type_id=kind, name=row["name"], parent_id=parent)
        entry = dict(node=nodes[uid])
        if kind == "device":
            entry["connection"] = dict(source_id=mapping.source, online=raw["connectionState"] == "running")
        if kind == "signal":
            entry["signal"] = dict(source_id=mapping.source, unit=raw.get("unit") or "",
                                   value_type=raw.get("valueType") or "number")
            if with_rules and raw.get("signal") == "is_lock":
                rules.append(dict(rule_id="r" + uid, node_id=uid, name="失锁", operator="eq", threshold=False))
        entries.append(entry)

    added = [t for t in TYPES if t["type_id"] not in types and
             any(e["node"]["type_id"] == t["type_id"] for e in entries)]
    batch = dict(model_id=mapping.model_id, revision=snapshot["structure_revision"],
                 entity_types=added, entries=entries, rules=rules)
    summary = dict(新增类型=[t["name"] for t in added], 新增实体=len(entries), 新增规则=len(rules),
                   保留名称或归属差异=renamed, 跳过已删=deleted, 缺少父项=blocked,
                   上游缺失=sorted(mapping.ids.keys() - rows.keys()))
    return batch, ids, summary


def run(http, upstream, options):
    """显式确认后提交整批模型，服务端拒绝时原映射保持不变。"""
    snapshot = request(http, "GET", "tree")
    mapping = Mapping(options, snapshot["model_id"])
    batch, ids, summary = plan(snapshot, mapping, directory(upstream.get_twin_tree()), options.rules)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if options.apply and (batch["entries"] or mapping.pending):
        if batch["entries"]:
            pending = {k: v for k, v in ids.items() if k not in mapping.ids}
            mapping.save(mapping.ids, pending)
            request(http, "POST", "model/batch", batch)
        mapping.save(ids)
        print("已导入，映射保存在", mapping.path)
    elif not options.apply:
        print("仅预览。确认后加 --apply 重新检查并导入。")
    return summary


def main():
    """独立命令，不启动工作台或修改工作台数据库。"""
    cli = parser(__doc__)
    cli.add_argument("--apply", action="store_true")
    cli.add_argument("--rules", action="store_true", help="为新锁定状态测点创建失锁规则")
    options = cli.parse_args()
    with httpx.Client(base_url=options.workbench, timeout=30) as http, KuyuanClient(options.upstream, token()) as upstream:
        run(http, upstream, options)


if __name__ == "__main__":
    main()
