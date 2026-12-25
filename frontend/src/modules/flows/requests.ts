import { onScopeDispose, ref, shallowRef, watch } from 'vue'
import { request } from '../../shared/api/api'
import { useTwin } from '../../shared/stores/useTwin'

export function message(error: unknown) {
  return error instanceof DOMException && error.name === 'TimeoutError'
    ? '请求超时，请先刷新核对执行状态。'
    : error instanceof TypeError
      ? '无法完成请求，请检查后端服务。'
      : (error as Error).message
}

// 切换会话或历史版本时，旧数据与迟到响应不能进入新详情页。
export function useEndpoint<T>(path: string | (() => string)) {
  const data = shallowRef<T>()
  const error = ref('')
  const loading = ref(false)
  let active: AbortController | undefined
  const source = () => (typeof path === 'string' ? path : path())
  async function load(reset = false) {
    active?.abort()
    if (reset) data.value = undefined
    error.value = ''
    loading.value = false
    const url = source()
    if (!url) return
    const ctrl = (active = new AbortController())
    loading.value = true
    try {
      const result = await request<T>(url, 'GET', undefined, ctrl.signal)
      if (!ctrl.signal.aborted) data.value = result
    } catch (e) {
      if (!ctrl.signal.aborted) error.value = message(e)
    } finally {
      if (!ctrl.signal.aborted) loading.value = false
    }
  }
  watch(source, () => load(true), { immediate: true })
  onScopeDispose(() => active?.abort())
  return { data, error, loading, reload: () => load(false) }
}

export function useCommand() {
  const pending = ref(false),
    failure = ref('')
  const twin = useTwin()
  const model = twin.data?.model_id
  let disposed = false
  onScopeDispose(() => (disposed = true))
  async function submit(fn: () => Promise<void>) {
    if (disposed || pending.value) return
    failure.value = ''
    pending.value = true
    try {
      if (model !== twin.data?.model_id || twin.error)
        throw Error('当前工作台不可用，请刷新后重试。')
      await fn()
    } catch (e) {
      if (!disposed) failure.value = message(e)
    } finally {
      pending.value = false
    }
  }
  return { pending, failure, submit }
}

export const key = (s: string) => encodeURIComponent(s)
export const queryId = (v: unknown) => (typeof v === 'string' ? v : '')
export const newId = (prefix: string) =>
  prefix +
  '_' +
  Array.from(crypto.getRandomValues(new Uint8Array(8)), (byte) =>
    byte.toString(16).padStart(2, '0'),
  ).join('')
export function display(v: unknown) {
  if (v == null) return '—'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}
export const modes = { live: '实时计算', history: '历史批处理', replay: '历史回放' }
export const runStates = {
  queued: '排队中',
  running: '运行中',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
  interrupted: '已中断',
}
export const actionStates = {
  simulated: '仅记录',
  pending: '待确认',
  executing: '正在执行',
  applied: '仿真已执行',
  rejected: '已拒绝',
  failed: '执行失败',
  unknown: '结果未知',
}
