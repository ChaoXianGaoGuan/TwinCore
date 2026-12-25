"""手动导入，只追加新内容。默认预览，显式 --apply 才提交。"""

import json
from uuid import NAMESPACE_URL, uuid5

import httpx

from .client import KuyuanClient
from .mapping import Mapping, directory, parser, request, token
from .protocol import signal_spec

TYPES = (
    dict(type_id="device", name="设备", capabilities=dict(connection_status="required")),
    dict(type_id="signal", name="测点", capabilities=dict(timeseries_signal="required")),
)


def plan(snapshot, mapping, rows, with_rules=False, measurement_type=None):
    """本地存在即保留；已映射后被删除的实体及缺少父对象的新子项均不重建。"""
    types = {t["type_id"]: t for t in snapshot["template"]["entity_types"]}
    nodes = {n["node_id"]: n for n in snapshot["nodes"]}
    groups = {g["group_id"]: g for g in snapshot["groups"]}
    # 服务端整批提交。先在内存确认上批（含随后手动删除的成员），本次待确认区只放新 ID。
    existing = set(nodes) | set(groups) | set(snapshot["relations"])
    if existing.intersection(mapping.pending.values()):
        mapping.ids.update(mapping.pending)
    ids = mapping.ids.copy()
    entries, rules, deleted, blocked, renamed = [], [], [], [], []
    added_groups, edges = [], []
    choices = [r["relation_type_id"] for r in snapshot["template"]["relation_types"]
               if (not measurement_type or r["relation_type_id"] == measurement_type)
               and r["semantic"] == "measurement" and (not r["source_types"] or "signal" in r["source_types"])
               and (not r["target_types"] or "device" in r["target_types"])]

    def allocate(key, prefix):
        uid = prefix + uuid5(NAMESPACE_URL, f"{mapping.model_id}/{mapping.source}/{key}").hex
        if uid in existing:
            raise ValueError(f"本地标识已存在但无映射，请检查 {mapping.path}")
        ids[key] = uid
        return uid

    for key, row in rows.items():
        kind, raw = row["kind"], row["raw"]
        folder = kind in ("system", "module")
        parent = ids.get(row["parent"])
        if key in ids:
            item = (groups if folder else nodes).get(ids[key])
            if kind == "signal":
                bound = snapshot["signals"].get(ids[key])
                if bound and bound["source_id"] == mapping.source:
                    signal_spec(raw, bound)
            if not item:
                deleted.append(key)
            elif item["name"] != row["name"] or (item.get("parent_group_id") if folder else item["group_id"]) != (
                ids.get("group:" + key) if kind == "device" else
                ids.get("group:" + row["parent"]) if kind == "signal" else parent
            ):
                renamed.append(key)
            continue
        if kind == "signal":
            if parent not in nodes:
                blocked.append(key)
                continue
            if len(choices) != 1:
                raise ValueError("请配置一种适用的监测关系，或用 --measurement-type 指定一种")
            destination = ids.get("group:" + row["parent"])
            if destination not in groups:
                destination = nodes[parent]["group_id"]
        else:
            # 已解散的目录不重建，新成员挂到最近仍存在的上级。
            ancestor = row["parent"]
            while ancestor and ids.get(ancestor) not in groups:
                ancestor = rows[ancestor]["parent"]
            destination = allocate(key if folder else "group:" + key, "g")
            group = dict(group_id=destination, name=row["name"], parent_group_id=ids.get(ancestor))
            groups[destination] = group
            added_groups.append(group)
            if folder:
                continue
        uid = allocate(key, "n")
        nodes[uid] = dict(node_id=uid, type_id=kind, name=row["name"], group_id=destination)
        if kind == "signal":
            edges.append(dict(relation_id=allocate("edge:" + key, "e"), relation_type_id=choices[0],
                              source_id=uid, target_id=parent))
        entry = dict(node=nodes[uid])
        if kind == "device":
            entry["connection"] = dict(source_id=mapping.source, online=raw["connectionState"] == "running")
        if kind == "signal":
            entry["signal"] = dict(source_id=mapping.source, **signal_spec(raw))
            if with_rules and raw.get("signal") == "is_lock":
                rules.append(dict(rule_id="r" + uid, node_id=uid, name="失锁", operator="eq", threshold=False))
        entries.append(entry)

    added = [t for t in TYPES if t["type_id"] not in types and
             any(e["node"]["type_id"] == t["type_id"] for e in entries)]
    batch = dict(model_id=mapping.model_id, revision=snapshot["structure_revision"],
                 groups=added_groups, relations=edges, entity_types=added, entries=entries, rules=rules)
    summary = dict(新增组合=len(added_groups), 新增监测关系=len(edges), 新增类型=[t["name"] for t in added], 新增实体=len(entries), 新增规则=len(rules),
                   保留名称或归属差异=renamed, 跳过已删=deleted, 缺少父项=blocked,
                   上游缺失=sorted(mapping.directory_keys() - rows.keys()))
    return batch, ids, summary


def run(http, upstream, options):
    """显式确认后提交整批模型，服务端拒绝时原映射保持不变。"""
    snapshot = request(http, "GET", "tree")
    mapping = Mapping(options, snapshot["model_id"])
    batch, ids, summary = plan(snapshot, mapping, directory(upstream.get_twin_tree()), options.rules,
                               getattr(options, "measurement_type", None))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    changed = batch["entries"] or batch["groups"]
    if options.apply and (changed or mapping.pending):
        if changed:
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
    cli.add_argument("--measurement-type", help="多个适用监测关系类型时指定类型 ID")
    cli.add_argument("--apply", action="store_true")
    cli.add_argument("--rules", action="store_true", help="为新锁定状态测点创建失锁规则")
    options = cli.parse_args()
    with httpx.Client(base_url=options.workbench, timeout=30) as http, KuyuanClient(options.upstream, token()) as upstream:
        run(http, upstream, options)


if __name__ == "__main__":
    main()
