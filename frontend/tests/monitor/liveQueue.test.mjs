import assert from 'node:assert/strict'
import test from 'node:test'
import { LiveQueue } from '../../src/shared/stores/liveQueue.ts'

const frame = (revision, type = 'samples_updated') => ({
  kind: 'update',
  revision,
  events: [{ type }],
})

test('只回放快照尚未包含的连续增量，告警、重复帧或迟到快照不能倒退序号', () => {
  const queue = new LiveQueue()
  assert.deepEqual(queue.resume(10), [])
  const alarm = frame(12, 'alarm_raised')
  queue.push(frame(11), 100, true)
  queue.push(alarm, 100, true)
  queue.push(frame(11), 100, true)
  queue.push(frame(13), 100, true)
  assert.equal(queue.resume(9), undefined)
  assert.deepEqual(queue.resume(11), [alarm, frame(13)])
  assert.equal(queue.push(alarm, 100, false), undefined)
  assert.equal(queue.push(frame(14), 100, false), 'apply')
  assert.equal(queue.resume(13), undefined)
  assert.deepEqual(queue.resume(20), [])
  assert.equal(queue.push(frame(21), 100, false), 'apply')
})

test('排队最多 32 帧，超限后快照必须覆盖丢弃范围', () => {
  const queue = new LiveQueue()
  queue.resume(0)
  for (let i = 1; i <= 32; i++) assert.equal(queue.push(frame(i), 32, true), undefined)
  assert.equal(queue.push(frame(33), 32, true), 'overflow')
  queue.push(frame(34), 32, true)
  assert.equal(queue.resume(32), undefined)
  assert.deepEqual(queue.resume(33), [frame(34)])
})

test('读取失败后释放缓存，缺失或过期的序号不能恢复同步', () => {
  const queue = new LiveQueue()
  queue.resume(1)
  queue.push(frame(2), 500, true)
  queue.push(frame(3, 'alarm_raised'), 500, true)
  queue.discard()
  for (const revision of [undefined, null, NaN, 2, 2.5])
    assert.equal(queue.resume(revision), undefined)
  assert.deepEqual(queue.resume(3), [])
})

test('字符上限按多帧累计，清空后恢复额度，超大单帧不入队', () => {
  const queue = new LiveQueue()
  queue.resume(0)
  assert.equal(queue.push(frame(1), 524288, true), undefined)
  assert.equal(queue.push(frame(2), 524288, true), undefined)
  assert.equal(queue.push(frame(3), 1, true), 'overflow')
  assert.equal(queue.push(frame(4), 1048576, true), undefined)
  assert.deepEqual(queue.resume(3), [frame(4)])
  assert.equal(queue.push(frame(5), 1048577, true), 'overflow')
  assert.equal(queue.resume(4), undefined)
  assert.deepEqual(queue.resume(5), [])
})

test('缺帧、结构变化及重同步合并为快照最低序号，重启后新连接独立计数', () => {
  const queue = new LiveQueue()
  queue.resume(5)
  assert.equal(queue.push(frame(7), 10, false), 'gap')
  assert.equal(queue.resume(6), undefined)
  queue.push(frame(8), 20, true)
  for (let i = 9; i <= 300; i++)
    assert.equal(queue.push(frame(i, 'nodes_changed'), 20, true), 'structure')
  queue.push(frame(301), 20, true)
  assert.equal(queue.push({ kind: 'resync', revision: 305 }, 20, true), 'resync')
  assert.equal(queue.push({ kind: 'resync', revision: 300 }, 20, true), 'resync')
  queue.push(frame(306), 20, true)
  assert.equal(queue.resume(304), undefined)
  assert.deepEqual(queue.resume(305), [frame(306)])
  assert.equal(queue.resume(0), undefined)
  assert.deepEqual(new LiveQueue().resume(0), [])
})
