import type { Algorithm, Capture, FlowNode, Link, NodeParams, Op, Pipeline, Trigger } from './types'
import type { Signal } from '../../shared/model'

export const operations = {
  signal: '测点',
  property: '静态属性',
  constant: '常量',
  convert: '单位换算',
  filter: '范围筛选',
  formula: '公式',
  stats: '数组统计',
  index: '取元素',
  window: '滑动窗口',
  model: '算法',
  dataset: '数据集',
  preview: '结果预览',
  write: '写入计算测点',
  action: '仿真操作',
}
export const categories: { title: string; color: string; ops: Op[] }[] = [
  { title: '输入', color: '#057a72', ops: ['signal', 'property', 'constant'] },
  {
    title: '处理',
    color: '#3165a4',
    ops: ['convert', 'filter', 'formula', 'stats', 'index', 'window'],
  },
  { title: '推理', color: '#7953ad', ops: ['model'] },
  { title: '输出', color: '#9a5917', ops: ['dataset', 'preview', 'write', 'action'] },
]
export const color = (op: Op) => categories.find((c) => c.ops.includes(op))!.color
export const displayVersion = (version: string) => (/^\d/.test(version) ? 'v' + version : version)
export const triggerLabel = (t: Trigger) =>
  t.kind === 'interval'
    ? '每 ' + t.seconds + ' 秒'
    : t.kind === 'capture'
      ? [t.source_id, t.capture_kind].filter(Boolean).join(' / ')
      : '手动运行'
export const NODE_WIDTH = 180
export const PORT_SPACING = 24
export const PORT_TOP = 64
export interface Position {
  x: number
  y: number
}
export type Item = { op: Op; signal?: string; model?: Algorithm }
export const modelOf = (n: FlowNode, models: Algorithm[]) =>
  models.find((m) => m.id === n.params.model_id && m.version === n.params.version)
export const flexible = (n: FlowNode) => ['formula', 'action', 'dataset'].includes(n.op)
export const NEW_PORT = '+'
export const portKey = /^[A-Za-z][a-zA-Z0-9_-]{0,63}$/
export const linkKey = (link?: Link) => (link ? link.node + '.' + link.port : '')
export const labelOf = (n: FlowNode) => n.name || operations[n.op]
export const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value))

export function copyPipeline(previous: Pipeline, id: string): Pipeline {
  return {
    id,
    version: 0,
    name: (previous.name.slice(0, 117) + ' 副本').trim(),
    description: previous.description,
    trigger: clone(previous.trigger),
    nodes: clone(previous.nodes),
  }
}

// 草稿允许尚未校验的 JSON 参数。这里只保护浏览和编辑，保存前不替用户改写原值。
function configuredColumns(n: FlowNode) {
  const columns = n.params.columns
  return Array.isArray(columns)
    ? columns.slice(0, 256).filter((k) => typeof k === 'string' && portKey.test(k))
    : []
}
export function inputNames(n: FlowNode, models: Algorithm[]) {
  const linked = Object.keys(n.inputs)
  let ports: string[]
  switch (n.op) {
    case 'model':
      ports = Object.keys(modelOf(n, models)?.inputs ?? {})
      break
    case 'dataset':
      ports = configuredColumns(n)
      break
    case 'formula': {
      // 仅提示可能的变量名。执行和完整公式校验统一由后端负责。
      ports =
        (typeof n.params.expression === 'string' ? n.params.expression : '')
          .slice(0, 512)
          .match(/\b[a-zA-Z]\w*\b/g)
          ?.filter((s) => !['min', 'max', 'sqrt', 'abs'].includes(s) && portKey.test(s)) ?? []
      break
    }
    case 'action':
      ports = n.params.operation === 'set_power' ? ['power_scale', 'allow'] : ['allow']
      break
    case 'signal':
    case 'constant':
    case 'property':
      ports = []
      break
    default:
      ports = ['x']
  }
  return [...new Set([...ports, ...linked]), ...(flexible(n) ? [NEW_PORT] : [])]
}
export function outputNames(n: FlowNode, models: Algorithm[]) {
  if (n.op === 'model') return Object.keys(modelOf(n, models)?.outputs ?? {})
  if (['dataset', 'action', 'preview', 'write'].includes(n.op)) return []
  return ['value']
}
export function nodeView(n: FlowNode, models: Algorithm[]) {
  const left = inputNames(n, models),
    right = outputNames(n, models)
  const count = Math.max(left.length, right.length, 1)
  const height = 60 + PORT_SPACING * count
  return { n, left, right, height }
}
export type View = ReturnType<typeof nodeView>
export function anchor(view: View, port: string, input = false): Position {
  const index = (input ? view.left : view.right).indexOf(port)
  return {
    x: view.n.x + (input ? 0 : NODE_WIDTH),
    y: view.n.y + PORT_TOP + Math.max(index, 0) * PORT_SPACING,
  }
}
export function curve(from: Position, to: Position) {
  const bend = Math.min(140, Math.max(32, Math.abs(to.x - from.x) / 2))
  return (
    'M' +
    from.x +
    ' ' +
    from.y +
    ' C' +
    (from.x + bend) +
    ' ' +
    from.y +
    ' ' +
    (to.x - bend) +
    ' ' +
    to.y +
    ' ' +
    to.x +
    ' ' +
    to.y
  )
}
// 跨层长连线优先沿直达曲线走。中间层占用路径时，在节点上下留白中寻找最近的整段通道。
export function wirePath(from: Position, to: Position, views: View[]) {
  const direct = curve(from, to)
  if (to.x - from.x < NODE_WIDTH + 36) return direct
  const middle = views.filter((v) => v.n.x > from.x + 16 && v.n.x + NODE_WIDTH < to.x - 16)
  if (!middle.length) return direct
  const bend = Math.min(140, (to.x - from.x) / 2)
  const intersects = middle.some((v) => {
    if (v.n.y > Math.max(from.y, to.y) + 12 || v.n.y + v.height < Math.min(from.y, to.y) - 12)
      return false
    for (let i = 1; i < 32; i++) {
      const t = i / 32,
        s = 1 - t
      const x =
        s ** 3 * from.x +
        3 * s * s * t * (from.x + bend) +
        3 * s * t * t * (to.x - bend) +
        t ** 3 * to.x
      const y = (s ** 3 + 3 * s * s * t) * from.y + (3 * s * t * t + t ** 3) * to.y
      if (
        x > v.n.x - 9 &&
        x < v.n.x + NODE_WIDTH + 9 &&
        y > v.n.y - 10 &&
        y < v.n.y + v.height + 10
      )
        return true
    }
    return false
  })
  if (!intersects) return direct
  const center = (from.y + to.y) / 2
  const channel = middle
    .flatMap((v) => [v.n.y - 16, v.n.y + v.height + 16])
    .sort((a, b) => Math.abs(a - center) - Math.abs(b - center))
    .find((y) => middle.every((v) => y < v.n.y - 10 || y > v.n.y + v.height + 10))
  if (channel == null) return direct
  const enter = Math.min(...middle.map((v) => v.n.x)) - 10
  const exit = Math.max(...middle.map((v) => v.n.x + NODE_WIDTH)) + 10
  const first = (from.x + enter) / 2,
    last = (exit + to.x) / 2
  return (
    'M' +
    from.x +
    ' ' +
    from.y +
    ' C' +
    first +
    ' ' +
    from.y +
    ' ' +
    first +
    ' ' +
    channel +
    ' ' +
    enter +
    ' ' +
    channel +
    ' H' +
    exit +
    ' C' +
    last +
    ' ' +
    channel +
    ' ' +
    last +
    ' ' +
    to.y +
    ' ' +
    to.x +
    ' ' +
    to.y
  )
}
export function bounds(views: View[]) {
  if (!views.length) return { x: 0, y: 0, width: NODE_WIDTH, height: 84 }
  const x = Math.min(...views.map((v) => v.n.x)),
    y = Math.min(...views.map((v) => v.n.y))
  return {
    x,
    y,
    width: Math.max(...views.map((v) => v.n.x + NODE_WIDTH)) - x,
    height: Math.max(...views.map((v) => v.n.y + v.height)) - y,
  }
}

function unique(used: string[], prefix: string) {
  if (!used.includes(prefix)) return prefix
  let i = 2
  const root = prefix.slice(0, 60)
  while (used.includes(root + '_' + i)) i++
  return root + '_' + i
}
export function append(
  nodes: FlowNode[],
  item: Item,
  at: Position,
  signal?: Signal,
  title?: string,
) {
  const { op, model } = item
  if ((op === 'dataset' || op === 'action') && nodes.some((n) => n.op === op))
    throw Error('每条流程只允许一个' + operations[op] + '节点')
  if (nodes.length >= 256) throw Error('每条流程最多 256 个节点')
  const prefix = item.signal || model?.id || op
  const id = unique(
    nodes.map((n) => n.id),
    portKey.test(prefix) ? prefix : op,
  )
  const defaults: Record<Op, NodeParams> = {
    signal: {
      node_id: item.signal ?? '',
      role: signal?.origin === 'truth' ? 'label' : 'feature',
      aggregation: 'last',
    },
    property: { node_id: '', property_id: '' },
    constant: { value: 1, unit: '' },
    model: { model_id: model?.id ?? '', version: model?.version ?? '' },
    convert: { unit: '' },
    filter: {},
    formula: { expression: 'a + b' },
    stats: { method: 'mean' },
    index: { indices: [0] },
    window: { size: 5, method: 'mean' },
    write: { node_id: '' },
    preview: {},
    dataset: { name: '训练数据集', columns: [] },
    action: { operation: 'set_power', mode: 'review' },
  }
  const node: FlowNode = {
    id,
    op,
    params: defaults[op],
    inputs: {},
    name: title || model?.name || operations[op],
    ...at,
  }
  nodes.push(node)
  return node
}
export function mayLink(nodes: FlowNode[], source: string, target: string) {
  // 只允许无环依赖。草稿本身可能尚未通过服务器校验，因此遍历须能处理已有环及缺失引用。
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const pending = [source],
    visited = new Set<string>()
  while (pending.length) {
    const id = pending.pop()!
    if (id === target) return false
    if (visited.has(id)) continue
    visited.add(id)
    for (const item of Object.values(byId.get(id)?.inputs ?? {})) pending.push(item.node)
  }
  return true
}
export function columns(n: FlowNode) {
  const keys = Object.keys(n.inputs)
  return [...new Set([...configuredColumns(n).filter((k) => keys.includes(k)), ...keys])]
}
export function renamePort(n: FlowNode, previous: string, next: string) {
  if (previous === next) return
  if (!flexible(n) || !Object.hasOwn(n.inputs, previous)) throw Error('此端口无法重命名')
  if (!portKey.test(next) || (n.op === 'formula' && next.includes('-')))
    throw Error('名称请用英文字母开头，可包含数字和下划线，最长 64 个字符')
  if (
    Object.hasOwn(n.inputs, next) ||
    (n.op === 'dataset' && next === 'timestamp') ||
    (n.op === 'action' && [previous, next].includes('allow'))
  )
    throw Error('名称已使用或为保留端口')
  if (n.op === 'dataset') n.params.columns = columns(n).map((k) => (k === previous ? next : k))
  if (n.op === 'formula' && typeof n.params.expression === 'string')
    n.params.expression = n.params.expression?.replace(/\b[a-zA-Z]\w*\b/g, (k) =>
      k === previous ? next : k,
    )
  n.inputs = Object.fromEntries(
    Object.entries(n.inputs).map(([k, v]) => [k === previous ? next : k, v]),
  )
}
export function connect(nodes: FlowNode[], target: FlowNode, port: string, link?: Link) {
  if (!link) {
    delete target.inputs[port]
  } else {
    const source = nodes.find((n) => n.id === link.node)
    if (!source || !mayLink(nodes, link.node, target.id))
      throw Error('连线会形成循环，请选择其他上游节点')
    if (source.op === 'signal' && source.params.role === 'label' && target.op !== 'dataset')
      throw Error('训练标签只能直接连接数据集')
    if (port === NEW_PORT) {
      if (!flexible(target)) throw Error('无法增加端口')
      const used = [...Object.keys(target.inputs), 'timestamp', 'allow']
      const stem = (link.port === 'value' ? link.node : link.port).replaceAll('-', '_')
      port = unique(used, stem)
    }
    if (!portKey.test(port)) throw Error('输入端口名无效')
    target.inputs[port] = link
  }
  if (target.op === 'dataset') target.params.columns = columns(target)
}
export function removeNode(nodes: FlowNode[], id: string) {
  for (const n of nodes) {
    for (const [port, link] of Object.entries(n.inputs))
      if (link.node === id) connect(nodes, n, port)
  }
  const index = nodes.findIndex((n) => n.id === id)
  if (index >= 0) nodes.splice(index, 1)
}

export function arrange(nodes: FlowNode[], models: Algorithm[]) {
  const waiting = new Set(nodes)
  const levels = new Map<string, number>()
  while (waiting.size) {
    const count = waiting.size
    for (const n of waiting) {
      const parents = Object.values(n.inputs)
      if (parents.every((p) => levels.has(p.node))) {
        levels.set(n.id, Math.max(0, ...parents.map((p) => levels.get(p.node)! + 1)))
        waiting.delete(n)
      }
    }
    if (waiting.size === count) break
  }
  const layers = new Map<number, View[]>()
  for (const n of nodes) {
    const level = levels.get(n.id) ?? 0
    if (!layers.has(level)) layers.set(level, [])
    layers.get(level)!.push(nodeView(n, models))
  }
  const height = (layer: View[]) => layer.reduce((sum, v) => sum + v.height + 36, 0)
  const max = Math.max(0, ...[...layers.values()].map(height))
  for (const [level, layer] of layers) {
    let y = 32 + (max - height(layer)) / 2
    for (const view of layer) {
      Object.assign(view.n, { x: 40 + level * 242, y })
      y += view.height + 36
    }
  }
}
export interface DatasetChoice {
  id: string
  role: 'feature' | 'label'
  name: string
  column: string
  sameCapture?: boolean
}
export function buildDataset(
  pipe: Pipeline,
  signals: Record<string, Signal>,
  ids: string[],
  capture?: Capture,
  selected: DatasetChoice[] = [],
) {
  const sink = append(pipe.nodes, { op: 'dataset' }, { x: 282, y: 32 })
  const choices = new Map(selected.map((item) => [item.id, item]))
  // 仿真真值不能被批量加入特征列，用户需显式将其作为标签使用。
  for (const id of ids) {
    const signal = signals[id],
      info = capture?.signals[id]
    const entry = choices.get(id)
    if (!signal || signal.value_type === 'waveform') continue
    if ((signal.origin === 'truth' || info?.origin === 'truth') && entry?.role !== 'label') continue
    const input = append(
      pipe.nodes,
      { op: 'signal', signal: id },
      { x: 40, y: 32 },
      signal,
      entry?.name || info?.name,
    )
    if (entry) input.params.role = entry.role
    if (capture) {
      input.params.capture_kind = capture.kind
      input.params.same_capture = entry?.sameCapture ?? true
    }
    connect(pipe.nodes, sink, entry?.column || NEW_PORT, { node: input.id, port: 'value' })
  }
  if (pipe.nodes.length > 1) arrange(pipe.nodes, [])
}
