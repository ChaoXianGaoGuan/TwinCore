import assert from 'node:assert/strict'
import test from 'node:test'
import { parseRegistration } from '../../src/modules/flows/registration.ts'

const record = {
  id: 'depth',
  name: '预测',
  version: '1.0',
  endpoint: 'http://127.0.0.1:9022/predict',
  inputs: {
    power_pd: { dtype: 'float64', unit: '1' },
    ccd: {
      dtype: 'uint16',
      shape: [512, 512],
      dimensions: ['row', 'col'],
      semantic: 'image',
      unit: 'ADU',
    },
  },
  outputs: { result: { dtype: 'float32', unit: '1', semantic: 'relative_depth_estimate' } },
}

test('从注册文件填入标量和图像端口，补齐缺省超时', () => {
  const value = parseRegistration('\uFEFF' + JSON.stringify(record), [9022])
  assert.equal(value.timeout_s, 5)
  assert.deepEqual(value.inputs.ccd, record.inputs.ccd)
  assert.deepEqual(value.inputs.power_pd, { dtype: 'float64', shape: [], unit: '1' })
  assert.equal(value.outputs.result.semantic, 'relative_depth_estimate')
  assert.equal(value.description, '')
})

test('拒绝模型权重、越权地址和无法还原的端口', () => {
  assert.throws(() => parseRegistration(JSON.stringify(record), [9022], 'another'), /算法 ID/)
  assert.throws(() => parseRegistration(JSON.stringify(record), []), /允许列表/)
  for (const change of [
    { weights: [1, 2, 3] },
    { timeout_s: 0 },
    { endpoint: 'http://127.0.0.1:9000/test' },
    { endpoint: 'http://example.org:9022/test' },
    { endpoint: 'http://127.0.0.1:9022/predict?query=1' },
    { inputs: null },
    { outputs: {} },
    { inputs: { x: { dtype: 'unknown' } } },
    { name: 12 },
    { inputs: { x: { dtype: 'float32', shape: ['2'] } } },
    { inputs: { x: { dtype: 'float32', shape: [1], dimensions: ['x y'] } } },
  ])
    assert.throws(() => parseRegistration(JSON.stringify({ ...record, ...change }), [9022]))
  assert.throws(() => parseRegistration('{"id":', [9022]), /解析 JSON/)
})
