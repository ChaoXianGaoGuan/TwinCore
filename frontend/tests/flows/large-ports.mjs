// 同一工作台按 64、128、255 列分别测量打开面板、展开选项和更换连接的成本。
import assert from 'node:assert/strict'
import { withDemo } from './demo-host.mjs'

function wideDataset(count) {
  const nodes = Array.from({ length: count }, (_, i) => ({
    op: 'constant',
    id: 'value_' + i,
    name: '常量 ' + i,
    inputs: {},
    params: { value: i },
    x: 10,
    y: 100 * i,
  }))
  const columns = nodes.map((n) => n.id)
  nodes.push({
    op: 'dataset',
    id: 'data',
    name: '宽表',
    x: 280,
    y: 0,
    inputs: Object.fromEntries(columns.map((node) => [node, { node, port: 'value' }])),
    params: { name: '宽表', columns },
  })
  return { id: 'wide_' + count, name: '面板测试', trigger: { kind: 'manual' }, nodes }
}

await withDemo(
  async (host, browser) => {
    const page = await browser.newPage({ viewport: { width: 1340, height: 850 } })
    for (const size of [64, 128, 255]) {
      const pipe = wideDataset(size)
      const saved = await page.request.put(host + 'api/pipelines/' + pipe.id, { data: pipe })
      assert.ok(saved.ok(), await saved.text())
      await page.goto(host + '?size=' + size + '#/pipelines?id=' + pipe.id)
      const metrics = await page
        .locator('.node-heading[title="宽表 · data"]')
        .evaluate(async (node) => {
          const paint = () =>
            new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
          await paint()
          const t = performance.now()
          node.click()
          await paint()
          const opened = performance.now()
          const count = document.querySelectorAll('.bindings option').length
          const select = document.querySelector('[aria-label="连接 value_0"]')
          select.focus()
          await paint()
          const focused = performance.now()
          select.value = 'value_1.value'
          select.dispatchEvent(new Event('change', { bubbles: true }))
          await paint()
          return {
            open_ms: Math.round(opened - t),
            focus_ms: Math.round(focused - opened),
            change_ms: Math.round(performance.now() - focused),
            options: count,
            selected: select.value,
          }
        })
      assert.equal(metrics.selected, 'value_1.value')
      assert.ok(metrics.options <= 2 * size + 1)
      const first = page.getByLabel('连接 value_0', { exact: true })
      await first.press('ArrowDown')
      await first.press('Tab')
      assert.equal(await first.inputValue(), 'value_2.value')
      assert.ok((await first.locator('option').count()) <= 2)
      console.log(size + ' 列', metrics)
    }
  },
  { generic: true },
)
