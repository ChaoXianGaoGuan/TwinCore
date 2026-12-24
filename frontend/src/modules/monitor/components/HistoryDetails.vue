<script setup lang="ts">
import { timelineAt } from '../../../shared/time.ts'
import MeasurementValue from '../../../shared/components/MeasurementValue.vue'
import { ref, watch, shallowRef } from 'vue'
import { request } from '../../../shared/api/api'
import { dateTime, qualities } from '../../../shared/format'
import type { Reading, Signal } from '../../../shared/model'

const props = defineProps<{
  id: string
  name: string
  signal?: Signal
  start: number
  end: number
}>()
defineEmits<{ locate: [time: number] }>()
type Page = { items: Reading[]; next_cursor: string | null }
const page = shallowRef<Page>(),
  cursors = ref<(string | null)[]>([null]),
  error = ref('')
watch(
  () => [props.id, props.start, props.end],
  () => {
    cursors.value = [null]
  },
)
watch(
  cursors,
  async (stack, _, cleanup) => {
    const controller = new AbortController()
    cleanup(() => controller.abort())
    error.value = ''
    page.value = undefined
    try {
      const result = await request<Page>(
        'history/records',
        'POST',
        { node_id: props.id, start: props.start, end: props.end, cursor: stack.at(-1) },
        controller.signal,
      )
      if (!controller.signal.aborted) page.value = result
    } catch (e) {
      if (!controller.signal.aborted) error.value = (e as Error).message
    }
  },
  { immediate: true },
)
</script>
<template>
  <section class="card">
    <div class="bar">
      <h2>{{ name }} · 观测明细</h2>
      <small>时间轴倒序 · 第 {{ cursors.length }} 页</small>
    </div>
    <div class="lineup inset">
      <button class="btn" @click="cursors = [null]">刷新首页</button>
      <button class="btn" :disabled="cursors.length === 1" @click="cursors = cursors.slice(0, -1)">
        上一页
      </button>
      <button
        class="btn"
        :disabled="!page?.next_cursor"
        @click="cursors = [...cursors, page!.next_cursor]"
      >
        下一页
      </button>
      <small>点击时间定位曲线，异常按采集时间定位</small>
    </div>
    <p v-if="error" class="warning">{{ error }}</p>
    <p v-else-if="!page || !page.items.length" class="empty">
      {{ page ? '区间内没有已保存记录' : '读取中…' }}
    </p>
    <div v-else class="scroll">
      <table>
        <thead>
          <tr>
            <th>时间轴</th>
            <th>测量时间</th>
            <th>采集时间</th>
            <th>读数</th>
            <th>质量</th>
            <th>来源</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, i) in page.items" :key="i">
            <td>
              <button class="text" @click="$emit('locate', timelineAt(r))">
                {{ dateTime(timelineAt(r)) }}.{{
                  String(new Date(timelineAt(r) * 1000).getMilliseconds()).padStart(3, '0')
                }}
              </button>
            </td>
            <td>{{ r.source_at == null ? '—' : dateTime(r.source_at) }}</td>
            <td>{{ dateTime(r.collected_at) }}</td>
            <td><MeasurementValue :reading="r" :signal="signal" expandable /></td>
            <td>{{ qualities[r.quality] }}{{ r.late ? ' · 迟到' : '' }}</td>
            <td>{{ r.source_id }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
