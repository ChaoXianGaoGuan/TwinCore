import test from 'node:test'
import assert from 'node:assert/strict'
import { indexModel } from '../../src/shared/model.ts'
import { formatNumber, value } from '../../src/shared/format.ts'
import { treeRows, toggleGroup } from '../../src/shared/entityTree.ts'

const nodes = [
  ['laser', '本体', 'cabinet'],
  ['power', '功率', 'cabinet'],
  ['temp', '温度', 'cabinet'],
  ['other', '温度', 'root'],
  ['same', '温度', 'root'],
  ['wave', '波形', 'root'],
  ['b', '另一根', null],
].map(([node_id, name, group_id]) => ({ node_id, name, group_id, type_id: 't' }))
const index = indexModel({
  groups: [
    { group_id: 'root', name: '光路', parent_group_id: null },
    { group_id: 'cabinet', name: '激光器', parent_group_id: 'root' },
  ],
  nodes,
  relations: {},
  template: { entity_types: [{ type_id: 't', name: '设备' }], relation_types: [] },
})
const ids = ['laser', 'power', 'temp', 'other', 'same', 'b']
test('父级只选择候选测点，保留其他根，半选补全，全选取消', () => {
  const rows = treeRows(index, ids, '', new Set())
  assert.deepEqual(rows[0].ids, ids.slice(0, -1))
  assert.deepEqual(rows.find((r) => r.n.node_id === 'laser').ids, ['laser'])
  assert.equal(
    rows.some((r) => r.n.node_id === 'wave'),
    false,
  )
  const checked = toggleGroup(['b', 'temp'], rows[0].ids)
  assert.deepEqual(new Set(checked), new Set(ids))
  assert.deepEqual(toggleGroup(checked, rows[0].ids), ['b'])
  assert.equal(treeRows(index, ids, '', new Set(['root'])).length, 2)
})
test('搜索仅级联匹配测点，保留未匹配项，展开折叠分支', () => {
  const rows = treeRows(index, ids, '温度', new Set(['root']))
  assert.deepEqual(rows[0].ids, ['temp', 'other', 'same'])
  assert.deepEqual(rows[1].ids, ['temp'])
  assert.deepEqual(toggleGroup(['power', 'temp'], rows[1].ids), ['power'])
  assert.deepEqual(treeRows(index, ids, '激光器', new Set())[0].ids, ['laser', 'power', 'temp'])
})
test('同名时按路径区分，路径相同时提供序号，不泄露内部标识', () => {
  assert.equal(index.label('power'), '功率')
  assert.equal(index.label('temp'), '光路 / 激光器 / 温度')
  assert.notEqual(index.label('same'), index.label('other'))
  assert.ok(!index.label('same').includes('same'))
})
test('自动显示保留六位有效数字，极小值不丢失，自定义精度保留零', () => {
  assert.equal(formatNumber(99.283746192), '99.2837')
  assert.equal(formatNumber(0.0000000234), '2.34e-8')
  assert.equal(formatNumber(0), '0')
  assert.equal(formatNumber(1.1, { mode: 'fixed', digits: 0 }), '1')
  assert.equal(formatNumber(1.1, { mode: 'significant', digits: 4 }), '1.100')
  assert.equal(formatNumber(1.1, { mode: 'scientific', digits: 4 }), '1.100e+0')
  const row = { value: 79.9998 }
  assert.equal(value(row, { mode: 'fixed', digits: 2 }), '80.00')
  assert.equal(row.value, 79.9998)
  assert.equal(value({ value: false }), '假')
  assert.equal(value({ value: null }), '—')
})

test('跨组监测不改变组合范围，多种监测关系去重且不沿关系递归', () => {
  const edge = { source_id: 'power', target_id: 'b', relation_type_id: 'm' }
  const ix = indexModel({
    nodes: [...nodes, { node_id: 'target', name: '外部', type_id: 't', group_id: 'empty' }],
    groups: [...index.groups.values(), { group_id: 'empty', name: '外组', parent_group_id: null }],
    template: {
      entity_types: [],
      relation_types: [
        { relation_type_id: 'm', semantic: 'measurement' },
        { relation_type_id: 'alt', semantic: 'measurement' },
      ],
    },
    relations: {
      a: edge,
      b: { ...edge, relation_type_id: 'alt' },
      c: { ...edge, source_id: 'b', target_id: 'target' },
    },
  })
  const rows = treeRows(ix, ids, '', new Set())
  const values = (id) => rows.find((r) => r.n.node_id === id && !r.self).ids
  assert.deepEqual(values('target'), ['b'])
  assert.deepEqual(values('empty'), [])
  assert.deepEqual(values('b'), ['b', 'power'])
  assert.deepEqual(rows.find((r) => r.self).ids, ['b'])
  assert.deepEqual(values('root'), ids.slice(0, -1))
})
