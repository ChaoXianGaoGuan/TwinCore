import test from 'node:test'
import assert from 'node:assert/strict'
import { condition } from '../../src/shared/alarms.ts'
import { trial, status } from '../../src/modules/alarms/alerts.ts'
test('数值边界、零、布尔和文本均按类型试算', () => {
  const testValue = (operator, threshold, value) =>
    trial({ enabled: true, operator, threshold }, { value, quality: 'good' })
  for (const op of ['gte', 'lte', 'eq']) assert.equal(testValue(op, 0, 0), '试算命中')
  for (const op of ['gt', 'lt', 'ne']) assert.equal(testValue(op, 0, 0), '未命中')
  assert.equal(testValue('eq', false, false), '试算命中')
  assert.equal(testValue('ne', 'off', 'on'), '试算命中')
  assert.equal(condition({ operator: 'eq', threshold: false }), '等于 假')
})
test('停用和异常质量不产生试算命中，配置关闭与恢复分开', () => {
  assert.equal(trial({ enabled: false }), '已停用')
  assert.equal(trial({ enabled: true }, { value: 0, quality: 'bad' }), '不可试算')
  assert.equal(status({ active: false, close_reason: 'rule_disabled' }), '已关闭')
  assert.equal(status({ active: true, acknowledged: true }), '活动')
})
