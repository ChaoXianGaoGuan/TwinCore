import type { Rule, Reading } from '../../shared/model'
import type { Incident } from '../../shared/alarms'

export const reasons: Record<string, string> = {
  recovered: '条件恢复',
  node_deleted: '实例已删除',
  rule_changed: '规则已修改',
  rule_deleted: '规则已删除',
  rule_disabled: '规则已停用',
  connection_removed: '连接能力已移除',
}

export function trial(rule: Rule, r?: Reading) {
  if (!rule.enabled) return '已停用'
  if (!r) return '尚未采样'
  if (r.quality !== 'good' || r.value === null || typeof r.value !== typeof rule.threshold)
    return '不可试算'
  const a = r.value,
    b = rule.threshold
  const hit = { eq: a === b, ne: a !== b, gt: a > b, gte: a >= b, lt: a < b, lte: a <= b }
  return hit[rule.operator] ? '试算命中' : '未命中'
}
export function status(a: Incident) {
  return a.active ? '活动' : a.close_reason && a.close_reason !== 'recovered' ? '已关闭' : '已恢复'
}
