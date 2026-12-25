import { timelineAt } from '../../shared/time.ts'
import { isScalar } from '../../shared/dataSpec.ts'
import { computed, ref, shallowRef, triggerRef, watch, type Ref } from 'vue'
import { request } from '../../shared/api/api'
import { nodePath } from '../../shared/api/nodes'
import type { Page } from '../../shared/api/page'
import type { Reading } from '../../shared/model'
import { useTwin } from '../../shared/stores/useTwin'

const windowSeconds = 900
const maxReadings = 1000

function repeated(previous: Reading | undefined, row: Reading) {
  if (!previous || previous.source_id !== row.source_id || previous.quality !== row.quality)
    return false
  // 同一段异常只在首次发现时断线。重复轮询同一观测也不追加曲线点。
  return (
    row.quality !== 'good' ||
    (row.observation_id && row.observation_id === previous.observation_id) ||
    (previous.collected_at === row.collected_at &&
      previous.value === row.value &&
      timelineAt(previous) === timelineAt(row))
  )
}

function trim(rows: Reading[], start: number) {
  let count = Math.max(0, rows.length - maxReadings)
  // 最后一条即使移出可见窗口，也用于识别持续的异常或重复轮询。
  while (count + 1 < rows.length && timelineAt(rows[count]) < start) count++
  if (count) rows.splice(0, count)
}

export function useLiveSeries(curve: Ref<string>, history: Ref<boolean>, group: Ref<string[]>) {
  const twin = useTwin()
  const data = computed(() => twin.data!)
  const scalar = (id: string) => !!data.value.signals[id] && isScalar(data.value.signals[id])
  const now = ref(Date.now() / 1000)
  const live = shallowRef(new Map<string, Reading[]>())
  const active = computed(() => {
    const ids = new Set<string>()
    if (!history.value) {
      for (const id of group.value) if (scalar(id)) ids.add(id)
      // 固定主图可以在当前卡片范围之外。
      if (scalar(curve.value)) ids.add(curve.value)
    }
    return ids
  })
  watch(
    history,
    (hidden, _, clean) => {
      if (hidden) return
      const timer = setInterval(() => {
        now.value = Date.now() / 1000
        for (const rows of live.value.values()) trim(rows, now.value - windowSeconds)
      }, 3000)
      clean(() => clearInterval(timer))
    },
    { immediate: true },
  )
  // 历史页解除对共享读数的订阅。返回时即使没有新推送，也从当前快照开始缓冲。
  watch(
    [active, () => (active.value.size ? twin.readings : null)],
    ([ids, readings]) => {
      const cache = live.value
      if (!readings) {
        cache.clear()
        triggerRef(live)
        return
      }
      now.value = Date.now() / 1000
      const start = now.value - windowSeconds
      for (const id of cache.keys()) if (!ids.has(id) || !readings.has(id)) cache.delete(id)
      for (const id of ids) {
        const row = readings.get(id)
        if (!row) continue
        const rows = cache.get(id) ?? []
        if (repeated(rows.at(-1), row)) continue
        rows.push(row)
        trim(rows, start)
        cache.set(id, rows)
      }
      triggerRef(live)
    },
    { immediate: true },
  )
  const saved = shallowRef<Reading[]>([]),
    loadError = ref('')
  watch(
    [curve, history, data],
    async ([id, h], _, clean) => {
      let stale = false
      clean(() => (stale = true))
      saved.value = []
      loadError.value = ''
      if (h || !scalar(id)) return
      const end = Date.now() / 1000
      try {
        const res = await request<Page<Reading>>(
          nodePath(
            id,
            'history/range',
            new URLSearchParams({
              start: String(end - windowSeconds),
              end: String(end + 1),
            }),
          ),
        )
        if (!stale) {
          saved.value = res.items
          if (res.truncated) loadError.value = '历史仅显示最近 10000 条'
        }
      } catch {
        if (!stale) loadError.value = '历史读取失败，仅显示实时观测'
      }
    },
    { immediate: true },
  )
  const inWindow = (r: Reading) => {
    const stamp = timelineAt(r)
    return stamp >= now.value - windowSeconds && stamp <= now.value
  }
  const recent = (id: string) => (live.value.get(id) ?? []).filter(inWindow)
  // 卡片仅预取少量近期历史，避免一次展示大模型时逐点拉取整段曲线。
  const previews = shallowRef(new Map<string, Reading[]>())
  watch(
    [group, history, data],
    async ([keys, h], _, clean) => {
      let cancelled = false
      clean(() => (cancelled = true))
      previews.value = new Map()
      if (h) return
      const jobs = keys.slice(0, 12).filter(scalar)
      const result = new Map<string, Reading[]>()
      async function work() {
        while (jobs.length && !cancelled) {
          const key = jobs.shift()!
          try {
            const samples = await request<Reading[]>(
              nodePath(key, 'history', new URLSearchParams({ limit: '120' })),
            )
            result.set(key, samples)
          } catch {
            /* 缩略图失败时仍可查看实时值和主图。 */
          }
        }
      }
      await Promise.all([work(), work()])
      if (!cancelled) previews.value = result
    },
    { immediate: true },
  )
  function spark(id: string) {
    const current = recent(id)
    const previous = (previews.value.get(id) ?? []).filter(
      (r) =>
        timelineAt(r) >= now.value - windowSeconds &&
        timelineAt(r) < (current.length ? timelineAt(current[0]) : now.value),
    )
    return [...previous, ...current].sort((a, b) => timelineAt(a) - timelineAt(b))
  }
  const series = computed(() => {
    const rows = saved.value.filter(inWindow)
    const identity = (r: Reading) =>
      JSON.stringify([
        r.source_id,
        r.quality,
        r.observation_id ?? [r.collected_at, timelineAt(r), r.value],
      ])
    const seen = new Set(rows.map(identity))
    return rows
      .concat(recent(curve.value).filter((r) => !seen.has(identity(r))))
      .sort((a, b) => timelineAt(a) - timelineAt(b))
  })
  return { now, spark, series, loadError }
}
