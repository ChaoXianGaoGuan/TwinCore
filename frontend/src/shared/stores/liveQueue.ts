import type { Health, Source } from '../health'
import type { Reading } from '../model'

export type Frame = {
  kind: string
  revision: number
  subscribers: Health['subscribers']
  events: {
    type: string
    storage?: Health['storage']
    source?: Source | string
    samples?: Record<string, Reading>
  }[]
}

const MAX_FRAMES = 32
const MAX_CHARS = 1_048_576

// 每个连接独立计数。快照至少要覆盖 minimum，缓存只保留其后连续的可回放增量。
export class LiveQueue {
  private minimum = -1
  private frames: Frame[] = []
  private chars = 0

  discard(revision = -1) {
    this.minimum = Math.max(this.minimum + this.frames.length, revision)
    this.frames = []
    this.chars = 0
  }

  push(frame: Frame, chars: number, waiting: boolean) {
    const latest = this.minimum + this.frames.length
    if (frame.kind === 'resync') {
      this.discard(frame.revision)
      return 'resync'
    }
    if (frame.revision <= latest) return
    if (frame.revision !== latest + 1 || frame.events.some((e) => e.type.endsWith('_changed'))) {
      this.discard(frame.revision)
      return frame.revision === latest + 1 ? 'structure' : 'gap'
    }
    if (!waiting) {
      this.minimum = frame.revision
      return 'apply'
    }
    if (this.frames.length >= MAX_FRAMES || this.chars + chars > MAX_CHARS) {
      this.discard(frame.revision)
      return 'overflow'
    }
    this.frames.push(frame)
    this.chars += chars
  }

  resume(revision: number) {
    if (!Number.isSafeInteger(revision) || revision < 0 || revision < this.minimum) return
    const pending = this.frames.slice(revision - this.minimum)
    this.discard(revision)
    return pending
  }
}
