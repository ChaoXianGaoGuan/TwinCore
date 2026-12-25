import type { FlowNode, NodeParams } from './types'
import { columns, portKey } from './graph.ts'

interface ParameterIssue {
  key: keyof NodeParams
  message: string
}

// 草稿允许尚未校验的 JSON 参数。这里只保护浏览和编辑，不自动替用户改写原值。
export function parameterIssue(n: FlowNode): ParameterIssue | undefined {
  const p = n.params
  if (n.op === 'formula' && 'expression' in p && typeof p.expression !== 'string')
    return { key: 'expression', message: '表达式必须是文本' }
  if (
    n.op === 'dataset' &&
    p.columns != null &&
    (!Array.isArray(p.columns) ||
      p.columns.length > 256 ||
      new Set(p.columns).size !== p.columns.length ||
      !p.columns.every((k) => typeof k === 'string' && portKey.test(k)))
  )
    return { key: 'columns', message: '数据列必须是有效列名组成的数组' }
  if (
    n.op === 'index' &&
    'indices' in p &&
    (!Array.isArray(p.indices) || !p.indices.every(Number.isSafeInteger))
  )
    return { key: 'indices', message: '各轴索引必须是整数数组' }
  if (
    n.op === 'constant' &&
    'value' in p &&
    !['number', 'boolean', 'string'].includes(typeof p.value)
  )
    return { key: 'value', message: '常量值须为数值、布尔或文本' }
  const spec = p.data_spec
  if (
    spec != null &&
    (typeof spec !== 'object' ||
      typeof spec.dtype !== 'string' ||
      (spec.unit != null && typeof spec.unit !== 'string') ||
      (spec.semantic != null && typeof spec.semantic !== 'string') ||
      (spec.shape != null && (!Array.isArray(spec.shape) || !spec.shape.every(Number.isInteger))))
  )
    return { key: 'data_spec', message: '常量的数据规格格式有误' }
  for (const k of [
    'node_id',
    'property_id',
    'unit',
    'model_id',
    'version',
    'capture_kind',
    'name',
    'operation',
    'role',
    'mode',
    'method',
    'aggregation',
  ] as const) {
    const value = p[k]
    if (value != null && typeof value !== 'string') return { key: k, message: k + ' 必须是文本' }
  }
  for (const k of ['same_capture', 'independent'] as const) {
    if (k in p && typeof p[k] !== 'boolean') return { key: k, message: k + ' 必须是布尔值' }
  }
  for (const k of ['size', 'min', 'max', 'max_age_s'] as const) {
    const value = p[k]
    if (value != null && typeof value === 'object') return { key: k, message: k + ' 必须是数值' }
  }
  if (p.node_id && p.node_id !== p.node_id.trim())
    return { key: 'node_id', message: '实例 ID 含首尾空白，执行时会去掉这些空白' }
}

export function repairParameter(n: FlowNode, field: keyof NodeParams) {
  const p = n.params
  if (field === 'expression')
    p.expression = typeof p.expression === 'number' ? String(p.expression) : ''
  else if (field === 'columns') p.columns = columns(n)
  else if (field === 'indices') p.indices = []
  else if (field === 'node_id' && typeof p.node_id === 'string') p.node_id = p.node_id.trim()
  else delete p[field]
}
