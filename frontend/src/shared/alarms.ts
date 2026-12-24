import type { Rule, Reading } from './model'

export interface Alarm {
  rule_id: string | null
  id: number
  node_id: string | null
  created: number
  mark_at?: number
  message: string
  acknowledged: boolean
}

export interface Incident extends Alarm {
  topic: string
  active: boolean
  acknowledged_at: number | null
  recovered_at: number | null
  close_reason: string | null
  rule: Rule | null
  sample: Reading | null
}
export const operations = {
  gt: '大于',
  gte: '大于等于',
  lt: '小于',
  lte: '小于等于',
  eq: '等于',
  ne: '不等于',
}

export function condition(rule: Rule) {
  const v = rule.threshold
  return (
    operations[rule.operator] +
    ' ' +
    (typeof v === 'boolean' ? (v ? '真' : '假') : typeof v === 'string' ? JSON.stringify(v) : v)
  )
}
