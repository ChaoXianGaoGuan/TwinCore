import { timelineAt } from '../../shared/time.ts'
import type { Reading } from '../../shared/model'

export function atTime(rows: Reading[], at: number) {
  let lo = 0,
    hi = rows.length
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (timelineAt(rows[mid]) <= at) lo = mid + 1
    else hi = mid
  }
  return rows[lo - 1] as Reading | undefined
}
export interface Gap {
  start: number
  end: number
  kind: 'source' | 'suspected'
}

// 疑似缺口的两端是实测值，来源故障则从检测时刻起算。
export function blocked(gaps: Gap[], at: number, previous = at) {
  return gaps.some((g) => (g.kind === 'source' ? at >= g.start : at > g.start) && previous < g.end)
}

export function readingAt(series: { items: Reading[]; gaps: Gap[] } | undefined, at: number) {
  if (!series) return
  const row = atTime(series.items, at)
  if (row && !blocked(series.gaps, at, timelineAt(row))) return row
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
