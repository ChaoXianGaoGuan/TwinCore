import { defineStore } from 'pinia'
import { computed, shallowRef } from 'vue'
import { alarmUnknown, warnings, type Health, type Source } from '../health'

export const useHealth = defineStore('health', () => {
  // 手工录入与流程回写都是内部事件，没有外部采集器上报心跳。
  const external = (id:string) => id!=='manual' && id!=='pipeline'
  const status = shallowRef<Health>()
  const expected = shallowRef<string[]>([])
  // 后端重启会丢弃运行时心跳，不能把从库中恢复的旧值当成本次采集。
  const waiting = computed(() => expected.value.filter(id => !status.value?.sources[id]))
  const issues = computed(() => status.value ? warnings(status.value) : [])
  const historyFailed = computed(() => status.value?.subscribers.history?.healthy === false)
  const uncertain = (id: string) => alarmUnknown(status.value?.subscribers.alerts, id)
  const sourceState = (id: string) => {
    if (!external(id)) return ''
    const source = status.value?.sources[id]
    if (!source) return '等待来源报告'
    return source.timed_out ? '数据过期' : source.error ? '采集异常' : ''
  }
  function apply(snapshot: Health, sources: string[]) {
    expected.value = [...new Set(sources.filter(external))]
    status.value = snapshot
  }
  function update(subscribers: Health['subscribers'], events: {type: string; source?: Source | string; storage?: Health['storage']}[]) {
    if (!status.value) return
    const next = { ...status.value, subscribers }
    for (const event of events) {
      if (event.storage) next.storage = event.storage
      if (event.type === 'source_report' && event.source && typeof event.source !== 'string') next.sources = { ...next.sources, [event.source.source_id]: event.source }
    }
    status.value = next
  }
  return { status, issues, waiting, historyFailed, uncertain, sourceState, apply, update }
})
