import { ref, watch } from 'vue'
import type { Operation, Run } from './types'

// 每次读取运行详情都用服务器时间校准。两次读取间只累计单调时钟的增量。
export function runClock(serverTime = Date.now() / 1000, received = performance.now()) {
  return (current = performance.now()) => serverTime + Math.max(0, current - received) / 1000
}

export function useActionClock(run: () => Run) {
  const now = ref(0)
  let clock: () => number
  function sync() {
    now.value = clock()
  }
  function expired(op: Operation) {
    return op.status === 'pending' && op.expires_at != null && now.value >= op.expires_at
  }
  watch(
    run,
    (detail, _, cleanup) => {
      clock = runClock(detail.server_time)
      let timer: number | undefined
      function tick() {
        sync()
        let next = Infinity
        for (const op of detail.actions ?? []) {
          if (op.status === 'pending' && op.expires_at != null && op.expires_at > now.value)
            next = Math.min(next, op.expires_at)
        }
        if (Number.isFinite(next))
          timer = setTimeout(tick, Math.min(2 ** 31 - 1, Math.ceil((next - now.value) * 1000)))
      }
      tick()
      cleanup(() => clearTimeout(timer))
    },
    { immediate: true },
  )
  return { expired, sync }
}
