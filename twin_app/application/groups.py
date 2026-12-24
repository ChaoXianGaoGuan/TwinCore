"""组合只管理展示归属，所有移动一次构造候选拓扑。"""

from uuid import uuid4

from ..domain.core import Conflict, Group, Missing, TwinCore


def organize(state, action, *, group_id=None, parent_group_id=None, name=None, description="", members=()):
    """新建时可同时收纳多个成员。解散只提升直接成员，保留子组合内部结构。"""
    core = state.core
    groups, nodes = core.groups.copy(), core.nodes.copy()
    destination = parent_group_id
    if destination is not None and destination not in groups:
        raise Missing("目标组合不存在")
    if action == "create":
        group_id = uuid4().hex
        groups[group_id] = Group(group_id=group_id, name=name, description=description,
                                 parent_group_id=destination)
        destination = group_id
    elif action == "move":
        if not members:
            raise Conflict("请选择移动对象")
    else:
        if group_id not in groups:
            raise Missing("组合不存在")
        current = groups[group_id]
        if action == "edit":
            groups[group_id] = Group(group_id=group_id, name=name, description=description,
                                     parent_group_id=current.parent_group_id)
            members = ()
        elif action == "dissolve":
            del groups[group_id]
            destination = current.parent_group_id
            members = [*core.group_children.get(group_id, ()), *core.group_members.get(group_id, ())]
        else:
            raise ValueError("未知组合操作")
    for key in members:
        if key in groups:
            groups[key] = groups[key].model_copy(update={"parent_group_id": destination})
        elif key in nodes:
            nodes[key] = nodes[key].model_copy(update={"group_id": destination})
        else:
            raise Missing("成员不存在")
    return state.candidate(TwinCore(core.schema, nodes, core.relations, groups)), group_id
