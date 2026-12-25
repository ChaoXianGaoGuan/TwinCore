import type { ArrayResource, DataSpec, DType, Signal } from './model.ts'

export const origins = {
  instrument: '仪器采集',
  readback: '设备回读',
  statistic: '统计计算',
  calibration: '实验标定',
  estimate: '模型估计',
  truth: '仿真真值',
  manual: '人工输入',
}
export const dtypes = ['float64', 'float32', 'int32', 'uint16', 'uint8', 'bool', 'string'] as const
export const isScalar = (s: Signal) => !['waveform', 'array'].includes(s.value_type)
export const unitLabel = (unit?: string) => (unit === '1' ? '无量纲' : unit || '')
export const valueUnit = (unit?: string) => (unit === '1' ? '' : unit || '')
export function specLabel(spec?: DataSpec | null) {
  if (!spec) return ''
  return [
    spec.dtype + (spec.shape?.length ? '[' + spec.shape.join('×') + ']' : ''),
    unitLabel(spec.unit),
  ]
    .filter(Boolean)
    .join(' · ')
}
export function defaultSpec(signal: Signal): DataSpec {
  return (
    signal.data_spec || {
      dtype:
        signal.value_type === 'boolean'
          ? 'bool'
          : signal.value_type === 'string'
            ? 'string'
            : 'float64',
      shape: [],
      unit: signal.unit,
    }
  )
}
export interface SpecFields {
  dtype: DType
  shape: string
  unit: string
  semantic: string
  dimensions: string
}
export function specFields(s?: DataSpec | null): SpecFields {
  return {
    dtype: s?.dtype ?? 'float64',
    shape: s?.shape?.join(', ') ?? '',
    dimensions: s?.dimensions?.join(', ') ?? '',
    semantic: s?.semantic ?? '',
    unit: s?.unit ?? '',
  }
}
export function parseSpec(fields: SpecFields, array = false): DataSpec {
  const shape = fields.shape.trim()
    ? fields.shape
        .trim()
        .split(/\s*[,，xX×]\s*|\s+/)
        .map(Number)
    : []
  if (array && !shape.length) throw Error('请填写数组形状')
  if (shape.some((n) => !Number.isSafeInteger(n) || n < 1)) throw Error('每个维度都须是正整数')
  if (fields.dtype === 'string' && shape.length) throw Error('暂不支持字符串数组')
  const dims = fields.dimensions.trim()
  const dimensions = dims ? dims.split(/[,，\s]+/g) : []
  if (
    dimensions.length &&
    (dimensions.length !== shape.length || new Set(dimensions).size !== dimensions.length)
  )
    throw Error('每个维度需要一个不重复的轴名，如 row, col')
  return {
    dtype: fields.dtype,
    shape,
    unit: fields.unit.trim(),
    ...(fields.semantic.trim() && { semantic: fields.semantic.trim() }),
    ...(dimensions.length && { dimensions }),
  }
}

export function resourcePath(id: string) {
  return '/api/resources/' + encodeURIComponent(id)
}
export function bytesLabel(n?: number | null) {
  if (n == null) return '—'
  if (n < 1024) return n + ' B'
  if (n < 1024 ** 2) return (n / 1024).toFixed(1) + ' KiB'
  if (n < 1024 ** 3) return (n / 1024 ** 2).toFixed(2) + ' MiB'
  return (n / 1024 ** 3).toFixed(2) + ' GiB'
}

// 数据区是 C 顺序的小端原始字节。用 DataView 明确指定字节序，不解释为浏览器主机端序。
export function decodeResource(resource: ArrayResource, data: ArrayBuffer) {
  const { dtype, shape, nbytes } = resource
  const view = new DataView(data)
  const read = {
    uint8: (i: number) => view.getUint8(i),
    bool: (i: number) => view.getUint8(i),
    uint16: (i: number) => view.getUint16(2 * i, true),
    int32: (i: number) => view.getInt32(4 * i, true),
    float32: (i: number) => view.getFloat32(4 * i, true),
    float64: (i: number) => view.getFloat64(8 * i, true),
  }
  if (dtype === 'string' || !Object.hasOwn(read, dtype)) throw Error('此类型请下载原始数据')
  const size = { uint8: 1, bool: 1, uint16: 2, int32: 4, float32: 4, float64: 8 }[dtype]
  if (
    !shape.length ||
    shape.some((n) => !Number.isSafeInteger(n) || n < 1) ||
    size * shape.reduce((a, n) => a * n, 1) !== data.byteLength ||
    nbytes !== data.byteLength
  )
    throw Error('资源长度与数组定义不一致')
  return read[dtype]
}

export function planeSize(shape: number[], fold = false) {
  const width = shape.at(-1)!,
    height = shape.at(-2) || 1
  const square = Math.sqrt(width)
  const slices = shape.slice(0, -2).reduce((a, n) => a * n, 1)
  if (fold && shape.length === 1 && Number.isInteger(square))
    return { width: square, height: square, slices }
  return { width, height, slices }
}
