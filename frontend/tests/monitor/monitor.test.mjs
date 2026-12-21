import test from 'node:test'
import assert from 'node:assert/strict'
import { value, local } from '../../src/shared/format.ts'
import { stats, readingAt, atTime, readViews } from '../../src/modules/monitor/monitor.ts'
test('缺口内及恢复后首条样本前不沿用旧读数，疑似缺口保留两端', () => {
  const items = [{ collected_at: 1 }, { collected_at: 6 }]
  const series = { items, gaps: [{ start: 2, end: 4, kind: 'source' }] }
  assert.equal(readingAt(series, 1), items[0])
  for (const t of [2, 3, 4, 5]) assert.equal(readingAt(series, t), undefined)
  assert.equal(readingAt(series, 6), items[1])
  series.gaps = [{ start: 1, end: 6, kind: 'suspected' }]
  assert.equal(readingAt(series, 1), items[0])
  assert.equal(readingAt(series, 3), undefined)
  assert.equal(readingAt(series, 6), items[1])
})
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
  assert.deepEqual(readViews('[null,{"name":"选择","ids":["id"]}]'), [
    { name: '选择', ids: ['id'] },
  ])
})
