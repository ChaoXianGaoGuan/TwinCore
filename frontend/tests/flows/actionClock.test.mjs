import assert from 'node:assert/strict'
import test from 'node:test'
import { effectScope, nextTick, shallowRef } from 'vue'
import { runClock, useActionClock } from '../../src/modules/flows/useActionClock.ts'

test('服务器时间加上单调时钟的增量，旧响应回退到浏览器时间', () => {
  const clock = runClock(15, 800)
  assert.equal(clock(800), 15)
  assert.equal(clock(2050), 16.25)
  const before = Date.now() / 1000
  const local = runClock(undefined, 0)(0)
  assert.ok(local >= before && local <= Date.now() / 1000)
})

test('按运行详情校时，仅让到达截止时间且仍待确认的建议过期', async () => {
  const action = { status: 'pending', expires_at: 65 }
  const run = shallowRef({ server_time: 15, actions: [action] })
  const scope = effectScope()
  try {
    const { expired } = scope.run(() => useActionClock(() => run.value))
    assert.equal(expired(action), false)
    run.value = { ...run.value, server_time: 65 }
    await nextTick()
    assert.equal(expired(action), true)
    assert.equal(expired({ ...action, status: 'applied' }), false)
    assert.equal(expired({ ...action, expires_at: null }), false)
  } finally {
    scope.stop()
  }
})
