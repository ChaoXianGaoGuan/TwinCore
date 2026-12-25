import { test } from 'node:test'
import assert from 'node:assert/strict'
import { activeRules, pointDisplay } from '../../src/modules/monitor/pointDisplay.ts'

const quality = { id: 1, rule_id: null, message: '数据异常 · stale' }
const one = { id: 2, rule_id: 'r1', created: 1, acknowledged: true }
const two = { id: 3, rule_id: 'r2', created: 2 }
const rules = { r1: { name: '偏低' }, r2: { name: '功率过低' } }

test('质量告警只显示一个标签，有效值隐藏标签', () => {
  const alerts = activeRules([quality], rules)
  assert.deepEqual(pointDisplay('stale', false, alerts), {
    badge: '过期',
    tone: 'degraded',
    summary: '',
  })
  assert.deepEqual(pointDisplay('good', false, []), { badge: '', tone: 'normal', summary: '' })
  assert.equal(pointDisplay('bad', false, []).tone, 'degraded')
  assert.equal(pointDisplay('unavailable', false, []).tone, 'muted')
  assert.equal(pointDisplay(undefined, false, []).badge, '')
  assert.equal(pointDisplay(undefined, true, []).badge, '波形目录')
})

test('活动规则包括已确认记录，最近触发在前，异常质量决定数值颜色', () => {
  const alerts = activeRules([one, quality, two], rules)
  assert.deepEqual(
    alerts.map((r) => r.name),
    ['功率过低', '偏低'],
  )
  assert.deepEqual(pointDisplay('good', false, alerts), {
    badge: '',
    tone: 'alarm',
    summary: '功率过低 · 另有 1 条',
  })
  assert.deepEqual(pointDisplay('stale', false, alerts), {
    badge: '过期',
    tone: 'degraded',
    summary: '功率过低 · 另有 1 条 · 待有效数据复核',
  })
  assert.equal(pointDisplay('unavailable', false, alerts).tone, 'muted')
  assert.equal(pointDisplay('good', false, activeRules([one], rules)).summary, '偏低')
})
