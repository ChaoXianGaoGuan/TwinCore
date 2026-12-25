import type { Alarm } from '../../shared/alarms'
import type { Rule } from '../../shared/model'
import { qualities } from '../../shared/format.ts'

// 质量告警仍参与活动告警筛选，但不重复显示在规则摘要中。
export function activeRules(alarms: Alarm[], rules: Record<string, Rule>) {
  return alarms
    .flatMap((a) => {
      if (!a.rule_id) return []
      const rule = rules[a.rule_id]
      return [{ alarm: a, rule, name: rule?.name ?? a.message }]
    })
    .sort((a, b) => b.alarm.created - a.alarm.created || b.alarm.id - a.alarm.id)
}

export function pointDisplay(
  quality: string | undefined,
  waveform: boolean,
  rules: ReturnType<typeof activeRules>,
) {
  const valid = quality === 'good'
  const badge = waveform ? '波形目录' : !quality || valid ? '' : (qualities[quality] ?? '异常')
  const tone =
    waveform || !quality || quality === 'unavailable'
      ? 'muted'
      : !valid
        ? 'degraded'
        : rules.length
          ? 'alarm'
          : 'normal'
  const summary = rules.length
    ? rules[0].name +
      (rules.length > 1 ? ' · 另有 ' + (rules.length - 1) + ' 条' : '') +
      (valid ? '' : ' · 待有效数据复核')
    : ''
  return { badge, tone, summary }
}
