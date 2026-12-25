import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { useHealth } from './useHealth'
import { LiveQueue, type Frame } from './liveQueue'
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
import { versionedPath } from '../api/nodes'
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
  let retry = 0
  let scheduled = 0
  let active: AbortController | undefined
  let queue = new LiveQueue()
  let handshake = false
  let warned = false
  let disposed = false
  const fetchTree = (signal?: AbortSignal) => request<Snapshot>('tree', 'GET', undefined, signal)
  function apply(snapshot: Snapshot) {
    health.apply(snapshot.health, [
      ...Object.values(snapshot.signals).map((s) => s.source_id),
      ...Object.values(snapshot.connections).map((c) => c.source_id),
    ])
    data.value = snapshot
    readings.value = new Map(Object.entries(snapshot.latest))
  }
  function applyFrame(frame: Frame) {
    health.update(frame.subscribers, frame.events)
    if (frame.events.some((e) => e.type.startsWith('alarm_'))) alarmVersion.value++
    for (const e of frame.events)
      if (e.samples) {
        const next = new Map(readings.value)
        for (const [id, sample] of Object.entries(e.samples)) next.set(id, sample)
        readings.value = next
      }
  }
  function cancelRefresh() {
    clearTimeout(scheduled)
    scheduled = 0
    active?.abort()
    active = undefined
  }
  async function refresh() {
    if (disposed) return
    cancelRefresh()
    const current = new AbortController()
    active = current
    try {
      // 结构连续变化时合并下一次读取。有限退避后仍有缺口，保留上次完整状态供手动重试。
      for (let attempt = 0; attempt <= 4; attempt++) {
        if (attempt) {
          await new Promise((resolve) => window.setTimeout(resolve, 125 * 2 ** (attempt - 1)))
          if (current.signal.aborted) return
        }
        const snapshot = await fetchTree(current.signal)
        if (current.signal.aborted) return
        const pending = queue.resume(snapshot.revision)
        if (!pending) {
          connected.value = false
          continue
        }
        apply(snapshot)
        pending.forEach(applyFrame)
        warned = false
        error.value = ''
        connected.value = handshake && ws?.readyState === WebSocket.OPEN
        return
      }
      error.value = '实时数据仍有缺口，请重试同步。'
    } catch {
      if (!current.signal.aborted) error.value = '无法读取模型，请检查后端服务后重试。'
    } finally {
      if (current === active) {
        active = undefined
        if (error.value) {
          connected.value = false
          queue.discard()
        }
      }
    }
  }
  function receive(frame: Frame, chars: number) {
    if (!handshake) {
      if (frame.kind !== 'resync') return
      // 推送序号只在后端当前进程内有效。旧连接或握手前发起的快照不能宣告同步完成。
      handshake = true
      queue = new LiveQueue()
      queue.discard(frame.revision)
      void refresh()
      return
    }
    if (error.value && !active) {
      queue.discard(frame.revision)
      return
    }
    const action = queue.push(frame, chars, !!active || !!scheduled)
    if (!action) return
    if (action === 'apply') return applyFrame(frame)
    connected.value = false
    if (!warned && action !== 'structure') {
      warned = true
      tell(
        action === 'overflow'
          ? '实时消息积压超限，增量有缺口，正在重新同步快照。'
          : '实时消息有缺口，正在重新同步快照。',
      )
    }
    if (!active && !scheduled) scheduled = window.setTimeout(refresh, 125)
  }
  function connect() {
    retry = 0
    const socket = new WebSocket(
      (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/live',
    )
    ws = socket
    socket.onmessage = (e) => {
      if (disposed || ws !== socket) return
      const frame: Frame = JSON.parse(e.data)
      receive(frame, e.data.length)
    }
    socket.onclose = () => {
      if (disposed || ws !== socket) return
      if (handshake) cancelRefresh()
      queue = new LiveQueue()
      handshake = false
      connected.value = false
      ws = undefined
      retry = window.setTimeout(connect, 1800)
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
        versionedPath('relations/' + encodeURIComponent(edge.relation_id), fresh),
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
    if (disposed || ws || retry) return
    void refresh()
    connect()
  }
  onScopeDispose(() => {
    disposed = true
    clearTimeout(timer)
    clearTimeout(retry)
    cancelRefresh()
    queue.discard()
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
