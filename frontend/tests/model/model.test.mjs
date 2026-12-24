import test from 'node:test'
import assert from 'node:assert/strict'
import {
  indexModel,
  fits,
  duplicate,
  neighborhood,
  sameEdge,
  relationPayload,
  layout,
  propertyPayload,
} from '../../src/shared/model.ts'

const a = { node_id: 'a', group_id: null, name: '同名', type_id: 'laser' }
const b = { node_id: 'b', group_id: 'g', name: '同名', type_id: 'mirror' }
const k = {
  relation_type_id: 'optical',
  name: '传输',
  source_types: ['laser'],
  target_types: ['mirror'],
  directed: true,
}
const e = {
  source_id: 'a',
  target_id: 'b',
  relation_type_id: 'optical',
  relation_id: 'e',
  evidence: '外部登记',
  verification: 'observed',
}
test('新增关系使用后端默认值，编辑只改变表单字段并检查隐藏信息冲突', () => {
  const draft = { relation_id: 'e', relation_type_id: 'optical', source_id: 'a', target_id: 'c' }
  assert.deepEqual(relationPayload(draft), draft)
  assert.deepEqual(relationPayload(draft, e), { ...e, target_id: 'c' })
  assert.equal(sameEdge(e, { ...e, verification: 'confirmed' }), false)
})

const reverse = { ...e, relation_id: 'r', source_id: 'b', target_id: 'a' }
const data = {
  template: { entity_types: [], relation_types: [k] },
  groups: [{ group_id: 'g', parent_group_id: null, name: '组合' }],
  nodes: [b, a, { ...a, node_id: 'c' }],
  relations: { e },
}

test('组合不出现在关系端点集合', () => {
  const index = indexModel(data)
  assert.ok(index.groups.has('g') && !index.nodes.has('g'))
  assert.equal(index.children.get('g')[0], b)
})
test('必填布尔和数字保留 false 和 0，可选空文本不提交', () => {
  const type = {
    properties: [
      { property_id: 'ok', value_type: 'boolean', required: true, name: '正常' },
      { property_id: 'n', value_type: 'number', required: true, name: '数量' },
      { property_id: 'other', value_type: 'text' },
    ],
  }
  assert.deepEqual(propertyPayload(type, { ok: false, n: '0', other: '' }), { ok: false, n: 0 })
  assert.throws(() => propertyPayload(type, { ok: false }), /数量/)
})
test('多根、同名、子先于父及归属和关系共存', () => {
  const index = indexModel(data)
  assert.equal(index.children.get(null).length, 3)
  assert.deepEqual(index.path(b), [index.rows.get('g'), b])
  assert.deepEqual(
    neighborhood(index, b).map((x) => [x.label, x.direction]),
    [['传输', 'in']],
  )
  assert.equal(neighborhood(index, a)[0].direction, 'out')
})
test('有向端点限制与无向反向去重', () => {
  const pair = { ...k, directed: false }
  assert.ok(fits(k, a, b) && !fits(k, b, a) && fits(pair, b, a))
  assert.equal(duplicate([e], reverse, k), false)
  assert.equal(duplicate([e], reverse, pair), true)
  assert.equal(duplicate([e], e, k), false)
  assert.equal(duplicate([e], { ...e, relation_id: 'new' }, k), true)
})
test('同一邻居只绘制一次，不同业务边可分别定位', () => {
  const { rows } = layout(neighborhood(indexModel({ ...data, relations: { reverse, e } }), b))
  assert.equal(rows.filter((r) => r.first).length, 1)
  assert.equal(rows[0].center, rows[1].center)
  assert.notEqual(rows[0].y, rows[1].y)
  assert.equal(rows[1].edge.relation_id, 'e')
})
test('解除关系不移除实体或归属，更新依据也识别为并发变更', () => {
  assert.deepEqual(
    neighborhood(indexModel({ ...data, relations: {} }), b).map((x) => x.label),
    [],
  )
  assert.equal(sameEdge(e, { ...e }), true)
  assert.equal(sameEdge(e, undefined), false)
  assert.equal(sameEdge(e, { ...e, evidence: '修订' }), false)
})
