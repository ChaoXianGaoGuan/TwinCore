import type { Reading } from '../../shared/model'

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
