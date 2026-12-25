import type { InjectionKey, ShallowRef } from 'vue'
import type { Algorithm, DatasetDetail, Derivation } from './types'
import type { DataSpec } from '../../shared/model'

// 生成的草稿仅在当前工作台内传递，不在 URL 或持久缓存存放常量、测点清单或训练快照。
export const draftKey: InjectionKey<ShallowRef<Derivation | undefined>> = Symbol('derived')
export const CONSTANT = '#constant'
export interface Binding {
  name: string
  spec: DataSpec
  column: string
  literal: string
}
type Manifest = DatasetDetail['manifest']
export function bindings(algorithm: Algorithm, manifest: Manifest): Binding[] {
  return Object.entries(algorithm.inputs).map(([name, spec]) => ({
    name,
    spec,
    column: manifest.features.includes(name) ? name : spec.shape.length ? '' : CONSTANT,
    literal: spec.dtype === 'bool' ? 'true' : '',
  }))
}
export function deriveRequest(algorithm: Algorithm, manifest: Manifest, rows: Binding[]) {
  const mapping: Record<string, string> = {}
  const constants: Record<string, string | boolean | number> = {}
  for (const { name, spec, column, literal } of rows) {
    if (column !== CONSTANT) {
      if (!manifest.features.includes(column) || manifest.labels.includes(column))
        throw Error('请为 ' + name + ' 选择非标签的训练特征。')
      mapping[name] = column
    } else if (spec.shape.length) throw Error('数组输入必须连接数据集特征。')
    else if (spec.dtype === 'bool') constants[name] = literal === 'true'
    else if (spec.dtype === 'string') constants[name] = literal
    else {
      const number = Number(literal)
      if (String(literal).trim() === '' || !Number.isFinite(number))
        throw Error('请填写 ' + name + ' 的数值。')
      constants[name] = number
    }
  }
  if (!Object.keys(mapping).length) throw Error('请至少复用一个数据集特征。')
  return { model_id: algorithm.id, version: algorithm.version, mapping, constants }
}
