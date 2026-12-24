import type { Reading } from './model'
import type { Incident } from './alarms'

// 值的测量时间与异常被发现的时间分开。零秒是合法时间戳。
export const observedAt = (r: Reading) => r.source_at ?? r.collected_at
export const timelineAt = (r: Reading) =>
  r.timeline_at ?? (r.quality && r.quality !== 'good' ? r.collected_at : observedAt(r))
export const replayAt = (event: Incident) =>
  event.sample ? timelineAt(event.sample) : event.created
