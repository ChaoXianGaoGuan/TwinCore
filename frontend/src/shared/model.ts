export interface Entity {
  node_id: string
  name: string
  group_id: string | null
  type_id: string
}
export interface Kind {
  relation_type_id: string
  name: string
  inverse_name: string
  semantic: 'generic' | 'measurement'
  directed: boolean
  source_types: string[]
  target_types: string[]
}
export interface EdgeDraft {
  relation_id: string
  relation_type_id: string
  source_id: string
  target_id: string
}
export interface Edge extends EdgeDraft {
  evidence: string
  verification: 'unverified' | 'observed' | 'confirmed'
}
// PUT 整体替换关系。新增使用后端默认值，编辑保留原工作台写入的附加信息。
export function relationPayload(draft: EdgeDraft, original?: Edge): EdgeDraft {
  return original ? { ...original, ...draft } : draft
}
export type DType = 'bool' | 'string' | 'uint8' | 'uint16' | 'int32' | 'float32' | 'float64'
export interface DataSpec {
  dtype: DType
  shape: number[]
  unit?: string
  semantic?: string | null
  dimensions?: string[]
}
export interface ArrayResource {
  resource_id: string
  dtype: DType
  shape: number[]
  nbytes: number
}
export interface Reading {
  source_id: string
  source_at: number | null
  observation_id?: string | null
  origin?: Signal['origin']
  capture_id?: string | null
  timeline_at?: number
  late?: boolean
  value: string | number | boolean | ArrayResource | null
  quality: string
  collected_at: number
}
export interface Rule {
  rule_id: string
  node_id: string
  name: string
  enabled: boolean
  operator: 'lt' | 'lte' | 'gt' | 'gte' | 'eq' | 'ne'
  threshold: string | number | boolean
}
export interface Snapshot {
  health: import('./health').Health
  model_id: string
  revision: number
  structure_revision: number
  template: Schema
  groups: { group_id: string; name: string; description: string; parent_group_id: string | null }[]
  nodes: Entity[]
  relations: Record<string, Edge>
  property_values: Record<string, Record<string, string | number | boolean>>
  signals: Record<string, Signal>
  connections: Record<string, { source_id: string; online: boolean | null }>
  rules: Record<string, Rule>
  source_errors: Record<string, string | null>
  latest: Record<string, Reading>
}

export function indexModel(data: Snapshot) {
  const nodes = new Map(data.nodes.map((n) => [n.node_id, n]))
  // 组合仅在树的展示索引中投影为行，不参与实体、关系端点和能力选择。
  const groups = new Map(data.groups.map((g) => [g.group_id, g]))
  const rows = new Map<string, Entity>()
  for (const g of groups.values())
    rows.set(g.group_id, {
      node_id: g.group_id,
      name: g.name,
      group_id: g.parent_group_id,
      type_id: '',
    })
  for (const n of data.nodes) rows.set(n.node_id, n)
  const children = new Map<string | null, Entity[]>()
  for (const node of rows.values()) {
    const siblings = children.get(node.group_id) ?? []
    siblings.push(node)
    children.set(node.group_id, siblings)
  }
  const types = new Map(data.template.entity_types.map((t) => [t.type_id, t]))
  const kinds = new Map(data.template.relation_types.map((t) => [t.relation_type_id, t]))
  const edges = Object.values(data.relations)
  function path(node: Entity) {
    const result = [node]
    while (node.group_id !== null) {
      node = rows.get(node.group_id)!
      result.push(node)
    }
    return result.reverse()
  }
  // 只对同名项计算消歧信息，避免在每次读数刷新时重复遍历整棵树。
  const names = new Map<string, Entity[]>()
  for (const n of rows.values()) {
    if (!names.has(n.name)) names.set(n.name, [])
    names.get(n.name)!.push(n)
  }
  const labels = new Map<string, string>()
  const shortLabels = new Map<string, string>()
  const fullPath = (n: Entity) =>
    path(n)
      .map((p) => p.name)
      .join(' / ')
  for (const [name, group] of names) {
    if (group.length === 1) continue
    const paths = new Map<string, Entity[]>()
    for (const n of group) {
      const label = fullPath(n)
      if (!paths.has(label)) paths.set(label, [])
      paths.get(label)!.push(n)
    }
    for (const [label, matches] of paths) {
      if (matches.length === 1) {
        labels.set(matches[0].node_id, label)
        continue
      }
      const counts = new Map<string, number>()
      for (const n of matches) {
        const kind = types.get(n.type_id)?.name ?? '组合'
        counts.set(kind, (counts.get(kind) ?? 0) + 1)
      }
      const positions = new Map<string, number>()
      for (const n of matches) {
        const kind = types.get(n.type_id)?.name ?? '组合'
        const pos = (positions.get(kind) ?? 0) + 1
        positions.set(kind, pos)
        const suffix = ' · ' + kind + (counts.get(kind)! > 1 ? '（同名 ' + pos + '）' : '')
        labels.set(n.node_id, label + suffix)
        shortLabels.set(n.node_id, n.name + suffix)
      }
    }
  }
  function label(id: string, full = false) {
    const n = rows.get(id)
    return labels.get(id) ?? (n ? (full ? fullPath(n) : n.name) : '已删除测点')
  }
  const shortLabel = (id: string) => shortLabels.get(id) ?? rows.get(id)?.name
  const measurements = new Map<string, Set<string>>()
  for (const e of edges) {
    if (kinds.get(e.relation_type_id)?.semantic !== 'measurement') continue
    if (!measurements.has(e.target_id)) measurements.set(e.target_id, new Set())
    measurements.get(e.target_id)!.add(e.source_id)
  }
  return {
    nodes,
    groups,
    rows,
    measurements,
    signals: data.signals,
    types,
    children,
    kinds,
    edges,
    path,
    label,
    shortLabel,
  }
}
export type Index = ReturnType<typeof indexModel>

export function fits(kind: Kind, source: Entity, target: Entity) {
  const matches = (a: Entity, b: Entity) =>
    (!kind.source_types.length || kind.source_types.includes(a.type_id)) &&
    (!kind.target_types.length || kind.target_types.includes(b.type_id))
  return matches(source, target) || (!kind.directed && matches(target, source))
}
export function duplicate(edges: Edge[], draft: EdgeDraft, kind: Kind) {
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

// 业务关系保留原 ID。相同端点可同时具有不同类型的边。
export function neighborhood(index: Index, focus: Entity) {
  const id = focus.node_id
  const links: { peer: Entity; label: string; direction: 'in' | 'out' | 'both'; edge: Edge }[] = []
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
export type Policy = 'disabled' | 'optional' | 'required'
export interface Property {
  property_id: string
  name: string
  value_type: 'text' | 'boolean' | 'number' | 'enum' | 'date'
  required: boolean
  choices: string[]
  unit: string
}
export interface EntityType {
  type_id: string
  name: string
  description: string
  properties: Property[]
  capabilities: { timeseries_signal: Policy; connection_status: Policy }
}
export interface Schema {
  name: string
  entity_types: EntityType[]
  relation_types: Kind[]
}
export interface NumberDisplay {
  mode: 'auto' | 'fixed' | 'significant' | 'scientific'
  digits?: number | null
}
export interface Signal {
  display?: NumberDisplay | null
  unit: string
  value_type: 'number' | 'boolean' | 'string' | 'waveform' | 'array'
  data_spec?: DataSpec | null
  origin?: 'instrument' | 'readback' | 'statistic' | 'calibration' | 'estimate' | 'truth' | 'manual'
  source_id: string
  history: { mode: 'all' | 'disabled' | 'interval' | 'on_change'; interval_seconds: number | null }
}
export const policies = { disabled: '禁用', optional: '可选', required: '必需' }
export const formats = { text: '文本', number: '数值', boolean: '布尔', date: '日期', enum: '枚举' }
export const histories = {
  all: '全部保存',
  on_change: '变化保存',
  interval: '最小间隔',
  disabled: '不保存',
}
export function propertyPayload(type: EntityType, values: Record<string, unknown>) {
  const pairs = []
  for (const p of type.properties) {
    const v = values[p.property_id]
    if (v == null || String(v).trim() === '') {
      if (p.required) throw Error('请填写' + p.name)
      continue
    }
    if (p.value_type === 'number' && !Number.isFinite(Number(v))) throw Error('请填写有效的数值')
    pairs.push([p.property_id, p.value_type === 'number' ? Number(v) : v])
  }
  return Object.fromEntries(pairs)
}
