import type { Reading, NumberDisplay } from './model'

export const qualities: Record<string, string> = {
  good: '有效',
  bad: '异常',
  stale: '过期',
  unavailable: '不可用',
}
export const kinds = {
  number: '数值',
  boolean: '布尔',
  string: '文本',
  waveform: '波形',
  array: '数组',
}
// 格式化只作用于最终展示。小量使用科学计数法，避免自动模式将非零值显示成零。
export function formatNumber(v: number, display?: NumberDisplay | null) {
  const digits = display?.digits ?? 6
  if (display?.mode === 'fixed' && Math.abs(v) < 1e21) return v.toFixed(digits)
  if (display?.mode === 'scientific') return v.toExponential(digits - 1)
  if (display?.mode === 'significant') return v.toPrecision(digits)
  if (display?.mode === 'fixed')
    return v.toLocaleString('en-US', {
      useGrouping: false,
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    })
  const rounded = Number(v.toPrecision(6))
  if (!Number.isFinite(rounded)) return String(v)
  return Math.abs(rounded) >= 1e7 || (rounded !== 0 && Math.abs(rounded) < 1e-4)
    ? rounded.toExponential()
    : String(rounded)
}

export function value(r?: Pick<Reading, 'value'>, display?: NumberDisplay | null) {
  if (!r) return '尚未采样'
  if (r.value && typeof r.value === 'object')
    return r.value.dtype + ' [' + r.value.shape.join(' × ') + ']'
  if (typeof r.value === 'number') return formatNumber(r.value, display)
  return r.value === null
    ? '—'
    : typeof r.value === 'boolean'
      ? r.value
        ? '真'
        : '假'
      : String(r.value)
}
export const clock = (s: number) =>
  new Date(s * 1000).toLocaleTimeString('zh-CN', { hour12: false })
export const dateTime = (s: number) => new Date(s * 1000).toLocaleString('zh-CN', { hour12: false })
export function local(s: number) {
  const d = new Date(s * 1000)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, d.getMilliseconds() ? 23 : 19)
}
// 浏览器的日期控件最多显示毫秒。传递未编辑的采集区间时保留源时间精度。
export function inputSeconds(text: string, original?: number) {
  const ms = Date.parse(text)
  if (original != null && (text === local(original) || ms === Math.trunc(original * 1000)))
    return original
  return ms / 1000
}
