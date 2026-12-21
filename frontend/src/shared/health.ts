export interface Subscriber {
  healthy: boolean | null
  last_success: number | null
  last_failure: number | null
  last_error: string | null
  failure_count: number
  failed_samples: number
  pending?: string[]
}
export interface Source {
  source_id: string
  last_report_at: number
  last_success_at: number | null
  timeout_seconds: number | null
  timed_out: boolean
  error: string | null
}
export interface Health {
  subscribers: Record<string, Subscriber>
  sources: Record<string, Source>
  storage: {
    level: string
    free_bytes?: number
    database_bytes?: number
    checked_at?: number
  }
}

export const labels: Record<string, string> = {
  history: '历史存储', alerts: '测点告警', disk_alerts: '磁盘告警',
  upstream_alerts: '来源告警', history_cache: '历史策略缓存', websocket: '消息推送',
}
export const diskLabels: Record<string, string> = {
  notice: '磁盘剩余空间偏低', warning: '磁盘空间不足', critical: '磁盘空间严重不足',
  unknown: '无法检查磁盘空间', memory: '内存库', normal: '正常',
}

export function alarmUnknown(sub: Subscriber | undefined, id: string) {
  return !sub || sub.healthy !== true || !!sub.pending?.includes(id)
}

// 已记录的活动告警和当前判定能力是两个独立事实，互不覆盖。
export function pointState(active: boolean, unknown: boolean, quality: string, source: string) {
  const flags = [active ? '活动告警' : '', unknown ? '告警未知' : '', source, quality]
  return flags.filter(Boolean).join(' · ') || '正常'
}

export function warnings(h: Health) {
  const result: string[] = []
  for (const [key, sub] of Object.entries(h.subscribers)) {
    if (sub.healthy === false) {
      result.push(key === 'alerts' ? '告警判定不可用，可能漏报'
        : key === 'history' ? '历史存储异常，部分观测可能未保存'
        : (labels[key] ?? key) + '异常')
    } else if (sub.pending?.length) {
      result.push(key === 'alerts' ? sub.pending.length + ' 个测点待重新判定' : '来源告警待复核')
    }
  }
  for (const s of Object.values(h.sources)) {
    if (s.error) result.push(s.source_id + (s.timed_out ? ' 采集超时，数据过期' : ' 采集异常'))
  }
  if (!['normal', 'memory'].includes(h.storage.level))
    result.push(diskLabels[h.storage.level] ?? '磁盘状态未知')
  return result
}
