import type { Reading } from './model'

export const qualities: Record<string, string> = {
  good: '有效',
  bad: '异常',
  stale: '过期',
  unavailable: '不可用',
}
export const kinds = { number: '数值', boolean: '布尔', string: '文本', waveform: '波形' }
export function value(r?: Reading) {
  if (!r) return '尚未采样'
  return r.value === null
    ? '—'
    : typeof r.value === 'boolean'
      ? r.value
        ? '真'
        : '假'
      : String(r.value)
}
export const clock = (s: number) => new Date(s * 1000).toLocaleTimeString('zh-CN', { hour12: false })
export const dateTime = (s: number) => new Date(s * 1000).toLocaleString('zh-CN', { hour12: false })
export function local(s: number) {
  const d = new Date(s * 1000)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 19)
}
