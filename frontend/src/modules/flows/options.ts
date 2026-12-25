import { inputSeconds } from '../../shared/format.ts'
import type { FlowNode, Options } from './types'

export function historyOnly(nodes: FlowNode[]) {
  return nodes.some((n) => n.op === 'dataset' || (n.op === 'signal' && n.params.role === 'label'))
}
export interface RunForm {
  mode: Options['mode']
  session: string
  capture: string
  range: boolean
  start: string
  end: string
  align: 'union' | 'step' | 'anchor'
  step: number
  anchor: string
  fill: NonNullable<Options['fill']>
  maxAge: number
  missing: NonNullable<Options['missing']>
}
export function runOptions(form: RunForm, nodes: FlowNode[], version?: number, initial?: Options): Options {
  const opts: Options = { mode: form.mode }
  if (version) opts.version = version
  if (form.session) opts.session_id = form.session
  if (form.mode === 'live') {
    if (historyOnly(nodes)) throw Error('含标签或数据集的流程需要历史计算。')
    if (form.capture) opts.capture_id = form.capture
    return opts
  }
  opts.missing = form.missing
  if (form.range || !form.session) {
    const start = inputSeconds(form.start, initial?.start),
      end = inputSeconds(form.end, initial?.end)
    if (!(end > start)) throw Error('结束时间必须晚于开始时间。')
    Object.assign(opts, { start, end })
  }
  if (form.align === 'step') {
    if (!Number.isFinite(form.step) || form.step <= 0) throw Error('请指定有效的采样间隔。')
    opts.step_s = form.step
  } else if (form.align === 'anchor') {
    if (!nodes.some((n) => n.id === form.anchor && n.op === 'signal' && n.params.role !== 'label'))
      throw Error('请选择非标签测点作为对齐基准。')
    opts.anchor = form.anchor
  }
  opts.fill = form.fill
  if (form.fill === 'forward') {
    if (!Number.isFinite(form.maxAge) || form.maxAge <= 0) throw Error('向前填充须指定有效期限。')
    opts.max_age_s = form.maxAge
  }
  return opts
}
