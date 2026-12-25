/**
 * 可选集成验收。不修改项目依赖，使用本机已有的 Playwright 和浏览器。
 * 运行前先构建工作台，详见 frontend/README.md。
 */
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { withDemo } from './demo-host.mjs'

const { chromium } = createRequire(import.meta.url)('playwright')

await withDemo(async (host) => {
  const channel = process.env.TWIN_TEST_BROWSER || 'chrome'
  const browser = await chromium.launch({
    headless: true,
    ...(channel === 'chromium' ? {} : { channel }),
  })
  const page = await browser.newPage({
    viewport: { width: 1340, height: 850 },
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    acceptDownloads: true,
  })
  page.setDefaultTimeout(10000)
  const problems = []
  page.on('pageerror', (e) => problems.push(e.message))
  page.on('response', (r) => {
    if (r.status() >= 400) problems.push([r.status(), r.url()])
  })
  page.on('dialog', (d) => d.accept())
  const open = async (path) => {
    await page.goto(host + '#/' + path)
    await page.locator('.flow-workspace').waitFor()
  }
  const btn = (name) => page.getByRole('button', { name, exact: true }).first()
  const click = (name) => btn(name).click()
  const link = (name) => page.getByRole('link', { name, exact: true }).first().click()
  const fill = (label, value) => page.getByLabel(label).first().fill(value)
  const text = (value) => page.getByText(value, { exact: true }).first().waitFor()
  const get = async (path) => (await page.request.get(host + 'api/' + path)).json()
  const action = async (path, callback) => {
    const response = page.waitForResponse(
      (r) => r.url().includes('/api/') && r.url().includes(path) && r.request().method() !== 'GET',
    )
    await callback()
    const reply = await response
    assert.ok(reply.ok(), await reply.text())
    return reply.json()
  }
  const ready = () => page.locator('.surface .flow-node').first().waitFor()
  const run = async () => {
    await click('运行')
    const reply = await action('/runs', () => click('确认运行'))
    await page.locator('.flow-split .pad h1 .tag[data-tone="succeeded"]').waitFor()
    return get('runs/' + reply.id)
  }
  const save = async () => {
    const saved = await action('pipelines/', () => click('保存草稿'))
    await page.waitForURL('**/#/pipelines?id=' + saved.id + '*')
    await ready()
    return saved
  }
  const publish = async () => {
    await click('发布')
    await action('/publish', () => click('确认发布'))
  }
  try {
    const demo = await get('optical-demo/status')
    assert.equal(demo.enabled, true)
    assert.equal(demo.action_count, 0)
    await open('pipelines')
    const example = demo.training_example
    await text('留出帧推理一致')
    await page.waitForFunction(() => document.querySelector('.exchange canvas')?.width === 512)
    assert.equal(example.train_rows, 4)
    assert.equal(example.estimated, example.online_estimate)
    await link('核对运行记录')
    await page.locator('.flow-split .pad h1 .tag[data-tone="succeeded"]').waitFor()
    const exampleRun = await get('runs/' + example.run_id)
    assert.equal(exampleRun.rows[0][1], example.online_estimate)
    assert.deepEqual(exampleRun.actions, [])
    await open('pipelines')
    await link('推理画布')
    await ready()
    await click('试运行')
    const estimate = await action('pipelines/preview', () => click('开始试运行'))
    assert.equal(estimate.rows[0][1], example.estimated)
    await click('返回画布')
    console.log('✓ 外部进程训练、留出帧热力图、核对运行记录、复用特征验证推理')
    await open('pipelines?id=optical_control')
    await ready()
    await text('平台正常')
    await page.reload()
    await ready()
    await click('缩小')
    assert.equal(await page.locator('.wires path').count(), 6)
    assert.ok((await page.locator('.wires').boundingBox()).width > 100)
    await click('适应画布')
    await click('校验')
    await text('7 个节点校验通过')
    const count = (await get('runs')).items.length
    await click('试运行')
    const selectedBatch = page.getByLabel('输入批次')
    await selectedBatch.locator('option:checked', { hasText: demo.latest_fast_id }).waitFor({ state: 'attached' })
    assert.equal(await selectedBatch.inputValue(), demo.latest_fast_id)
    const sample = await action('pipelines/preview', () => click('开始试运行'))
    assert.equal(sample.row_count, 1)
    assert.equal((await get('runs')).items.length, count)
    assert.equal((await get('optical-demo/status')).action_count, 0)
    await click('返回画布')
    const control = await run()
    assert.equal(control.actions[0].status, 'pending')
    await click('核对仿真参数')
    await action('actions/', () => click('确认执行仿真'))
    await text('复测有效')
    assert.equal((await get('optical-demo/status')).action_count, 1)
    assert.ok(await page.getByText('回读一致').isVisible())
    await link('查看复测批次')
    await page.locator('.reading canvas').waitFor()
    assert.equal(await page.locator('.reading canvas').evaluate((c) => c.width), 512)
    await click('查看数值表')
    assert.equal(await page.locator('.reading .numbers td').count(), 64)
    await click('查看热力图')
    console.log('✓ 刷新和缩放、连线、校验、无写入试运行、实时仿真确认与 CCD 复测')

    await open('pipelines?id=optical_dataset')
    await ready()
    await click('试运行')
    await page.getByLabel('时间对齐').selectOption('anchor')
    await page.getByLabel('对齐基准').selectOption('power_pd')
    const preview = await action('pipelines/preview', () => click('开始试运行'))
    assert.equal(preview.status, 'succeeded')
    assert.equal(preview.row_count, 5)
    await click('返回画布')
    const history = await run()
    assert.equal(history.options.anchor, 'power_pd')
    assert.equal(history.row_count, 5)
    await link('查看并下载')
    for (const [name, extension] of [
      ['下载 CSV', 'csv'],
      ['完整数据包', 'zip'],
    ]) {
      const download = page.waitForEvent('download')
      await link(name)
      const file = await download
      const contents = await readFile(await file.path())
      assert.ok(file.suggestedFilename().endsWith('.' + extension))
      if (extension === 'csv') {
        assert.match(
          contents.toString('utf8'),
          /timestamp,power_pd,temperature_K,power_scale,ccd,mean_depth_label/,
        )
      } else assert.equal(contents.subarray(0, 2).toString(), 'PK')
      await file.delete()
    }
    console.log('✓ 历史训练、按测点对齐、下载 CSV 和 ZIP')

    const nFlows = (await get('pipelines')).items.length
    await click('复用特征接入算法')
    await page.getByLabel('算法版本').selectOption('optical_power/1.0')
    assert.equal(await page.getByLabel('power_pd 输入来源').inputValue(), 'power_pd')
    assert.equal(await page.getByLabel('power_scale 输入来源').inputValue(), 'power_scale')
    assert.ok(
      !(await page.getByLabel('power_pd 输入来源').innerText()).includes('mean_depth_label'),
    )
    await fill('target_pd 常量值', '1')
    const derived = await action('/derive', () => click('生成并打开草稿'))
    await ready()
    assert.ok(
      derived.pipeline.nodes.every((node) => !['dataset', 'write', 'action'].includes(node.op)),
    )
    assert.equal(derived.pipeline.nodes.length, 4)
    await click('校验')
    await text('4 个节点校验通过')
    assert.equal((await get('pipelines')).items.length, nFlows)
    console.log('✓ 从训练集复用特征、同名映射、常量输入、生成可校验的草稿')

    await open('experiments')
    await link('构建数据集')
    await text('选择训练数据列')
    const label = page.getByRole('checkbox', { name: /选择 平均相对阱深/ })
    assert.equal(await label.isChecked(), false)
    await label.check()
    assert.equal(await page.getByLabel(/平均相对阱深.*训练用途/).inputValue(), 'label')
    await fill('随帧 PD 读数 列名', 'power_pd')
    await click('进入画布')
    await ready()
    await click('校验')
    await text('6 个节点校验通过')
    await click('试运行')
    const assembled = await action('pipelines/preview', () => click('开始试运行'))
    assert.ok(assembled.columns.includes('power_pd'))
    assert.ok(assembled.columns.includes('ot_mean_depth'))
    await click('返回画布')
    console.log('✓ 从实验批次手选特征与真值标签、重命名、历史试算')

    await open('algorithms?id=optical_power&version=1.0')
    await click('测试算法')
    await fill('power_pd', '0.96')
    await fill('target_pd', '1')
    await fill('power_scale', '1')
    const test = await action('algorithms/', () => click('调用算法'))
    assert.ok(test.outputs.suggested_power > 1)
    await click('取消')
    await click('注册新版本')
    const registered = (await get('algorithms')).items.find((a) => a.id === 'optical_power')
    await page.getByLabel('算法注册文件').setInputFiles({
      name: 'registration.json',
      mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify({ ...registered, version: 'ui_2' })),
    })
    await page.getByText(/已读取 registration.json/).waitFor()
    assert.equal(await page.getByLabel('版本号').inputValue(), 'ui_2')
    const version = await action('algorithms', () => click('注册版本'))
    assert.equal(version.version, 'ui_2')
    await link('用于新流程')
    await ready()
    assert.equal(await page.locator('.flow-node .inlet').count(), 3)
    console.log('✓ 测试本机算法、导入 registration.json、创建新版本、模型端口')

    await open('pipelines?new=blank')
    await btn('添加常量').dragTo(page.locator('.surface'), { targetPosition: { x: 188, y: 285 } })
    await fill('常量值', '42')
    await click('添加结果预览')
    await btn('常量 的输出 value').dragTo(btn('结果预览 的输入 x'))
    await page.locator('.wires path').first().waitFor({ state: 'attached' })
    await click('撤销')
    assert.equal(await page.locator('.wires path').count(), 0)
    await click('重做')
    assert.equal(await page.locator('.wires path').count(), 1)
    await click('自动布局')
    await click('流程设置')
    const unsafe = '<probe>仅作为文本</probe>'
    await fill('流程名称', unsafe)
    await click('应用设置')
    await click('校验')
    await text('2 个节点校验通过')
    const saved = await save()
    assert.equal(saved.name, unsafe)
    assert.equal(await page.locator('probe').count(), 0)
    await publish()
    const result = await run()
    assert.equal(result.rows[0][1], 42)
    await link('查看流程版本')
    await text('版本快照')
    await click('编辑最新版')
    await click('归档流程')
    await action('pipelines/', () => click('确认归档'))
    await page.locator('.library-grid').waitFor()
    assert.ok(!(await get('pipelines')).items.some((f) => f.id === saved.id))
    console.log('✓ 从空白拖拽、连线、撤销、文本安全、保存、发布、执行、版本快照与归档')

    await open('pipelines?new=blank')
    await click('添加常量')
    await fill('常量值', '10')
    await click('添加写入计算测点')
    await page.getByLabel('连接 x').selectOption('constant.value')
    await click('新建并绑定计算测点')
    await fill('实例名称', '演示计算测点')
    const point = await action('/nodes', () => click('创建实例'))
    await page.getByRole('dialog').waitFor({ state: 'hidden' })
    assert.equal(await page.getByLabel('写入目标').inputValue(), point.node_id)
    await save()
    await publish()
    const write = await run()
    assert.equal(write.trace.published[point.node_id].value, 10)
    await link('实时监控')
    await page.getByRole('heading', { name: '演示计算测点' }).first().waitFor()
    console.log('✓ 新建并绑定计算测点、数字回写与实时监控跳转')

    await open('experiments')
    await click('新建会话')
    await fill('会话名称', '人工归档演示')
    await fill('采集来源 ID', 'ui_demo')
    const session = await action('sessions', () => click('创建会话'))
    await click('结束会话')
    await action('/close', () =>
      page.getByRole('dialog').getByRole('button', { name: '结束会话' }).click(),
    )
    assert.equal((await get('sessions/' + session.session_id)).status, 'completed')
    console.log('✓ 新建和结束实验会话')

    await open('experiments')
    const recorded = await action('optical-demo/capture', () => click('仿真采集'))
    assert.equal(recorded.kind, 'fast_loop')
    await page.locator('.reading canvas').waitFor()
    await open('runs?pipeline=optical_control')
    await click('拒绝')
    await action('actions/', () => click('确认拒绝'))
    await text('已拒绝')
    await open('experiments')
    await click('切换场景')
    await page.getByLabel('仿真预设').selectOption('ideal_clean')
    const initial = await action('optical-demo/session', () => click('新建仿真会话'))
    assert.notEqual(initial.session_id, demo.session_id)
    await page.locator('.reading canvas').waitFor()
    console.log('✓ 采集触发、拒绝仿真建议、切换场景')

    await page.setViewportSize({ width: 390, height: 844 })
    for (const path of [
      'pipelines',
      'pipelines?id=optical_analysis',
      'experiments',
      'algorithms',
      'datasets',
      'runs',
    ]) {
      await open(path)
      await page.locator('.flow-workspace .card,.flow-node').first().waitFor()
      const overflow = await page
        .locator('.flow-workspace')
        .evaluate((el) => el.scrollWidth - el.clientWidth)
      assert.ok(overflow <= 2, path + ' 视图过宽 ' + overflow)
    }
    assert.deepEqual(problems, [])
    console.log('✓ 390px 窄屏五个分区，未出现 HTTP 错误或浏览器异常')
  } finally {
    await page.close()
    await browser.close()
  }
}, { training: true })
