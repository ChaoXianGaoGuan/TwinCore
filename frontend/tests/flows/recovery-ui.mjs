// 用临时工作台复现并发保存、归档追溯、跨页检索和非光镊仿真。不连接已有工作台。
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { setTimeout as delay } from 'node:timers/promises'
import { withDemo } from './demo-host.mjs'

const node = (id, op, params, inputs = {}, x = 10, y = 10) => ({
  id,
  op,
  params,
  inputs,
  x,
  y,
  name: id,
})
const link = (node) => ({ node })
const constant = node('number', 'constant', { value: 10 })
const preview = node('result', 'preview', {}, { x: link('number') }, 255)
const signal = node('sensor', 'signal', { node_id: 'a', capture_kind: 'fast', same_capture: true })

function fixture(page, host) {
  const button = (name) => page.getByRole('button', { name, exact: true })
  const click = (name) => button(name).click()
  const text = (s) => page.getByText(s, { exact: true }).first().waitFor()
  const follow = (name) => page.getByRole('link', { name, exact: true }).click()
  const label = (name) => page.getByLabel(name).first()
  const open = (path) => page.goto(host + '#/' + path)
  async function api(path, method = 'GET', data) {
    const response = await page.request.fetch(host + 'api/' + path, { method, data })
    assert.ok(response.ok(), method + ' ' + path + ' ' + (await response.text()).slice(0, 600))
    return response.json()
  }
  async function publish(id, nodes, trigger) {
    await api('pipelines/' + id, 'PUT', { id, name: id, nodes, trigger })
    return api('pipelines/' + id + '/publish', 'POST', { version: 1 })
  }
  async function submit(name, method, status = 200) {
    const reply = page.waitForResponse((r) => r.request().method() === method)
    await click(name)
    const response = await reply
    assert.equal(response.status(), status, await response.text())
    return response.json()
  }
  return { page, button, click, text, follow, label, open, api, publish, submit }
}

async function initialize({ api }) {
  await api('schema', 'PUT', {
    name: '临时测试',
    entity_types: [
      {
        type_id: 'point',
        name: '测点',
        capabilities: { timeseries_signal: 'required' },
        properties: [{ property_id: 'diameter', value_type: 'number', name: '直径' }],
      },
    ],
  })
  await api('nodes', 'POST', {
    type_id: 'point',
    node_id: 'a',
    name: '测试测点',
    source_id: 'lab',
    value_type: 'number',
    properties: { diameter: 25.4 },
  })
  const t = Date.now() / 1000
  await api('sessions', 'POST', {
    session_id: 'session',
    source_id: 'lab',
    started_at: t - 1,
    name: '普通仿真',
  })
  await api('captures', 'POST', {
    session_id: 'session',
    capture_id: 'frame',
    source_id: 'lab',
    kind: 'fast',
    context: { valid: true },
    started_at: t,
    ended_at: t,
    samples: { a: { collected_at: t, value: 42 } },
  })
}

async function waitRun(api, job) {
  const deadline = Date.now() + 15000
  while (Date.now() < deadline) {
    const run = await api('runs/' + job.id)
    if (run.status === 'succeeded') return run
    assert.ok(['queued', 'running'].includes(run.status), run.error)
    await delay(25)
  }
  assert.fail('运行未完成 ' + job.id)
}

async function simulation({ api, publish, open, label, click, submit, text, page }) {
  const config = await api('algorithms')
  assert.equal(config.simulation, true)
  assert.equal(config.optical_demo, false)
  const action = node(
    'output',
    'action',
    { operation: 'set_output' },
    { setting: link('sensor') },
    255,
  )
  await publish('generic', [signal, action])
  await open('experiments')
  await text('普通仿真')
  await open('pipelines')
  await text('generic')
  await open('pipelines?id=generic')
  await click('运行')
  await label('输入批次').selectOption('frame')
  const run = await submit('确认运行', 'POST', 202)
  await text('待确认')
  assert.equal((await api('runs/' + run.id)).actions[0].status, 'pending')
  await click('核对仿真参数')
  await submit('确认执行仿真', 'POST')
  await text('回读一致')
  await publish('invalid_check', [
    signal,
    { ...action, params: { operation: 'invalid_verification' } },
  ])
  await open('pipelines?id=invalid_check')
  await click('运行')
  await label('输入批次').selectOption('frame')
  await submit('确认运行', 'POST', 202)
  await click('核对仿真参数')
  const unknown = await submit('确认执行仿真', 'POST')
  assert.equal(unknown.status, 'unknown')
  assert.equal(unknown.result.readback.setting, 42)
  await text('结果未知')
  await text('复测无效')
  assert.equal(await page.getByText('回读一致', { exact: true }).getAttribute('data-tone'), 'warn')
  assert.equal(await page.getByText('仿真已执行', { exact: true }).count(), 0)
  await page.getByText('完整参数与执行回执', { exact: true }).click()
  await page.locator('details[open] pre').filter({ hasText: '"valid": false' }).waitFor()
  console.log('✓ 非光镊仿真仅使用普通批次，回读一致而复测无效时显示未知和原始回执')
}

async function runHistory({ page, api, open, text, click, label, follow, button }) {
  const path = 'pipelines/invalid_check/runs'
  const replay = async () =>
    waitRun(api, await api(path, 'POST', { mode: 'replay', session_id: 'session' }))
  const choices = page.locator('.flow-list .flow-choice')
  await open('experiments')
  await text('普通仿真')
  await open('runs?pipeline=invalid_check')
  await text('复测无效')
  await page.getByText('完整参数与执行回执', { exact: true }).click()
  // 同页链接移除了选中参数时，仍要固定当前默认首条。
  await open('runs?pipeline=invalid_check')
  await page.waitForURL(/pipeline=invalid_check&id=run_/)
  const receipt = page.locator('details[open] pre').filter({ hasText: '"valid": false' })
  await receipt.waitFor()
  const original = page.url()
  await replay()
  await choices.nth(1).waitFor()
  assert.equal(page.url(), original)
  assert.equal(await receipt.isVisible(), true)
  await click('最新')
  await receipt.waitFor({ state: 'detached' })
  for (let i = 0; i < 49; i++) await replay()
  await open('runs?pipeline=invalid_check')
  await label('自动刷新').uncheck()
  await click('刷新运行记录')
  await choices.nth(49).waitFor()
  assert.equal(await page.getByText('仿真操作结果未知', { exact: true }).count(), 0)
  // 翻页前有一条新运行插到最前面。旧页的第 51 条仍应恰好在下一页首行。
  await replay()
  await click('下一页')
  await text('复测无效')
  assert.equal(await choices.count(), 1)
  await choices.first().click()
  await page.waitForURL(/before_id=.*&id=run_/)
  await page.reload()
  await text('复测无效')
  await click('上一页')
  await choices.nth(49).waitFor()
  await click('最新')
  await choices.nth(49).waitFor()
  await api('pipelines/invalid_check?version=1', 'DELETE')
  await label('仅结果未知').check()
  await text('仿真操作结果未知')
  await text('复测无效')
  await follow('查看流程版本')
  await text('已归档 · 只读')
  await open('runs?pipeline=invalid_check&unknown_only=1')
  await text('仿真操作结果未知')
  assert.equal(await label('筛选流程').inputValue(), 'invalid_check')
  assert.match(await label('筛选流程').locator('option:checked').innerText(), /历史流程/)
  await label('筛选流程').selectOption('generic')
  await text('当前范围内没有结果未知的仿真操作。')
  await label('筛选流程').selectOption('')
  await text('复测无效')
  assert.equal(await button('确认执行仿真').count(), 0)
  console.log('✓ 跨页插入、回到最新、归档后按未知回执筛选，保留旧运行链接')
}

async function actionDeadline({ page, api, publish, open, label, click, button, text, submit }) {
  const action = node(
    'output',
    'action',
    { operation: 'expiry_test' },
    { setting: link('sensor') },
    255,
  )
  await publish('expiry', [signal, action])
  const run = await waitRun(
    api,
    await api('pipelines/expiry/runs', 'POST', { capture_id: 'frame' }),
  )
  assert.equal(typeof run.server_time, 'number')
  assert.equal(run.actions[0].status, 'pending')
  // 偏移服务器时钟，等弹窗可用再推进时间，慢机器无需赶在短截止时间前完成渲染。
  const route = '**/api/runs/' + run.id
  await page.clock.install()
  await page.route(route, async (request) => {
    const server_time = run.server_time + 3600
    const actions = [{ ...run.actions[0], expires_at: server_time + 60 }]
    await request.fulfill({ json: { ...run, server_time, actions } })
  })
  await open('runs?id=' + run.id)
  await label('自动刷新').uncheck()
  await click('核对仿真参数')
  assert.ok(await button('确认执行仿真').isEnabled())
  await page.clock.fastForward(61_000)
  await page.getByRole('alert').filter({ hasText: '建议已过期' }).waitFor()
  assert.ok(await button('确认执行仿真').isDisabled())
  await click('取消')
  await text('已过期')
  assert.ok(await button('核对仿真参数').isDisabled())
  assert.ok(await button('拒绝').isEnabled())
  assert.equal((await api('runs/' + run.id)).actions[0].status, 'pending')

  // 恢复真实运行详情，另一客户端抢先拒绝，已打开的对话框也必须更新。
  await page.unroute(route)
  await click('刷新运行记录')
  await click('核对仿真参数')
  await api('actions/' + run.actions[0].id + '/reject', 'POST', {})
  await submit('确认执行仿真', 'POST', 409)
  await page.getByRole('alert').filter({ hasText: '已处理' }).waitFor()
  await page.getByRole('button', { name: '确认执行仿真', disabled: true }).waitFor()
  await click('取消')
  await text('已拒绝')
  console.log('✓ 服务器校时、弹窗期间过期拦截，后台并发拒绝后保留 409 提示并刷新状态')
}

async function scheduling({ api, publish, open, page, button, click, submit, text, label }) {
  const first = await publish('scheduled', [constant, preview], { kind: 'interval', seconds: 3600 })
  await api('pipelines/scheduled/enabled', 'POST', { version: 1, enabled: true })
  const second = await api('pipelines/scheduled', 'PUT', { ...first, trigger: { kind: 'manual' } })
  await open('pipelines')
  const card = page.locator('article').filter({ hasText: 'scheduled' })
  await card.waitFor()
  const summary = await card.innerText()
  assert.match(summary, /草稿\s*v2[\s\S]*手动运行/)
  assert.match(summary, /调度中\s*v1[\s\S]*每 3600 秒/)
  await card.getByRole('link', { name: '打开画布' }).click()
  await click('暂停调度')
  await submit('确认暂停', 'POST')
  await click('启用调度')
  await page
    .getByRole('dialog')
    .getByText(/发布版 v1/)
    .waitFor()
  await page.getByRole('dialog').getByText('每 3600 秒').waitFor()
  const resumed = await submit('确认启用', 'POST')
  assert.equal(resumed.published_version, 1)
  assert.equal(resumed.enabled, true)
  assert.ok(await button('运行').isDisabled())
  await page.locator('.node-heading[title="number · number"]').click()
  await label('常量值').fill('42')
  await label('常量类型').selectOption('boolean')
  await click('撤销')
  assert.equal(await label('常量类型').inputValue(), 'number')
  assert.equal(await label('常量值').inputValue(), '42')
  await click('重做')
  assert.equal(await label('常量类型').inputValue(), 'boolean')
  await click('撤销')
  const cancelled = page.waitForEvent('dialog').then((d) => d.dismiss())
  await label('切换流程版本').selectOption('1')
  await cancelled
  assert.equal(await label('切换流程版本').inputValue(), '')
  assert.equal(await label('常量值').inputValue(), '42')
  await api('pipelines/scheduled', 'PUT', { ...second, name: '远端版本' })
  await click('暂停调度')
  await submit('确认暂停', 'POST')
  assert.equal(await label('常量值').inputValue(), '42')
  await submit('保存草稿', 'PUT', 409)
  await page.getByText(/本地修改已保留/).waitFor()
  const local = await submit('另存为新流程', 'PUT')
  assert.notEqual(local.id, second.id)
  assert.equal(local.nodes[0].params.value, 42)
  assert.equal(local.version, 1)
  assert.equal(local.published_version, null)
  await page.waitForURL('**/#/pipelines?id=' + local.id)
  const remote = await api('pipelines/scheduled')
  assert.equal(remote.nodes[0].params.value, 10)
  await open('pipelines?id=scheduled')
  await text('远端版本')
  await click('添加常量')
  await api('pipelines/scheduled', 'PUT', { ...remote, name: '重载后' })
  await submit('保存草稿', 'PUT', 409)
  page.once('dialog', (dialog) => dialog.accept())
  await click('重载服务器版本')
  await text('重载后')
  assert.equal(await page.locator('.flow-node').count(), 2)
  assert.ok(await button('撤销').isDisabled())
  console.log('✓ 手动草稿与发布调度分离，撤销类型、暂停时保留本地稿，冲突后另存和重载')
}

async function brokenDraft({ page, open, click, text, api, label, submit }) {
  const f = node('calc', 'formula', { expression: 12 }, { a: link('number') }, 255)
  await api('pipelines/invalid', 'PUT', { id: 'invalid', name: '异常草稿', nodes: [constant, f] })
  // 重新读取列表，同时覆盖缩略图的参数解析。
  await open('pipelines')
  await click('刷新流程')
  await text('异常草稿')
  await open('pipelines?id=invalid')
  await page
    .getByRole('alert')
    .getByText(/表达式必须是文本/)
    .first()
    .waitFor()
  await click('定位异常节点')
  await click('修复字段 expression')
  assert.equal(await label('表达式').inputValue(), '12')
  await click('撤销')
  await click('修复字段 expression')
  await label('表达式').fill('a * 2')
  await click('校验')
  await text('2 个节点校验通过')
  const fixed = await submit('保存草稿', 'PUT')
  assert.equal(fixed.nodes[1].params.expression, 'a * 2')
  console.log('✓ 已保存的异常公式可定位、修复、撤销和重新校验')
}

async function competingEdits({ page, open, api, click, submit, label }) {
  const base = await api('tree')
  await open('instances?id=a')
  await click('编辑实例')
  await label('实例名称').fill('本地名称')
  let patch
  await page.route(
    '**/api/nodes/a',
    async (route) => {
      patch = route.request().postDataJSON()
      // 在编辑器预检 GET 之后、PATCH 进入服务之前，让另一客户端修改属性。
      await api('nodes/a', 'PATCH', { properties: { diameter: 111 } })
      await route.continue()
    },
    { times: 1 },
  )
  await submit('保存实例', 'PATCH', 409)
  assert.deepEqual(patch, {
    name: '本地名称',
    model_id: base.model_id,
    revision: base.structure_revision,
  })
  await page.getByRole('alert').filter({ hasText: '模型已变化' }).waitFor()
  assert.equal(await label('实例名称').inputValue(), '本地名称')
  await click('取消')
  await click('编辑实例')
  assert.equal(await label('直径').inputValue(), '111')
  await label('实例名称').fill('新名称')
  await submit('保存实例', 'PATCH')
  await page.getByRole('dialog').waitFor({ state: 'hidden' })
  const fresh = await api('tree')
  assert.equal(fresh.property_values.a.diameter, 111)
  await open('live?id=a')
  await click('显示设置')
  await label('显示方式').selectOption('fixed')
  await label('小数位数').fill('0')
  const display = page.waitForRequest((r) => r.method() === 'PATCH')
  await submit('保存显示设置', 'PATCH')
  assert.deepEqual((await display).postDataJSON(), {
    model_id: fresh.model_id,
    revision: fresh.structure_revision,
    display: { mode: 'fixed', digits: 0 },
  })
  console.log('✓ 实例和显示设置仅发脏字段及基准版本，竞争写入返回 409 并保留未提交内容')
}

async function competingDeletes({ page, open, api, click, submit, label, button }) {
  await open('instances?id=a')
  async function create(id) {
    await api('nodes', 'POST', {
      type_id: 'point',
      node_id: id,
      name: '临时测点',
      value_type: 'number',
    })
    await page.reload()
    await page.getByRole('heading', { name: '新名称', level: 1 }).waitFor()
    await open('instances?id=' + id)
    await page.getByRole('heading', { name: '临时测点', level: 1 }).waitFor()
    return api('nodes/' + id + '/delete-preview')
  }
  const base = await create('disposable')
  for (const patch of [
    { model_id: 'other' },
    { structure_revision: base.structure_revision + 1 },
  ]) {
    await page.route(
      '**/api/nodes/disposable/delete-preview',
      (route) => route.fulfill({ json: { ...base, ...patch } }),
      { times: 1 },
    )
    await click('删除')
    await page.getByRole('alert').filter({ hasText: '模型或版本不一致' }).waitFor()
    assert.ok(await button('确认删除').isDisabled())
    await click('取消')
  }
  await click('编辑实例')
  await label('实例名称').fill('本地未保存的名称')
  await label('直径').fill('19')
  const query = new URLSearchParams({ model_id: base.model_id, revision: base.structure_revision })
  await api('nodes/disposable?' + query, 'DELETE')
  await page.getByRole('alert').filter({ hasText: '实例已被删除' }).waitFor()
  await page.locator('h1').filter({ hasText: '正在编辑的实例已被删除' }).waitFor()
  assert.ok(await button('保存实例').isDisabled())
  assert.equal(await label('实例名称').inputValue(), '本地未保存的名称')
  assert.equal(await label('直径').inputValue(), '19')
  assert.ok(page.url().endsWith('instances?id=disposable'))
  await click('取消')
  await page.waitForURL('**/#/instances?id=a')
  await click('编辑实例')
  assert.equal(await label('实例名称').inputValue(), '新名称')
  assert.equal(await label('直径').inputValue(), '111')
  await click('取消')

  const fresh = await create('approved')
  await click('删除')
  const sent = page.waitForRequest((r) => r.method() === 'DELETE')
  assert.deepEqual(await submit('确认删除', 'DELETE'), ['approved'])
  const actual = new URL((await sent).url()).searchParams
  assert.equal(actual.get('model_id'), fresh.model_id)
  assert.equal(actual.get('revision'), String(fresh.structure_revision))
  await page.getByRole('dialog').waitFor({ state: 'hidden' })
  console.log('✓ 跨模型或版本的预览不可删除，远端删除保留编辑稿，确认删除携带预览条件')
}

async function datasets({ page, open, api, click, button, follow, label, publish, submit, text }) {
  const target = node('truth', 'signal', { ...signal.params, role: 'label' }, {}, 10, 155)
  const sink = node(
    'export',
    'dataset',
    { name: '跨页检索' },
    { x: link('sensor'), y: link('truth') },
    250,
  )
  await publish('training', [signal, target, sink])
  await open('pipelines?id=training')
  await click('校验')
  await text('3 个节点校验通过')
  await page.getByText(/同时用于特征和标签/).waitFor()
  await page.locator('.node-heading[title="sensor · sensor"]').click()
  assert.ok(await label('要求同批采集').isChecked())
  assert.ok(await label('历史分桶聚合').isDisabled())
  await label('独立采样').check()
  assert.equal(await page.getByLabel('要求同批采集').count(), 0)
  await click('撤销')
  assert.ok(await label('要求同批采集').isChecked())

  async function exportRows() {
    return api('pipelines/training/runs', 'POST', { mode: 'history', session_id: 'session' })
  }
  // 历史队列串行执行。在临时库真实生成超过默认列表上限的文件，每批等待末项完成。
  const oldest = await waitRun(api, await exportRows())
  for (let i = 0; i < 5; i++) {
    let last
    for (let j = 0; j < 20; j++) last = await exportRows()
    await waitRun(api, last)
  }
  await api('pipelines/training?version=1', 'DELETE')
  await open('datasets')
  await text('1–50 / 101')
  await click('下一页')
  await text('51–100 / 101')
  await click('下一页')
  await text('101–101 / 101')
  assert.ok(await button('下一页').isDisabled())
  await label('搜索数据集').fill(oldest.dataset_id)
  await text('1–1 / 1')
  await page.getByRole('alert').filter({ hasText: '同时用于特征和标签' }).waitFor()
  const href = await page.getByRole('link', { name: '下载 CSV' }).getAttribute('href')
  assert.ok(href.includes('/' + oldest.dataset_id + '/download'))
  const download = page.waitForEvent('download')
  await follow('下载 CSV')
  const file = await download
  assert.match(await readFile(await file.path(), 'utf8'), /timestamp,x,y/)
  await file.delete()
  await follow('来源流程 v1')
  const readonly = async () => {
    await text('已归档 · 只读')
    assert.equal(await page.locator('.flow-node').count(), 3)
    for (const name of ['编辑最新版', '保存草稿', '发布', '运行', '试运行', '启用调度'])
      assert.equal(await button(name).count(), 0)
  }
  await readonly()
  await open('runs?id=' + oldest.id)
  await follow('查看流程版本')
  await readonly()
  await api('algorithms', 'POST', {
    id: 'test',
    version: 'v1',
    name: '派生测试',
    endpoint: 'http://127.0.0.1:19023/predict',
    inputs: { x: { dtype: 'float64' } },
    outputs: { forecast: { dtype: 'float64' } },
  })
  await open('datasets?id=' + oldest.dataset_id)
  await click('复用特征接入算法')
  await page.getByText(/训练图含同批采集条件/).waitFor()
  await label('算法版本').selectOption('test/v1')
  const derived = await submit('生成并打开草稿', 'POST')
  const source = derived.pipeline.nodes.find((n) => n.op === 'signal')
  assert.equal(source.params.same_capture, true)
  assert.equal(source.params.capture_kind, 'fast')
  assert.ok(!derived.pipeline.nodes.some((n) => n.params.role === 'label'))
  await page.locator('.node-heading[title="sensor · sensor"]').click()
  assert.ok(await label('要求同批采集').isChecked())
  console.log('✓ 特征泄漏提醒，跨页下载第 101 条，归档版本追溯与派生草稿保留同批条件')
}

async function workload({ page, click, button }) {
  const requests = []
  page.on('request', (request) => {
    if (request.url().endsWith('/api/status/workload')) requests.push(request)
  })
  await click('平台运行状态')
  const panel = page.getByRole('dialog', { name: '平台运行状态' })
  await panel.getByText('存储空间').waitFor()
  assert.equal(requests.length, 0)
  await click('查看队列与文件用量')
  await panel.getByText(/训练包与 CSV/).waitFor()
  const report = await panel.innerText()
  assert.match(report, /实时预留 8 个/)
  assert.match(report, /训练包与 CSV [1-9]/)
  assert.doesNotMatch(report, /Invalid Date|NaN/)
  await click('刷新队列与文件用量')
  await panel.getByRole('button', { name: '刷新队列与文件用量' }).waitFor()
  assert.equal(requests.length, 2)
  await click('关闭平台状态')
  const original = await button('平台运行状态').elementHandle()
  await page.route('**/api/tree', async (route) => {
    const tree = await (await route.fetch()).json()
    await route.fulfill({ json: { ...tree, model_id: 'different' } })
  }, { times: 1 })
  await click('刷新模型')
  await page.waitForFunction((el) => !el.isConnected, original)
  await click('平台运行状态')
  await button('查看队列与文件用量').waitFor()
  assert.equal(requests.length, 2)
  await click('关闭平台状态')
  console.log('✓ 平台状态按需统计队列与文件用量，切换模型后清空旧库结果')
}

await withDemo(
  async (host, browser) => {
    const page = await browser.newPage({ viewport: { width: 1340, height: 850 }, locale: 'zh-CN' })
    page.setDefaultTimeout(7000)
    const problems = []
    page.on('pageerror', (error) => problems.push(error.message))
    page.on('request', (request) => {
      if (request.url().includes('/optical-demo/')) problems.push(request.url())
    })
    page.on('response', (r) => {
      if (r.status() >= 400 && r.status() !== 409) problems.push([r.status(), r.url()])
    })
    const env = fixture(page, host)
    try {
      await initialize(env)
      await simulation(env)
      await runHistory(env)
      const clockPage = await browser.newPage({ locale: 'zh-CN' })
      clockPage.setDefaultTimeout(7000)
      clockPage.on('pageerror', (error) => problems.push(error.message))
      await actionDeadline(fixture(clockPage, host))
      await clockPage.close()
      await scheduling(env)
      await brokenDraft(env)
      await competingEdits(env)
      await competingDeletes(env)
      await datasets(env)
      await workload(env)
      assert.deepEqual(problems, [])
    } catch (e) {
      console.error(page.url(), (await page.locator('body').innerText()).slice(-1200), problems)
      throw e
    }
  },
  { generic: true },
)
