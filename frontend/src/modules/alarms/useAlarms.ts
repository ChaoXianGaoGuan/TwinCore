import { ref, shallowRef, watch } from 'vue'
import type { Incident } from './alerts'
import { defineStore } from 'pinia'
import { useTwin } from '../../shared/stores/useTwin'
import { request } from '../../shared/api/api'
import type { Alarm, Page } from '../monitor/monitor'
export const useAlarms = defineStore('alarms', () => {
  const twin = useTwin()
  const active = shallowRef<Alarm[]>([]),
    alarmError = ref('')
  let generation = 0
  watch(
    [() => twin.data, () => twin.alarmVersion],
    async () => {
      const g = ++generation
      if (!twin.data) return
      try {
        const res = await request<Page<Alarm>>('alerts/active')
        if (g === generation) {
          active.value = res.items
          alarmError.value = ''
        }
      } catch {
        if (g === generation) alarmError.value = '活动告警读取失败，请刷新重试'
      }
    },
    { immediate: true },
  )
  const replay = shallowRef<Incident>()
  const origin = ref('')
  const pages = ref<string[]>([])
  return { active, alarmError, replay, origin, pages }
})
