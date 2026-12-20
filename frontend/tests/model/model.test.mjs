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
  parents,
  propertyPayload,
} from '../../src/shared/model.ts'

const a = { node_id: 'a', parent_id: null, name: '同名', type_id: 'laser' }
const b = { node_id: 'b', parent_id: 'a', name: '同名', type_id: 'mirror' }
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
  nodes: [b, a, { ...a, node_id: 'c' }],
  relations: { e },
}

test('移动排除自身、整棵子树和不允许此类型的上级', () => {
  const index = indexModel({
    ...data,
    template: {
      ...data.template,
      entity_types: [
        { type_id: 'laser', allowed_children: ['mirror'] },
        { type_id: 'mirror', allowed_children: null },
      ],
    },
  })
  assert.deepEqual(parents(index, 'laser', a), [])
  assert.deepEqual(
    parents(index, 'mirror', b).map((n) => n.node_id),
    ['a', 'c'],
  )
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
  assert.equal(index.children.get(null).length, 2)
  assert.deepEqual(index.path(b), [a, b])
  assert.deepEqual(
    neighborhood(index, b).map((x) => [x.label, x.direction]),
    [
      ['包含', 'in'],
      ['传输', 'in'],
    ],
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
test('同一邻居只绘制一次，虚线和业务边可分别定位', () => {
  const { rows } = layout(neighborhood(indexModel(data), b))
  assert.equal(rows.filter((r) => r.first).length, 1)
  assert.equal(rows[0].center, rows[1].center)
  assert.notEqual(rows[0].y, rows[1].y)
  assert.equal(rows[1].edge.relation_id, 'e')
})
test('解除关系不移除实体或归属，更新依据也识别为并发变更', () => {
  assert.deepEqual(
    neighborhood(indexModel({ ...data, relations: {} }), b).map((x) => x.label),
    ['包含'],
  )
  assert.equal(sameEdge(e, { ...e }), true)
  assert.equal(sameEdge(e, undefined), false)
  assert.equal(sameEdge(e, { ...e, evidence: '修订' }), false)
})
