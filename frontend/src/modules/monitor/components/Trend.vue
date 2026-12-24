<script setup lang="ts">
import { timelineAt } from '../../../shared/time.ts'
import { computed } from 'vue'
import type { Reading, NumberDisplay } from '../../../shared/model'
import { clock, dateTime, formatNumber } from '../../../shared/format'
import type { Alarm } from '../../../shared/alarms'
import { blocked, type Gap } from '../monitor'
const props = defineProps<{
  display?: NumberDisplay | null
  rows: Reading[]
  start: number
  end: number
  stamp?: number
  breaks?: Gap[]
  marks?: Alarm[]
  limits?: number[]
  mini?: boolean
  label: string
}>()
const emit = defineEmits<{ locate: [stamp: number] }>()
const x = (s: number) => (1000 * (s - props.start)) / (props.end - props.start)
const diagram = computed(() => {
  const labels = [
    ...new Set(props.rows.flatMap((r) => (typeof r.value === 'string' ? [r.value] : []))),
  ]
  const levels = new Map(labels.map((label, i) => [label, i]))
  const val = (r: Reading) => (typeof r.value === 'string' ? levels.get(r.value)! : Number(r.value))
  const nums = props.rows
    .filter((r) => r.quality === 'good' && r.value !== null)
    .map(val)
    .concat(props.limits ?? [])
  const low = nums.length ? Math.min(...nums) : 0,
    high = nums.length ? Math.max(...nums) : 1
  const y = (v: number) => (high === low ? 60 : 105 - (90 * (v - low)) / (high - low))
  let line = '',
    dots = '',
    gaps = '',
    last = false
  let previous = props.start,
    i = 0
  const breaks = props.breaks ?? []
  for (const r of props.rows) {
    while (i < breaks.length && breaks[i].end <= previous) i++
    if (
      i < breaks.length &&
      (breaks[i].start < timelineAt(r) ||
        (breaks[i].kind === 'source' && breaks[i].start === timelineAt(r)))
    )
      last = false
    previous = timelineAt(r)
    const px = x(timelineAt(r))
    if (r.quality !== 'good' || r.value === null) {
      last = false
      gaps += 'M' + px + ' 106v6'
      continue
    }
    const py = y(val(r))
    line += !last
      ? 'M' + px + ' ' + py
      : typeof r.value === 'number'
        ? 'L' + px + ' ' + py
        : 'H' + px + 'V' + py
    dots += 'M' + px + ' ' + py + 'h.1'
    last = true
  }
  // 坐标轴上下界若舍入为同一个值，保留原值以免掩盖实际波动。
  const hi = labels[high] ?? formatNumber(high, props.display)
  const lo = labels[low] ?? formatNumber(low, props.display)
  const collision = hi === lo && low !== high
  return {
    line,
    dots,
    gaps,
    y,
    high: collision ? String(high) : hi,
    low: collision ? String(low) : lo,
  }
})
function locate(e: MouseEvent) {
  const rect = (e.currentTarget as Element).getBoundingClientRect()
  const t = props.start + ((e.clientX - rect.left) / rect.width) * (props.end - props.start)
  if (blocked(props.breaks ?? [], t)) return emit('locate', t)
  let nearest: Reading | undefined
  for (const row of props.rows)
    if (!nearest || Math.abs(timelineAt(row) - t) < Math.abs(timelineAt(nearest) - t)) nearest = row
  const n = nearest ? timelineAt(nearest) : t
  emit('locate', blocked(props.breaks ?? [], Math.max(n, t), Math.min(n, t)) ? t : n)
}
</script>
<template>
  <div class="trend" :class="{ mini }">
    <div class="plotarea" @click="locate">
      <svg
        viewBox="0 0 1000 120"
        preserveAspectRatio="none"
        role="img"
        :aria-label="label + '趋势'"
      >
        <rect
          v-for="(g, i) in breaks"
          :key="'gap' + i"
          :x="x(g.start)"
          :width="Math.max(1, x(g.end) - x(g.start))"
          height="120"
          :fill="g.kind === 'source' ? '#fbe2d3' : '#e2e9f1'"
        >
          <title>
            {{ g.kind === 'source' ? '来源故障检测区间' : '疑似缺采' }} · {{ dateTime(g.start) }} 至
            {{ dateTime(g.end) }}
          </title>
        </rect>
        <path
          v-if="!mini"
          stroke="#dce7ee"
          stroke-dasharray="4 4"
          d="M0 15H1000M0 60H1000M0 105H1000"
        />
        <path
          v-for="n in limits"
          :key="n"
          :d="'M0 ' + diagram.y(n) + 'H1000'"
          stroke="#dd8026"
          stroke-dasharray="6 4"
        />
        <path :d="diagram.line" stroke="currentColor" stroke-width="2" fill="none" />
        <path
          :d="diagram.dots"
          stroke="currentColor"
          :stroke-width="rows.length < 40 ? 5 : 2"
          stroke-linecap="round"
        />
        <path :d="diagram.gaps" stroke="#da621d" stroke-width="3" />
        <path
          v-if="stamp != null"
          :d="'M' + x(stamp) + ' 0v120'"
          stroke="#406ea0"
          stroke-dasharray="4 3"
        />
      </svg>
      <template v-if="!mini">
        <div v-if="!rows.length" class="no-plot">区间内没有观测记录</div>
        <div v-else-if="!diagram.dots" class="no-plot">区间内没有有效读数</div>
        <template v-else
          ><small class="axis-hi">{{ diagram.high }}</small
          ><small v-if="diagram.low !== diagram.high" class="axis-lo">{{
            diagram.low
          }}</small></template
        >
        <button
          v-for="a in marks"
          :key="a.id"
          class="alarm-dot"
          :style="{ left: x(a.mark_at ?? a.created) / 10 + '%' }"
          :title="dateTime(a.mark_at ?? a.created) + ' ' + a.message"
          @click.stop="emit('locate', a.mark_at ?? a.created)"
        >
          !
        </button>
      </template>
    </div>
    <div class="lineup" v-if="!mini">
      <small>{{ clock(start) }}</small
      ><span class="spacer" /><small>{{ clock((start + end) / 2) }}</small
      ><span class="spacer" /><small>{{ clock(end) }}</small>
    </div>
  </div>
</template>
