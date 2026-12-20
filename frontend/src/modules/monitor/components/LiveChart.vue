<script setup lang="ts">
import { Maximize2, Pin, X } from 'lucide-vue-next'
import { clock, value } from '../../../shared/format'
import type { Reading } from '../../../shared/model'
import { atTime } from '../monitor'
import Trend from './Trend.vue'

defineProps<{ label: string; now: number; series: Reading[]; loadError: string }>()
const pin = defineModel<boolean>('pin', { required: true })
const expanded = defineModel<boolean>('expanded', { required: true })
const stamp = defineModel<number>('stamp')
const emit = defineEmits<{ close: [] }>()
</script>

<template>
  <section class="card chartbox" :class="{ expanded }">
    <div class="bar">
      <h2>{{ label }} · 最近 15 分钟</h2>
      <button class="text" @click="pin = !pin"><Pin />{{ pin ? '已固定' : '固定' }}</button
      ><button class="text" @click="expanded = !expanded">
        <Maximize2 />{{ expanded ? '还原' : '展开' }}</button
      ><button aria-label="关闭曲线" @click="emit('close')">
        <X />
      </button>
    </div>
    <div class="inset">
      <Trend
        :rows="series"
        :start="now - 900"
        :end="now"
        :label="label"
        :stamp="stamp"
        @locate="stamp = $event"
      />
      <small
        >{{ loadError || '历史记录与本页实时观测' }} · {{ series.length }} 条
        {{ stamp ? clock(stamp) + ' ' + value(atTime(series, stamp)) : '' }}</small
      >
    </div>
  </section>
</template>
