import assert from 'node:assert/strict'
import test from 'node:test'
import { deletionPath, nodePatch, nodePath, versionedPath } from '../../src/shared/api/nodes.ts'

test('新建、关系和规则提交绑定数据库与结构版本，实时序号不参与写入', () => {
  for (const path of ['nodes', 'relations/r', 'rules/alarm']) {
    const url = versionedPath(path, { model_id: 'A+B', revision: 17, structure_revision: 2 ** 48 })
    assert.equal(url, path + '?model_id=A%2BB&revision=281474976710656')
  }
})

test('普通标识保持原路径，旧标识通过查询参数原样传递，不覆盖同名的多项测点参数', () => {
  assert.equal(
    nodePath('设备 A', 'property'),
    'nodes/' + encodeURIComponent('设备 A') + '/property',
  )
  assert.equal(
    nodePath('a', 'history', new URLSearchParams({ limit: '20' })),
    'signals/a/history?limit=20',
  )
  for (const id of ['.', '..', 'a/b', 'a\\b', 'a\nb', 'a/b?c&d=1', 'a/b+%2F']) {
    const query = new URLSearchParams('points=first&points=last&revision=1')
    for (const action of [
      '',
      'relations',
      'delete-preview',
      'property',
      'history',
      'history/range',
    ]) {
      const url = new URL(nodePath(id, action, query), 'http://localhost/api/')
      const root = action.startsWith('history') ? 'signals' : 'nodes'
      assert.equal(url.pathname, '/api/' + root + (action && '/' + action))
      assert.equal(url.searchParams.get('key'), id)
      assert.equal(url.searchParams.get('revision'), '1')
      assert.deepEqual(url.searchParams.getAll('points'), ['first', 'last'])
      assert.equal(query.has('key'), false)
    }
  }
})

const node = { node_id: 'm1', name: '反射镜 M1', group_id: 'g' }
const base = {
  model_id: 'lab',
  revision: 315,
  structure_revision: 12,
  signals: { m1: { history: { mode: 'all', interval_seconds: null }, display: null } },
  property_values: { m1: { diameter: 25.4, enabled: false } },
  connections: { m1: {} },
}
const unchanged = {
  name: node.name,
  group_id: node.group_id,
  properties: { enabled: false, diameter: 25.4 },
  display: { mode: 'auto' },
  history: { mode: 'all' },
  connection: true,
}
const version = { model_id: 'lab', revision: 12 }
test('删除预览必须属于编辑基准，提交绑定预览版本与全部勾选项', () => {
  const points = new URLSearchParams('points=first&points=last')
  const path = (preview) => deletionPath(base, preview, 'demo/device', points)
  for (const preview of [{ ...base, model_id: 'other' }, { ...base, structure_revision: 13 }, {}])
    assert.throws(() => path(preview), /模型或版本不一致/)
  const query = new URL(path(base), 'http://localhost/api/').searchParams
  assert.equal(query.get('key'), 'demo/device')
  assert.equal(query.get('model_id'), 'lab')
  assert.equal(query.get('revision'), '12')
  assert.deepEqual(query.getAll('points'), ['first', 'last'])
  assert.equal(points.size, 2)
})

test('实例编辑只发送脏字段，使用编辑基准结构版本，保留空字典、移回根和布尔假值', () => {
  assert.equal(nodePatch(base, node, unchanged), undefined)
  assert.deepEqual(nodePatch(base, node, { ...unchanged, name: '新名称' }), {
    ...version,
    name: '新名称',
  })
  const edited = { group_id: null, properties: {}, signal: false, connection: false }
  assert.deepEqual(nodePatch(base, node, { ...unchanged, ...edited }), { ...version, ...edited })
  const display = { mode: 'fixed', digits: 0 }
  assert.deepEqual(nodePatch(base, node, { display }), { ...version, display })
  const history = { mode: 'interval', interval_seconds: 15 }
  assert.deepEqual(nodePatch(base, node, { ...unchanged, history }), { ...version, history })
  assert.deepEqual(base.property_values.m1, { diameter: 25.4, enabled: false })
})
