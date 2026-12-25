import assert from 'node:assert/strict'
import test from 'node:test'
import {
  bytesLabel,
  parseSpec,
  specFields,
  decodeResource,
  planeSize,
  specLabel,
  resourcePath,
} from '../../src/shared/dataSpec.ts'

test('平台容量与训练包大小使用统一的二进制单位', () => {
  assert.deepEqual([null, 0, 1023, 1024, 1024 ** 2, 1024 ** 3].map(bytesLabel),
    ['—', '0 B', '1023 B', '1.0 KiB', '1.00 MiB', '1.00 GiB'])
})

test('规格编辑保留数据类型、单位、语义与维度顺序，不接受不完整声明', () => {
  const spec = {
    dtype: 'uint16',
    shape: [8, 8],
    unit: 'ADU',
    semantic: 'image',
    dimensions: ['row', 'col'],
  }
  assert.deepEqual(parseSpec(specFields(spec)), spec)
  assert.equal(specLabel(spec), 'uint16[8×8] · ADU')
  const fields = specFields()
  const parsed = parseSpec({ ...fields, shape: '2 × 3，4', dimensions: 'time row col' })
  assert.deepEqual(parsed.shape, [2, 3, 4])
  assert.throws(() => parseSpec(fields, true), /形状/)
  assert.throws(() => parseSpec({ ...fields, shape: '4,0' }), /正整数/)
  assert.throws(() => parseSpec({ ...fields, shape: '6', dtype: 'string' }), /字符串/)
  assert.throws(() => parseSpec({ ...fields, shape: '3,5', dimensions: 'x,x' }), /轴名/)
  assert.throws(() => parseSpec({ ...fields, shape: '3,5', dimensions: 'x' }), /轴名/)
})
test('CCD 以小端读取，长度与编码不匹配时拒绝显示', () => {
  const data = new Uint8Array([1, 2, 255, 255, 0, 0, 0, 1]).buffer
  const image = { dtype: 'uint16', shape: [2, 2], nbytes: 8 }
  const pixel = decodeResource(image, data)
  assert.equal(pixel(0), 513)
  assert.equal(pixel(1), 65535)
  assert.equal(pixel(3), 256)
  assert.throws(() => decodeResource({ ...image, nbytes: 4 }, data), /长度/)
  assert.throws(() => decodeResource({ ...image, shape: [2, 3] }, data), /长度/)
  assert.throws(() => decodeResource({ ...image, dtype: 'string' }, data), /下载/)
  assert.equal(resourcePath('pic/<a>.npy'), '/api/resources/pic%2F%3Ca%3E.npy')
})
test('数组切片只作用于展示，64 元向量默认保持一维', () => {
  assert.deepEqual(planeSize([64]), { width: 64, height: 1, slices: 1 })
  assert.deepEqual(planeSize([64], true), { width: 8, height: 8, slices: 1 })
  assert.deepEqual(planeSize([64, 2], true), { width: 2, height: 64, slices: 1 })
  assert.deepEqual(planeSize([2, 3, 4, 5]), { width: 5, height: 4, slices: 6 })
  const b = new ArrayBuffer(8)
  new DataView(b).setFloat64(0, -3.25, true)
  assert.equal(decodeResource({ dtype: 'float64', shape: [1], nbytes: 8 }, b)(0), -3.25)
})
