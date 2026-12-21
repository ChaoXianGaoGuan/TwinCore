import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { useHealth } from './useHealth'
import type { Health, Source } from '../health'
import { defineStore } from 'pinia'
import {
  indexModel,
  sameEdge,
  relationPayload,
  type EdgeDraft,
  type Edge,
  type Reading,
  type Snapshot,
} from '../model.ts'
import { request } from '../api/api'
export const useTwin = defineStore('twin', () => {
  const health = useHealth()
  const index = computed(() => data.value && indexModel(data.value))
  const selected = ref('')
  const notice = ref('')
  let timer = 0
  function tell(message: string) {
    notice.value = message
    clearTimeout(timer)
    timer = window.setTimeout(() => (notice.value = ''), 3500)
  }
  const data = shallowRef<Snapshot>()
  const readings = shallowRef(new Map<string, Reading>())
  const error = ref('')
  const connected = ref(false)
  const alarmVersion = ref(0)
  const busy = ref(false)
  let ws: WebSocket | undefined
  let retry = 0,
    revision = -1,
    generation = 0
  let disposed = false
  const fetchTree = () => request<Snapshot>('tree')
  function apply(snapshot: Snapshot) {
    health.apply(snapshot.health, [
      ...Object.values(snapshot.signals).map(s => s.source_id),
      ...Object.values(snapshot.connections).map(c => c.source_id),
    ])
    data.value = snapshot
    readings.value = new Map(Object.entries(snapshot.latest))
    revision = snapshot.revision
    connected.value = ws?.readyState === WebSocket.OPEN
    error.value = ''
  }
  // 读取期间若收到结构变化，合并成下一次读取。采样流只需回放尚未包含的增量。
  type Frame = {
    kind: string
    revision: number
    subscribers: Health['subscribers']
    events: { type: string; storage?: Health['storage']; source?: Source | string; samples?: Record<string, Reading> }[]
  }
  let loading = false
  let queued: Frame[] = []
  function receive(frame: Frame) {
    if (frame.kind === 'resync') {
      void refresh()
      return
    }
    if (loading) {
      queued.push(frame)
      return
    }
    if (frame.revision <= revision) return
    if (
      !data.value ||
      frame.revision !== revision + 1 ||
      frame.events.some((e) => e.type.endsWith('_changed'))
    ) {
      void refresh()
      return
    }
    health.update(frame.subscribers, frame.events)
    revision = frame.revision
    if (frame.events.some((e) => e.type.startsWith('alarm_'))) alarmVersion.value++
    for (const e of frame.events)
      if (e.samples) {
        const next = new Map(readings.value)
        for (const [id, sample] of Object.entries(e.samples)) next.set(id, sample)
        readings.value = next
      }
  }
  async function refresh() {
    const id = ++generation
    loading = true
    queued = []
    try {
      const snapshot = await fetchTree()
      if (id === generation) apply(snapshot)
    } catch {
      if (id === generation) error.value = '无法读取模型，请检查后端服务后重试。'
    } finally {
      if (id === generation) {
        loading = false
        const pending = queued
        queued = []
        if (!error.value) pending.forEach(receive)
      }
    }
  }
  function connect() {
    const socket = new WebSocket(
      (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/live',
    )
    ws = socket
    socket.onmessage = (e) => {
      const frame: Frame = JSON.parse(e.data)
      // 重连握手仅要求重取快照，此时不能把上次连接的状态展示为已同步。
      if (frame.kind === 'resync') connected.value = false
      receive(frame)
    }
    socket.onclose = () => {
      connected.value = false
      if (!disposed) retry = window.setTimeout(connect, 1800)
    }
  }
  async function save(edge: EdgeDraft, original: Edge | undefined, remove: boolean, modelId: string) {
    if (busy.value) throw Error('正在提交，请稍候。')
    busy.value = true
    try {
      // 后端 PUT 同时支持创建和覆盖。提交前核对旧值，避免把已删除的边重新创建。
      const fresh = await fetchTree()
      if (fresh.model_id !== modelId || !sameEdge(original, fresh.relations[edge.relation_id])) {
        throw Error('关系或模型已在其他窗口更改。请关闭面板，核对后重新编辑。')
      }
      await request(
        'relations/' + encodeURIComponent(edge.relation_id),
        remove ? 'DELETE' : 'PUT',
        remove ? undefined : relationPayload(edge, original),
      )
    } finally {
      await refresh()
      busy.value = false
    }
  }

  // 模板和节点编辑保留独立草稿。拒绝跨库或基于过期结构版本的提交。
  async function mutate<T>(base: Snapshot, path: string, method: string, body?: unknown) {
    if (busy.value) throw Error('正在提交，请稍候。')
    busy.value = true
    try {
      const current = await fetchTree()
      if (
        current.model_id !== base.model_id ||
        current.structure_revision !== base.structure_revision ||
        JSON.stringify(current.template) !== JSON.stringify(base.template)
      )
        throw Error('模型已变化，请关闭面板后重新打开并核对。')
      return await request<T>(path, method, body)
    } finally {
      await refresh()
      busy.value = false
    }
  }
  function start() {
    if (ws) return
    void refresh()
    connect()
  }
  onScopeDispose(() => {
    disposed = true
    clearTimeout(timer)
    clearTimeout(retry)
    ws?.close()
  })
  return {
    data,
    index,
    selected,
    notice,
    tell,
    readings,
    error,
    connected,
    alarmVersion,
    busy,
    start,
    refresh,
    save,
    mutate,
  }
})
