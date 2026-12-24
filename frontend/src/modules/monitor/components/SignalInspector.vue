<script setup lang="ts">
import MeasurementValue from '../../../shared/components/MeasurementValue.vue'
import { useRouter } from 'vue-router'
import type { Alarm } from '../../../shared/alarms'
import { histories, type Entity, type Reading, type Signal } from '../../../shared/model'
import { dateTime, kinds, qualities } from '../../../shared/format'

import { useHealth } from '../../../shared/stores/useHealth'
const health = useHealth()
defineProps<{
  uncertain: boolean
  current: Entity
  parentName: string
  signal: Signal
  reading?: Reading
  sourceError?: string | null
  alarms?: Alarm[]
}>()
const emit = defineEmits<{ sample: []; curve: []; analyze: [] }>()
const router = useRouter()
</script>

<template>
  <aside class="inspection">
    <div class="bar"><h2>测点检查器</h2></div>
    <section>
      <h2>{{ current.name }}</h2>
      <small>{{ parentName }}</small>
      <div class="metric">
        <MeasurementValue :reading="reading" :signal="signal" expandable />
      </div>
      <div v-if="signal.value_type === 'waveform'" class="hint">波形仅支持目录发现</div>
      <div class="warning" v-if="sourceError">
        {{ sourceError }}
      </div>
      <div v-if="uncertain && signal.value_type !== 'waveform'" class="warning">
        告警未知，等待有效判定
      </div>
      <div v-for="a in alarms" :key="a.id" class="warning">
        {{ a.message }} · {{ a.acknowledged ? '已确认' : '待确认' }}
      </div>
    </section>
    <section>
      <dl>
        <dt>数据类型</dt>
        <dd>{{ kinds[signal.value_type] }}</dd>
        <dt>采样来源</dt>
        <dd>{{ signal.source_id === 'manual' ? '手工录入' : signal.source_id }}</dd>
        <dt>数据质量</dt>
        <dd>{{ reading ? qualities[reading.quality] : '—' }}</dd>
        <dt>测量时间</dt>
        <dd>{{ reading?.source_at == null ? '—' : dateTime(reading.source_at) }}</dd>
        <dt>采集时间</dt>
        <dd>{{ reading ? dateTime(reading.collected_at) : '—' }}</dd>
        <dt>历史保存</dt>
        <dd>{{ histories[signal.history.mode] }}</dd>
        <template v-if="health.historyFailed && signal.history.mode !== 'disabled'">
          <dt>保存服务</dt>
          <dd>异常，历史可能缺失</dd>
        </template>
      </dl>
      <button
        v-if="signal.source_id === 'manual' && signal.value_type !== 'waveform'"
        class="btn primary"
        @click="emit('sample')"
      >
        录入观测值
      </button>
      <button class="btn" @click="emit('curve')">查看实时曲线</button>
      <button v-if="signal.value_type !== 'waveform'" class="btn" @click="emit('analyze')">
        分析当前测点
      </button>
      <button
        class="text"
        @click="router.push({ name: 'instances', query: { id: current.node_id } })"
      >
        查看实例
      </button>
      <button
        class="text"
        @click="router.push({ name: 'rules', query: { node: current.node_id } })"
      >
        告警规则
      </button>
      <button
        class="text"
        @click="router.push({ name: 'alerts', query: { node: current.node_id } })"
      >
        告警记录
      </button>
    </section>
  </aside>
</template>
