import assert from 'node:assert/strict'
import test from 'node:test'
import { bindings, CONSTANT, deriveRequest } from '../../src/modules/flows/derivation.ts'
import { buildDataset } from '../../src/modules/flows/graph.ts'

const manifest = { features: ['power_pd', 'power_scale', 'ccd'], labels: ['mean_depth_label'] }
const number = { dtype: 'float64', shape: [], unit: '1' }
const algorithm = {
  id: 'optical_power',
  version: '1.0',
  inputs: { power_pd: number, power_scale: number, target_pd: number },
}
test('派生流程按同名特征映射，训练标签不能用作算法输入', () => {
  const rows = bindings(algorithm, manifest)
  assert.deepEqual(
    rows.map((r) => r.column),
    ['power_pd', 'power_scale', CONSTANT],
  )
  assert.throws(() => deriveRequest(algorithm, manifest, rows), /数值/)
  rows[2].literal = '1'
  assert.deepEqual(deriveRequest(algorithm, manifest, rows), {
    model_id: 'optical_power',
    version: '1.0',
    mapping: { power_pd: 'power_pd', power_scale: 'power_scale' },
    constants: { target_pd: 1 },
  })
  rows[1].column = 'mean_depth_label'
  assert.throws(() => deriveRequest(algorithm, manifest, rows), /非标签/)
})
test('数组必须映射特征，布尔和文本常量保持类型', () => {
  const a = {
    id: 'test',
    version: '2',
    inputs: {
      image: { dtype: 'uint16', shape: [512, 512] },
      active: { dtype: 'bool', shape: [] },
      note: { dtype: 'string', shape: [] },
    },
  }
  const rows = bindings(a, manifest)
  assert.equal(rows[0].column, '')
  rows[0].column = CONSTANT
  assert.throws(() => deriveRequest(a, manifest, rows), /数组输入/)
  rows[0].column = 'ccd'
  rows[1].literal = 'false'
  rows[2].literal = '001'
  assert.deepEqual(deriveRequest(a, manifest, rows).constants, { active: false, note: '001' })
})
test('明确选择仿真真值时只作为标签加入，并复用用户指定的列名', () => {
  const p = { nodes: [] },
    signals = {
      a: { origin: 'instrument', value_type: 'number' },
      b: { origin: 'truth', value_type: 'number' },
    }
  const params = [
    { id: 'a', name: '功率', column: 'power', role: 'feature' },
    { id: 'b', name: '标签', column: 'depth_label', role: 'label' },
  ]
  buildDataset(p, signals, ['a', 'b'], undefined, params)
  assert.deepEqual(p.nodes[0].params.columns, ['power', 'depth_label'])
  assert.equal(p.nodes[2].params.role, 'label')
  assert.equal(p.nodes[2].name, '标签')
})
