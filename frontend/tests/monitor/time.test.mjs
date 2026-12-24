import test from 'node:test'
import assert from 'node:assert/strict'
import { observedAt, timelineAt, replayAt } from '../../src/shared/time.ts'
import { readingAt } from '../../src/modules/monitor/monitor.ts'

test('测量时间优先，缺失回退，保留 Unix 零点', () => {
  const row = { source_at: 0, collected_at: 12, quality: 'good' }
  assert.equal(observedAt(row), 0)
  assert.equal(timelineAt(row), 0)
  assert.equal(timelineAt({ ...row, source_at: null }), 12)
  assert.equal(replayAt({ created: 20, sample: row }), 0)
  assert.equal(replayAt({ created: 20, sample: null }), 20)
})

test('过期缓存显示旧测量时间，断点及质量告警按发现时间定位', () => {
  const good = { source_at: 1, collected_at: 3, quality: 'good' }
  const stale = { ...good, quality: 'stale', collected_at: 6 }
  const recovery = { ...good, source_at: 8, collected_at: 11 }
  const series = { items: [good, stale, recovery], gaps: [] }
  assert.equal(observedAt(stale), 1)
  assert.equal(timelineAt(stale), 6)
  assert.equal(replayAt({ created: 7, sample: stale }), 6)
  assert.equal(readingAt(series, 2), good)
  assert.equal(readingAt(series, 7), stale)
  assert.equal(readingAt(series, 8), recovery)
})
