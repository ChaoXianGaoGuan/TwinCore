import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'
import { setImmediate } from 'node:timers/promises'
import { createPinia, disposePinia, setActivePinia } from 'pinia'
import { effectScope, nextTick, ref } from 'vue'

// 在 Node 中按 Vite 的规则解析工作台内部省略 .ts 的导入。
const hooks = registerHooks({
  resolve(id, context, next) {
    if (context.parentURL?.endsWith('.ts') && id.startsWith('.') && !id.endsWith('.ts'))
      return next(id + '.ts', context)
    return next(id, context)
  },
})
const { useLiveSeries } = await import('../../src/modules/monitor/useLiveSeries.ts')
const { useTwin } = await import('../../src/shared/stores/useTwin.ts')
hooks.deregister()

const sample = (value, at, extra = {}) => ({
  source_id: 'lab',
  quality: 'good',
  source_at: at,
  collected_at: at,
  value,
  ...extra,
})
const values = (rows) => rows.map((r) => r.value)

function monitor(t, { hidden = false, ids = ['a'], pinned = 'a', historyRows = [] } = {}) {
  t.mock.timers.enable({ apis: ['Date', 'setInterval'], now: 10_000_000 })
  const calls = []
  t.mock.method(globalThis, 'fetch', async (path) => {
    const url = new URL(path, 'http://localhost')
    calls.push(url)
    const items = await historyRows
    return Response.json(url.pathname.endsWith('/range') ? { items } : items)
  })
  const pinia = createPinia()
  setActivePinia(pinia)
  const twin = useTwin()
  const signals = Object.fromEntries(
    [...ids, 'a', 'b', 'pin'].map((id) => [id, { value_type: 'number', history: { mode: 'all' } }]),
  )
  signals.a.history.mode = 'disabled'
  signals.image = { value_type: 'array' }
  signals.wave = { value_type: 'waveform' }
  twin.data = { signals }
  const scope = effectScope()
  t.after(() => {
    scope.stop()
    disposePinia(pinia)
  })
  const history = ref(hidden)
  const group = ref(ids)
  const curve = ref(pinned)
  const chart = scope.run(() => useLiveSeries(curve, history, group))
  const push = async (batch) => {
    twin.readings = new Map(Object.entries(batch))
    await nextTick()
  }
  return { ...chart, history, group, curve, calls, push }
}

test('历史页不积累实时曲线，切回时按当前时间拉取旧历史并立即显示最新读数', async (t) => {
  const { history, series, spark, push, calls } = monitor(t, {
    hidden: true,
    historyRows: [sample(0, 11990)],
  })
  t.mock.timers.tick(2_000_000)
  for (let i = 1; i <= 3; i++) await push({ a: sample(i, 11997 + i) })
  assert.deepEqual(calls, [])
  assert.deepEqual(spark('a'), [])
  history.value = false
  await nextTick()
  assert.deepEqual(values(series.value), [3])
  await setImmediate()
  const range = calls.find((url) => url.pathname.endsWith('/range'))
  assert.deepEqual(Object.fromEntries(range.searchParams), { start: '11100', end: '12001' })
  assert.deepEqual(values(series.value), [0, 3])
  assert.deepEqual(values(spark('a')), [0, 3])
  history.value = true
  await nextTick()
  assert.deepEqual(series.value, [])
  assert.deepEqual(spark('a'), [])
})

test('只保留当前标量范围与固定主图，换组即移除离开的测点', async (t) => {
  const { group, curve, series, spark, push, calls } = monitor(t, {
    ids: ['a', 'image', 'wave'],
    pinned: 'pin',
  })
  for (const value of [1, 2]) {
    const row = sample(value, 10000)
    await push({ a: row, b: row, pin: row, image: row, wave: row })
  }
  assert.deepEqual(values(series.value), [1, 2])
  assert.deepEqual(values(spark('a')), [1, 2])
  for (const id of ['b', 'image', 'wave']) assert.deepEqual(spark(id), [])
  group.value = ['b']
  await nextTick()
  assert.deepEqual(spark('a'), [])
  assert.deepEqual(values(spark('b')), [2])
  assert.deepEqual(values(series.value), [1, 2])
  curve.value = 'wave'
  await nextTick()
  assert.deepEqual(spark('pin'), [])
  assert.deepEqual(series.value, [])
  assert.ok(calls.every((url) => !/image|wave/.test(url.pathname)))
  await push({})
  assert.deepEqual(spark('b'), [])
})

test('实时值和历史按观测身份合并，连续异常只在首次发现时断线', async (t) => {
  const first = sample(0, 9950, { observation_id: 'original' })
  const { series, push } = monitor(t, { historyRows: [first] })
  await setImmediate()
  await push({ a: { ...first, collected_at: 9960 } })
  const stale = sample(null, 1, { quality: 'stale', collected_at: 9970 })
  await push({ a: stale })
  await push({ a: { ...stale, collected_at: 9980 } })
  const recovery = sample(5, 9990)
  await push({ a: recovery })
  await push({ a: { ...recovery } })
  await push({ a: sample(7, 10001) })
  assert.deepEqual(series.value, [first, stale, recovery])
  t.mock.timers.tick(3000)
  assert.deepEqual(values(series.value), [0, null, 5, 7])
})

test('断点滚出时间窗后，持续上报同一异常不会把断点移回窗内', async (t) => {
  const { series, push } = monitor(t)
  const bad = sample(null, 10000, { quality: 'bad' })
  await push({ a: bad })
  t.mock.timers.tick(903_000)
  await push({ a: { ...bad, collected_at: 10903 } })
  assert.deepEqual(series.value, [])
  await push({ a: sample(8, 10903) })
  assert.deepEqual(values(series.value), [8])
})

test('关闭历史写入仍能看实时观测，每点至多 1000 条，空闲时也按 15 分钟滚动', async (t) => {
  const { series, spark, push } = monitor(t)
  for (let i = 0; i < 1002; i++) await push({ a: sample(i, 10000) })
  assert.equal(series.value.length, 1000)
  assert.equal(series.value[0].value, 2)
  assert.equal(spark('a').at(-1).value, 1001)
  t.mock.timers.tick(900_000)
  assert.equal(series.value.length, 1000)
  t.mock.timers.tick(3000)
  assert.deepEqual(series.value, [])
  assert.deepEqual(spark('a'), [])
})

test('卡片仅预取范围内前 12 点', async (t) => {
  const ids = Array.from({ length: 20 }, (_, i) => 'p' + i)
  const { calls } = monitor(t, { ids })
  await setImmediate()
  const cards = calls.filter((url) => url.searchParams.get('limit') === '120')
  assert.deepEqual(
    cards.map((url) => url.pathname),
    ids.slice(0, 12).map((id) => '/api/signals/' + id + '/history'),
  )
})

test('离开实时页后忽略迟到的预取和主图响应，不再启动后续请求', async (t) => {
  const { promise, resolve } = Promise.withResolvers()
  const { history, calls, series, spark } = monitor(t, {
    ids: ['a', 'b', 'pin'],
    historyRows: promise,
  })
  history.value = true
  await nextTick()
  resolve([sample(8, 9990)])
  await setImmediate()
  assert.equal(calls.length, 3)
  assert.deepEqual(series.value, [])
  assert.deepEqual(spark('a'), [])
})
