import test from 'node:test'
import assert from 'node:assert/strict'
import { value, local } from '../../src/shared/format.ts'
import { stats, atTime, readViews } from '../../src/modules/monitor/monitor.ts'
const rows = [
  { value: 0, quality: 'good', collected_at: 1 },
  { value: 2, quality: 'good', late: true, collected_at: 1 },
  { value: 90, quality: 'bad', collected_at: 4 },
]
test('时间对照不提前使用未来样本，同刻按写入顺序取最后一条', () => {
  assert.equal(atTime(rows, 0), undefined)
  assert.equal(atTime(rows, 3), rows[1])
  assert.equal(atTime(rows, 4), rows[2])
  assert.equal(value(rows[0]), '0')
  assert.equal(value({ value: false }), '假')
  assert.equal(Date.parse(local(1700000000)), 1700000000000)
})
test('统计只使用有效数值，并保留已落盘迟到值', () => {
  assert.deepEqual(stats(rows), { min: 0, max: 2, count: 2 })
  assert.equal(stats([{ value: true, quality: 'good' }]), null)
})
test('异常视图配置不会阻止监控加载', () => {
  assert.deepEqual(readViews('{'), [])
  assert.deepEqual(readViews('[null,{"name":"选择","ids":["id"]}]'), [{ name: '选择', ids: ['id'] }])
})
