export interface Entity {
  node_id: string
  name: string
  parent_id: string | null
  type_id: string
}
export interface Kind {
  relation_type_id: string
  name: string
  directed: boolean
  source_types: string[]
  target_types: string[]
}
export interface Edge {
  relation_id: string
  relation_type_id: string
  source_id: string
  target_id: string
  evidence: string
  verification: 'unverified' | 'observed' | 'confirmed'
}
export interface Reading {
  value: string | number | boolean | null
  quality: string
  collected_at: number
}
export interface Snapshot {
  model_id: string
  revision: number
  structure_revision: number
  template: {
    name: string
    entity_types: {
      type_id: string
      name: string
      properties: { property_id: string; name: string; unit: string }[]
    }[]
    relation_types: Kind[]
  }
  nodes: Entity[]
  relations: Record<string, Edge>
  property_values: Record<string, Record<string, string | number | boolean>>
  signals: Record<string, { unit: string; value_type: string }>
  latest: Record<string, Reading>
}

export function indexModel(data: Snapshot) {
  const nodes = new Map(data.nodes.map((n) => [n.node_id, n]))
  const children = new Map<string | null, Entity[]>()
  for (const node of data.nodes) {
    const siblings = children.get(node.parent_id) ?? []
    siblings.push(node)
    children.set(node.parent_id, siblings)
  }
  const types = new Map(data.template.entity_types.map((t) => [t.type_id, t]))
  const kinds = new Map(data.template.relation_types.map((t) => [t.relation_type_id, t]))
  const edges = Object.values(data.relations)
  function path(node: Entity) {
    const result = [node]
    while (node.parent_id !== null) {
      node = nodes.get(node.parent_id)!
      result.push(node)
    }
    return result.reverse()
  }
  return { nodes, types, children, kinds, edges, path }
}
export type Index = ReturnType<typeof indexModel>

export function fits(kind: Kind, source: Entity, target: Entity) {
  const matches = (a: Entity, b: Entity) =>
    (!kind.source_types.length || kind.source_types.includes(a.type_id)) &&
    (!kind.target_types.length || kind.target_types.includes(b.type_id))
  return matches(source, target) || (!kind.directed && matches(target, source))
}
export function duplicate(edges: Edge[], draft: Edge, kind: Kind) {
  return edges.some(
    (e) =>
      e.relation_id !== draft.relation_id &&
      e.relation_type_id === draft.relation_type_id &&
      ((e.source_id === draft.source_id && e.target_id === draft.target_id) ||
        (!kind.directed && e.source_id === draft.target_id && e.target_id === draft.source_id)),
  )
}
export function sameEdge(a?: Edge, b?: Edge) {
  return (
    a?.relation_id === b?.relation_id &&
    a?.source_id === b?.source_id &&
    a?.target_id === b?.target_id &&
    a?.relation_type_id === b?.relation_type_id &&
    a?.evidence === b?.evidence &&
    a?.verification === b?.verification
  )
}

// 归属只读，业务关系保留原 ID。相同端点可同时具有不同类型的边。
export function neighborhood(index: Index, focus: Entity) {
  const id = focus.node_id
  const links: { peer: Entity; label: string; direction: 'in' | 'out' | 'both'; edge?: Edge }[] = []
  if (focus.parent_id !== null)
    links.push({ peer: index.nodes.get(focus.parent_id)!, label: '包含', direction: 'in' })
  for (const edge of index.edges) {
    const out = edge.source_id === id
    if (!out && edge.target_id !== id) continue
    const kind = index.kinds.get(edge.relation_type_id)!
    links.push({
      edge,
      label: kind.name,
      peer: index.nodes.get(out ? edge.target_id : edge.source_id)!,
      direction: !kind.directed ? 'both' : out ? 'out' : 'in',
    })
  }
  for (const peer of index.children.get(id) ?? []) links.push({ peer, label: '包含', direction: 'out' })
  return links
}

// 同一邻居只绘制一个节点，每条关系仍有独立的方向和编辑入口。
export function layout(links: ReturnType<typeof neighborhood>) {
  const groups = new Map<string, typeof links>()
  for (const link of links) {
    const key = link.peer.node_id
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(link)
  }
  let offset = 0
  const rows = [...groups.values()].flatMap((group) => {
    const size = Math.max(66, group.length * 42 + 12)
    const center = offset + size / 2
    offset += size
    return group.map((link, i) => ({
      ...link,
      center,
      y: center + (i - (group.length - 1) / 2) * 42,
      first: i === 0,
    }))
  })
  const height = Math.max(260, offset + 12)
  return {
    height,
    rows: rows.map((r) => ({
      ...r,
      y: r.y + (height - offset) / 2,
      center: r.center + (height - offset) / 2,
    })),
  }
}
