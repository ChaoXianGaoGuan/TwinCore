import { dtypes, parseSpec, specFields } from '../../shared/dataSpec.ts'
import type { DataSpec, DType } from '../../shared/model.ts'
import type { Algorithm, Ports } from './types.ts'

const identifier = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/
const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)

function readPorts(raw: unknown, title: string): Ports {
  if (!isRecord(raw) || !Object.keys(raw).length || Object.keys(raw).length > 128)
    throw Error(title + '端口须为包含 1 至 128 项的对象。')
  return Object.fromEntries(
    Object.entries(raw).map(([key, spec]) => {
      if (
        !identifier.test(key) ||
        !isRecord(spec) ||
        !dtypes.includes(spec.dtype as DType) ||
        Object.keys(spec).some(
          (k) => !['dtype', 'shape', 'unit', 'semantic', 'dimensions'].includes(k),
        )
      )
        throw Error(title + '端口名称或数据定义无效，请检查 ' + key)
      const { shape = [], dimensions = [], unit = '', semantic = null } = spec
      if (
        !Array.isArray(shape) ||
        shape.length > 8 ||
        shape.some((n) => !Number.isSafeInteger(n) || n <= 0) ||
        !Array.isArray(dimensions) ||
        dimensions.some((d) => typeof d !== 'string' || !d || /[\s，,]/.test(d)) ||
        typeof unit !== 'string' ||
        (semantic !== null && typeof semantic !== 'string')
      )
        throw Error(title + '端口的形状、轴名或单位无效，请检查 ' + key)
      const declared: DataSpec = { dtype: spec.dtype as DType, shape, unit, semantic, dimensions }
      return [key, parseSpec(specFields(declared))]
    }),
  )
}

// 仅解析注册声明。导入不调用 HTTP，不加载模型文件，也不覆盖现有版本。
export function parseRegistration(text: string, allowed: number[], previousId?: string): Algorithm {
  let data: unknown
  try {
    data = JSON.parse(text.replace(/^\uFEFF/, ''))
  } catch {
    throw Error('无法解析 JSON，请选择算法团队提供的 registration.json。')
  }
  const fields = [
    'id',
    'version',
    'name',
    'description',
    'endpoint',
    'timeout_s',
    'inputs',
    'outputs',
  ]
  if (!isRecord(data) || Object.keys(data).some((k) => !fields.includes(k)))
    throw Error('请选择算法注册声明 registration.json，文件中只应有算法信息和端口定义。')
  const { id, version, name, description = '', endpoint, timeout_s = 5 } = data
  if (typeof id !== 'string' || !identifier.test(id) || (previousId && id !== previousId))
    throw Error('算法 ID 无效或与当前算法不一致。')
  if (
    typeof version !== 'string' ||
    !/^[A-Za-z0-9_][A-Za-z0-9_.-]{0,47}$/.test(version) ||
    typeof name !== 'string' ||
    !name.trim() ||
    name.length > 120 ||
    typeof description !== 'string' ||
    description.length > 2000
  )
    throw Error('请检查算法名称、版本和说明。')
  const host =
    typeof endpoint === 'string' &&
    /^http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})\/[a-zA-Z0-9_/-]+$/.exec(endpoint)
  if (
    !host ||
    typeof endpoint !== 'string' ||
    endpoint.length > 512 ||
    !allowed.includes(Number(host[1]))
  )
    throw Error('文件中的服务地址不在当前工作台的本机端口允许列表内。')
  if (
    typeof timeout_s !== 'number' ||
    !Number.isFinite(timeout_s) ||
    timeout_s < 0.1 ||
    timeout_s > 30
  )
    throw Error('调用超时须在 0.1 至 30 秒之间。')
  return {
    id,
    version,
    name,
    description,
    endpoint,
    timeout_s,
    inputs: readPorts(data.inputs, '输入'),
    outputs: readPorts(data.outputs, '输出'),
  }
}
