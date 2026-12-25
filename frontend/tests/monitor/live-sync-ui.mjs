// 只使用临时工作台的页面和模型。控制浏览器收到的帧和快照顺序，不访问已有服务。
import assert from 'node:assert/strict'
import { withDemo } from '../flows/demo-host.mjs'

async function fixture(api, host) {
  async function request(path, method = 'GET', data) {
    const response = await api.fetch(host + 'api/' + path, { method, data })
    assert.ok(response.ok(), await response.text())
    return response.json()
  }
  await request('schema', 'PUT', {
    name: '同步测试',
    entity_types: [
      { type_id: 'point', name: '测点', capabilities: { timeseries_signal: 'required' } },
    ],
  })
  await request('nodes', 'POST', {
    type_id: 'point',
    node_id: 'sensor',
    name: '临时传感器',
    value_type: 'number',
  })
  return request('tree')
}

await withDemo(
  async (host, browser) => {
    const page = await browser.newPage({ locale: 'zh-CN' })
    page.setDefaultTimeout(7000)
    const errors = []
    page.on('pageerror', (error) => errors.push(error.message))
    const tree = await fixture(page.request, host)
    const reading = (value) => ({
      value,
      collected_at: 1700000000 + value,
      source_id: 'manual',
      quality: 'good',
    })
    const snapshot = (revision, value = revision) => ({
      ...tree,
      revision,
      latest: { sensor: reading(value) },
    })
    let current = snapshot(30),
      calls = 0,
      alarms = 0
    let pause, channel
    await page.route('**/api/tree', async (route) => {
      calls++
      const json = current
      const held = pause
      pause = undefined
      if (held) {
        held.started.resolve()
        await held.release.promise
      }
      await route.fulfill({ json })
    })
    await page.route('**/api/alerts/active', (route) =>
      route.fulfill({ json: { items: Array.from({ length: alarms }, (_, id) => ({ id })) } }),
    )
    const send = (msg) => channel.send(JSON.stringify(msg))
    const resync = (revision) => send({ kind: 'resync', revision })
    await page.routeWebSocket('**/ws/live', (socket) => {
      channel = socket
      resync(current.revision)
    })
    const frame = (revision, event) =>
      send({
        revision,
        kind: 'change',
        subscribers: tree.health.subscribers,
        events: [event],
      })
    const sample = (revision, value = revision, extra = '') =>
      frame(revision, { type: 'samples_updated', samples: { sensor: reading(value) }, extra })
    const refresh = () => page.getByRole('button', { name: '刷新模型' }).click()
    async function holdSnapshot() {
      const held = { started: Promise.withResolvers(), release: Promise.withResolvers() }
      pause = held
      await refresh()
      const timeout = setTimeout(() => held.started.reject(Error('刷新后未请求模型快照')), 7000)
      try {
        await held.started.promise
      } finally {
        clearTimeout(timeout)
      }
      return held.release.resolve
    }
    const status = (text) => page.locator('header .status').filter({ hasText: text }).waitFor()
    const value = (n) => page.locator('.sample .measurement[title="' + n + '"]').waitFor()
    const count = (n) =>
      page
        .locator('.alarm-count')
        .filter({ hasText: String(n) })
        .waitFor()
    await page.goto(host + '#/instances?id=sensor')
    await status('实时同步')
    await value(30)

    // 快照只覆盖 30。其后多条样本与告警应按序生效，迟到的序号 31 必须忽略。
    let release = await holdSnapshot()
    sample(31)
    alarms = 1
    frame(32, { type: 'alarm_raised' })
    sample(33)
    release()
    await value(33)
    await count(1)
    sample(31, 999)
    alarms = 2
    frame(34, { type: 'alarm_raised' })
    await count(2)
    await value(33)
    console.log('✓ 回放快照之后的样本、告警，迟到帧不覆盖当前值')

    current = snapshot(34)
    release = await holdSnapshot()
    const before = calls
    for (let i = 35; i <= 67; i++) sample(i)
    await page.locator('.toast').filter({ hasText: '积压超限' }).waitFor()
    await status('正在重连')
    await value(33)
    for (let i = 68; i <= 72; i++) frame(i, { type: 'nodes_changed' })
    for (let i = 0; i < 10; i++) resync(72)
    sample(73)
    alarms = 3
    frame(74, { type: 'alarm_raised' })
    current = snapshot(72)
    release()
    await value(73)
    await count(3)
    await status('实时同步')
    assert.equal(calls, before + 1)
    console.log('✓ 超量后的结构变化及连续重同步合并为一次补读，未展示过期快照')

    current = snapshot(74)
    release = await holdSnapshot()
    const large = 'x'.repeat(600000)
    sample(75, 75, large)
    sample(76, 76, large)
    await status('正在重连')
    await page.locator('.toast').filter({ hasText: '积压超限' }).waitFor()
    current = snapshot(76)
    release()
    await value(76)
    await status('实时同步')
    console.log('✓ 未达帧数上限时，累计大消息也能触发缺口提示并恢复')

    const stalled = calls
    sample(90)
    await page.getByRole('alert').filter({ hasText: '仍有缺口' }).waitFor()
    await status('读取失败')
    await value(76)
    assert.equal(calls, stalled + 5)
    current = snapshot(90)
    await refresh()
    await value(90)
    await status('实时同步')
    console.log('✓ 快照持续落后时停止自动重试并保留上次读数，手动重试后恢复')

    current = snapshot(91, 999)
    release = await holdSnapshot()
    await channel.close()
    await status('正在重连')
    current = snapshot(0, 500)
    await value(500)
    await status('实时同步')
    release()
    sample(1, 501)
    await value(501)
    await status('实时同步')
    assert.deepEqual(errors, [])
    console.log('✓ 服务重启后从零接续，旧连接晚到快照不覆盖新读数')
  },
  { generic: true },
)
