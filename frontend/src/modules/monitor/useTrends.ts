import { onBeforeUnmount, shallowReactive, ref, watch, type ObjectDirective } from 'vue'
import { request } from '../../shared/api/api'
import type { Alarm } from '../../shared/alarms'
import type { Reading } from '../../shared/model'
import type { Analysis } from './useAnalysis'
import type { Gap } from './monitor'

type Extreme = { value: number; at: number }
interface Series {
  items: Reading[]
  gaps: Gap[]
  over_limit: boolean
  stats: { total: number; good: number; abnormal: number; min: Extreme | null; max: Extreme | null }
}

export function useTrends(s: Analysis) {
  const points = shallowReactive(new Map<string, Series>())
  const errors = shallowReactive(new Map<string, string>())
  const alarms = ref<Alarm[]>([]),
    warning = ref(''),
    version = ref(0)
  const visible = new Set<string>(),
    elements = new Map<string, HTMLElement>()
  let timer = 0,
    controller = new AbortController(),
    running = false
  const observer = new IntersectionObserver(
    (entries) => {
      for (const e of entries) {
        const k = (e.target as HTMLElement).dataset.key!
        if (e.isIntersecting) visible.add(k)
        else visible.delete(k)
      }
      schedule()
    },
    { rootMargin: '250px 0px' },
  )
  const vObserve: ObjectDirective<HTMLElement> = {
    mounted(el) {
      elements.set(el.dataset.key!, el)
      observer.observe(el)
    },
    unmounted(el) {
      observer.unobserve(el)
      visible.delete(el.dataset.key!)
      elements.delete(el.dataset.key!)
    },
  }
  function focus(k: string) {
    s.selected = k
    elements.get(k)?.scrollIntoView({ block: 'nearest' })
  }
  function schedule() {
    window.clearTimeout(timer)
    timer = window.setTimeout(load, 25)
  }
  // 同时只发一批。滚动后重新计算需求，避免为已滚过的卡片继续排队。
  async function load() {
    if (running || controller.signal.aborted) return
    const wanted = new Set([s.selected, ...visible])
    for (const k of points.keys()) {
      if (!s.ids.includes(k) || (points.size > 14 && !wanted.has(k))) points.delete(k)
    }
    const keys = [...wanted]
      .filter((k) => s.ids.includes(k) && !points.has(k) && !errors.has(k))
      .slice(0, 6)
    if (!keys.length) return
    running = true
    const { signal } = controller
    try {
      const result = await request<Record<string, Series>>(
        'history/trends',
        'POST',
        { node_ids: keys, start: s.start, end: s.end },
        signal,
      )
      if (!signal.aborted) for (const k of keys) if (s.ids.includes(k)) points.set(k, result[k])
    } catch (e) {
      if (!signal.aborted) for (const k of keys) errors.set(k, (e as Error).message)
    } finally {
      if (!signal.aborted) {
        running = false
        schedule()
      }
    }
  }
  watch([() => s.selected, () => s.ids.slice()], schedule)
  watch(
    [() => s.start, () => s.end, version],
    () => {
      controller.abort()
      controller = new AbortController()
      running = false
      points.clear()
      errors.clear()
      schedule()
    },
    { immediate: true },
  )
  watch(
    [() => s.start, () => s.end, () => s.marks, () => !!s.ids.length, version],
    async (_, __, cleanup) => {
      const abort = new AbortController()
      cleanup(() => abort.abort())
      warning.value = ''
      alarms.value = []
      if (!s.marks || !s.ids.length) return
      try {
        const data = await request<{ items: Alarm[]; truncated: boolean }>(
          'alerts/range?start=' + s.start + '&end=' + s.end,
          'GET',
          undefined,
          abort.signal,
        )
        if (!abort.signal.aborted) {
          alarms.value = data.items
          if (data.truncated) warning.value = '仅显示区间内最近 10000 条告警标记'
        }
      } catch {
        if (!abort.signal.aborted) warning.value = '告警标记读取失败'
      }
    },
    { immediate: true },
  )
  onBeforeUnmount(() => {
    observer.disconnect()
    controller.abort()
    window.clearTimeout(timer)
  })
  return { points, errors, alarms, warning, version, vObserve, focus }
}
