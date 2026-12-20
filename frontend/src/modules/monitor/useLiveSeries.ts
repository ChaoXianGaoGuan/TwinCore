import { computed, onUnmounted, ref, shallowRef, watch, type Ref } from 'vue'
import { request } from '../../shared/api/api'
import type { Page } from '../../shared/api/page'
import type { Reading } from '../../shared/model'
import { useTwin } from '../../shared/stores/useTwin'

export function useLiveSeries(curve: Ref<string>, history: Ref<boolean>, group: Ref<string[]>) {
  const twin = useTwin()
  const data = computed(() => twin.data!)
  const now = ref(Date.now() / 1000)
  const timer = setInterval(() => {
    if (!history.value) now.value = Date.now() / 1000
  }, 3000)
  onUnmounted(() => clearInterval(timer))
  // 实时缓冲独立于历史策略。仅缓存本次页面收到的实际观测。
  const live = shallowRef(new Map<string, Reading[]>())
  watch(
    () => twin.readings,
    (readings) => {
      const next = new Map(live.value)
      for (const id of next.keys()) if (!readings.has(id)) next.delete(id)
      for (const [id, r] of readings) {
        const last = next.get(id) ?? []
        if (
          last.at(-1)?.collected_at === r.collected_at &&
          last.at(-1)?.value === r.value &&
          last.at(-1)?.quality === r.quality
        )
          continue
        next.set(id, [...last.filter((v) => v.collected_at >= Date.now() / 1000 - 900), r].slice(-1000))
      }
      live.value = next
      now.value = Date.now() / 1000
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
      if (!id || h) return
      try {
        const res = await request<Page<Reading>>(
          'signals/' +
            encodeURIComponent(id) +
            '/history/range?start=' +
            (now.value - 900) +
            '&end=' +
            (now.value + 1),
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
  const recent = (id: string) =>
    (live.value.get(id) ?? []).filter(
      (r) => r.collected_at >= now.value - 900 && r.collected_at <= now.value,
    )
  // 卡片仅预取少量近期历史，避免一次展示大模型时逐点拉取整段曲线。
  const previews = shallowRef(new Map<string, Reading[]>())
  watch(
    [group, history],
    async ([keys, h], _, clean) => {
      let cancelled = false
      clean(() => (cancelled = true))
      if (h) return
      const jobs = keys.slice(0, 12)
      const result = new Map<string, Reading[]>()
      async function work() {
        while (jobs.length && !cancelled) {
          const key = jobs.shift()!
          try {
            const samples = await request<Reading[]>(
              'signals/' + encodeURIComponent(key) + '/history?limit=120',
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
      (r) => r.collected_at >= now.value - 900 && r.collected_at < (current[0]?.collected_at ?? now.value),
    )
    return [...previous, ...current].sort((a, b) => a.collected_at - b.collected_at)
  }
  const series = computed(() => {
    const rows = saved.value.filter(
      (r) => r.collected_at >= now.value - 900 && r.collected_at <= now.value,
    )
    const seen = new Set(rows.map((r) => JSON.stringify([r.collected_at, r.value, r.quality])))
    return rows
      .concat(
        recent(curve.value).filter((r) => !seen.has(JSON.stringify([r.collected_at, r.value, r.quality]))),
      )
      .sort((a, b) => a.collected_at - b.collected_at)
  })
  watch(history, () => (now.value = Date.now() / 1000))
  return { now, spark, series, loadError }
}
