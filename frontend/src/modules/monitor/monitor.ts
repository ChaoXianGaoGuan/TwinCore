import type { Reading } from '../../shared/model'
export interface Alarm {
  rule_id: string|null
  id: number
  node_id: string | null
  created: number
  message: string
  acknowledged: boolean
}
export interface Page<T> {
  items: T[]
  truncated: boolean
}
export const qualities: Record<string, string> = {
  good: '有效',
  bad: '异常',
  stale: '过期',
  unavailable: '不可用',
}
export const kinds = { number: '数值', boolean: '布尔', string: '文本', waveform: '波形' }
export function value(r?: Reading) {
  if (!r) return '尚未采样'
  return r.value === null
    ? '—'
    : typeof r.value === 'boolean'
      ? r.value
        ? '真'
        : '假'
      : String(r.value)
}
export const clock = (s: number) => new Date(s * 1000).toLocaleTimeString('zh-CN', { hour12: false })
export const dateTime = (s: number) => new Date(s * 1000).toLocaleString('zh-CN', { hour12: false })
export function local(s: number) {
  const d = new Date(s * 1000)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 19)
}
export function atTime(rows: Reading[], at: number) {
  let lo = 0,
    hi = rows.length
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (rows[mid].collected_at <= at) lo = mid + 1
    else hi = mid
  }
  return rows[lo - 1] as Reading | undefined
}
export function stats(rows: Reading[]) {
  const nums = rows.flatMap((r) =>
    r.quality === 'good' && typeof r.value === 'number' ? [r.value] : [],
  )
  return nums.length ? { min: Math.min(...nums), max: Math.max(...nums), count: nums.length } : null
}
export function readViews(raw: string | null) {
  try {
    const parsed = JSON.parse(raw ?? '[]')
    if (Array.isArray(parsed))
      return parsed.filter(
        (v) =>
          typeof v?.name === 'string' &&
          Array.isArray(v.ids) &&
          v.ids.every((i: unknown) => typeof i === 'string'),
      ) as { name: string; ids: string[] }[]
  } catch {}
  return []
}
