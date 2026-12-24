import { replayAt } from '../../shared/time.ts'
import { computed, ref, shallowRef, watch, type Ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { request } from '../../shared/api/api'
import type { Incident } from '../../shared/alarms'

export interface Analysis {
  ids: string[]
  start: number
  end: number
  stamp: number
  selected: string
  marks: boolean
  limits: boolean
}

function fresh(ids: string[], at?: number): Analysis {
  const end = at == null ? Math.ceil(Date.now() / 1000) : at + 300
  return {
    ids,
    start: end - (at == null ? 900 : 600),
    end,
    stamp: at ?? end,
    selected: ids[0] ?? '',
    marks: true,
    limits: true,
  }
}

export function useAnalysis(model: string, scalar: Ref<string[]>, selected: Ref<string>) {
  const route = useRoute(),
    router = useRouter()
  const state = ref(fresh([])),
    snapshot = shallowRef<Incident>()
  const generation = ref(0)
  const ready = ref(false),
    problem = ref('')
  const prefix = 'twincore.analysis.' + encodeURIComponent(model) + '.'
  const compare = computed({
    get: () => state.value.ids,
    set(ids: string[]) {
      state.value.ids = ids
      if (!ids.includes(state.value.selected)) state.value.selected = ids[0] ?? ''
    },
  })
  function read(key: string) {
    try {
      return sessionStorage.getItem(prefix + key)
    } catch {
      return null
    }
  }
  function save(key: string, data: string) {
    try {
      sessionStorage.setItem(prefix + key, data)
    } catch {
      throw Error('浏览器无法保存分析，请检查会话存储空间')
    }
  }
  // 小范围可直接分享。大范围使用独立键，避免新分析覆盖浏览器后退栈中的选择。
  function target(s: Analysis, event?: number, token?: string) {
    const query: Record<string, string> = { model }
    if (event) query.event = String(event)
    const json = JSON.stringify(s)
    if (s.ids.length <= 6 && encodeURIComponent(json).length < 1600) query.view = json
    else {
      query.ctx = token || crypto.randomUUID()
      save('view.' + query.ctx, json)
    }
    return { name: 'history', query }
  }
  function analyze(list: string[]) {
    const ids = list.filter((k) => scalar.value.includes(k))
    if (!ids.length) return
    try {
      router.push(target(fresh(ids)))
    } catch {
      router.push({ name: 'history', query: { ctx: 'unavailable', model } })
    }
  }
  let internal = ''
  function persist() {
    if (!ready.value || route.name !== 'history') return
    try {
      const dest = target(state.value, snapshot.value?.id, String(route.query.ctx || ''))
      const path = router.resolve(dest).fullPath
      if (route.fullPath !== path) {
        internal = path
        router.replace(dest)
      }
      save('last', path)
    } catch (e) {
      problem.value = (e as Error).message
    }
  }
  watch(state, persist, { deep: true })
  watch(scalar, (list) => {
    if (ready.value)
      compare.value = compare.value.filter((k) => list.includes(k) || k === snapshot.value?.node_id)
  })
  watch(
    () => route.fullPath,
    async (path, _, cleanup) => {
      if (path === internal && ready.value) {
        internal = ''
        return
      }
      internal = ''
      ready.value = false
      snapshot.value = undefined
      problem.value = ''
      if (route.name !== 'history') return
      const q = route.query
      const controller = new AbortController()
      cleanup(() => controller.abort())
      try {
        if (!Object.keys(q).length) {
          const last = read('last')
          if (last && last.startsWith('/history?')) {
            router.replace(last)
            return
          }
        }
        if (q.model != null && q.model !== model) throw Error('分析链接属于其他模型')
        let event: Incident | undefined
        if (q.event !== undefined) {
          if (typeof q.event !== 'string' || !/^[1-9]\d*$/.test(q.event))
            throw Error('告警编号无效')
          event = await request<Incident>('alerts/' + q.event, 'GET', undefined, controller.signal)
          if (controller.signal.aborted) return
          if (!event.node_id) throw Error('此告警未关联测点')
        }
        const raw = q.ctx ? read('view.' + q.ctx) : q.view
        if (q.view !== undefined && (typeof q.view !== 'string' || !q.view))
          throw Error('分析参数无效')
        if (q.ctx !== undefined && (!q.ctx || !raw)) throw Error('本标签页没有该组测点的分析记录')
        const initial = scalar.value.includes(selected.value) ? selected.value : scalar.value[0]
        const s: Analysis = raw
          ? JSON.parse(String(raw))
          : event
            ? fresh([event.node_id!], replayAt(event))
            : fresh(initial ? [initial] : [])
        if (
          !Array.isArray(s?.ids) ||
          new Set(s.ids).size !== s.ids.length ||
          ![s.start, s.end, s.stamp].every(
            (t) => Number.isFinite(t) && Math.abs(t) < 253402300000,
          ) ||
          !(s.start < s.end && s.stamp >= s.start && s.stamp <= s.end) ||
          typeof s.marks !== 'boolean' ||
          typeof s.limits !== 'boolean' ||
          (s.ids.length ? !s.ids.includes(s.selected) : s.selected !== '')
        )
          throw Error('分析参数无效')
        if (
          s.ids.some(
            (k) => typeof k !== 'string' || (!scalar.value.includes(k) && k !== event?.node_id),
          )
        )
          throw Error('所选测点已删除或不支持标量分析')
        snapshot.value = event
        generation.value++
        state.value = s
        ready.value = true
        persist()
      } catch (e) {
        if (!controller.signal.aborted) problem.value = (e as Error).message
      }
    },
    { immediate: true },
  )
  function reset() {
    router.replace(target(fresh([])))
  }
  return { state, generation, compare, snapshot, ready, problem, analyze, reset }
}
