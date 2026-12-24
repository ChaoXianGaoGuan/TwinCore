import type { Index } from './model'

// 只有候选测点参与计数。搜索先过滤完整路径，再把匹配项传播到每一级祖先。
export function branchPoints(index: Index, ids: string[], query = '') {
  const groups = new Map<string, string[]>()
  const key = query.trim().toLowerCase()
  for (const id of ids) {
    const node = index.nodes.get(id)
    if (!node) continue
    const chain = index.path(node)
    if (
      key &&
      !chain
        .map((n) => n.name)
        .join(' / ')
        .toLowerCase()
        .includes(key)
    )
      continue
    for (const parent of chain) {
      if (!groups.has(parent.node_id)) groups.set(parent.node_id, [])
      groups.get(parent.node_id)!.push(id)
    }
  }
  // 先完成物理归属汇总，再添加实例的直接监测入口，避免跨组合重复计算。
  const available = new Set(ids)
  for (const [target, sources] of index.measurements) {
    const targetMatch = index.label(target, true).toLowerCase().includes(key)
    const linked = [...sources].filter((id) => available.has(id) && (targetMatch || groups.has(id)))
    if (linked.length) groups.set(target, [...new Set([...(groups.get(target) ?? []), ...linked])])
  }
  return groups
}

export function toggleGroup(selected: string[], group: string[]) {
  const next = new Set(selected)
  const remove = group.every((k) => next.has(k))
  for (const k of group) {
    if (remove) next.delete(k)
    else next.add(k)
  }
  return [...next]
}

export function treeRows(
  index: Index,
  candidates: string[] | undefined,
  query: string,
  folded: Set<string>,
  compare = true,
) {
  const key = query.trim().toLowerCase()
  // 实例页只需保留可见祖先，不为每个节点复制所有后代。
  const groups = candidates ? branchPoints(index, candidates, key) : new Map<string, string[]>()
  if (!candidates)
    for (const n of index.rows.values()) {
      if (
        key &&
        ![n.name, n.node_id, index.types.get(n.type_id)?.name].some((s) =>
          s?.toLowerCase().includes(key),
        )
      )
        continue
      let current: typeof n | undefined = n
      while (current && !groups.has(current.node_id)) {
        groups.set(current.node_id, [])
        current = current.group_id === null ? undefined : index.rows.get(current.group_id)
      }
    }
  // 仅有跨组监测时保留通向实例的路径，空组合不继承外部测点。
  if (candidates) {
    for (const id of index.measurements.keys()) {
      if (!groups.has(id)) continue
      for (const n of index.path(index.nodes.get(id)!))
        if (!groups.has(n.node_id)) groups.set(n.node_id, [])
    }
  }
  const rows = []
  const stack = (index.children.get(null) ?? []).map((n) => ({ n, depth: 0 })).reverse()
  while (stack.length) {
    const { n, depth } = stack.pop()!
    const id = n.node_id,
      ids = groups.get(id)
    if (!ids) continue
    const children = (index.children.get(id) ?? []).filter((c) => groups.has(c.node_id))
    const open = !!key || !folded.has(id)
    rows.push({ n, depth, open, ids, count: children.length, self: false })
    if (!open) continue
    // 具有本体读数和关联测点的实例同时提供独立的本体入口。
    if (compare && candidates && ids.length > 1 && ids.includes(id))
      rows.push({ n, depth: depth + 1, open: false, ids: [id], count: 0, self: true })
    for (let i = children.length - 1; i >= 0; i--) stack.push({ n: children[i], depth: depth + 1 })
  }
  return rows
}
