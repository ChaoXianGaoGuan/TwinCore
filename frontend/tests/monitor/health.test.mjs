import { test } from 'node:test'
import assert from 'node:assert/strict'
import { alarmUnknown, warnings } from '../../src/shared/health.ts'

test('告警判定失败时不能以无活动记录推断正常', () => {
  const failed = { healthy: false, failed_samples: 1 }
  assert.ok(alarmUnknown(failed, 's1'))
  assert.ok(alarmUnknown({ healthy: null }, 's1'))
  const recovered = { healthy: true, pending: ['s1'] }
  assert.ok(alarmUnknown(recovered, 's1'))
  assert.equal(alarmUnknown(recovered, 's2'), false)
})

test('存储和告警故障相互独立，恢复后仍可提示有待判定测点', () => {
  const h = {
    storage: { level: 'warning' },
    sources: { lab: { source_id: 'lab', timed_out: true, error: '超时' } },
    subscribers: { history: { healthy: false }, alerts: { healthy: true, pending: ['s1'] } },
  }
  assert.deepEqual(warnings(h), [
    '历史存储异常，部分观测可能未保存', '1 个测点待重新判定', 'lab 采集超时，数据过期', '磁盘空间不足',
  ])
  h.sources.lab.error = null
  h.storage.level = 'normal'
  h.subscribers.history.healthy = true
  h.subscribers.alerts.pending = []
  assert.deepEqual(warnings(h), [])
})
