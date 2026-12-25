<script setup lang="ts">
import { observedAt } from '../../../shared/time.ts'
import MeasurementValue from '../../../shared/components/MeasurementValue.vue'
import { histories, type Signal, type Reading } from '../../../shared/model'
import { kinds, qualities } from '../../../shared/format'
import { isScalar, origins } from '../../../shared/dataSpec'

import { useHealth } from '../../../shared/stores/useHealth'
const health = useHealth()
defineProps<{ signal: Signal; reading?: Reading }>()
const emit = defineEmits<{ sample: [] }>()
</script>

<template>
  <section class="card">
    <div class="bar">
      <h2>测点快照</h2>
      <small
        >{{ kinds[signal.value_type] }} ·
        {{ signal.origin ? origins[signal.origin] : signal.source_id }} ·
        {{ histories[signal.history.mode]
        }}{{
          signal.history.mode === 'interval' ? ' ' + signal.history.interval_seconds + ' 秒' : ''
        }}</small
      >
      <button
        v-if="signal.source_id === 'manual' && isScalar(signal)"
        class="btn primary"
        @click="emit('sample')"
      >
        录入观测值
      </button>
    </div>
    <p v-if="health.sourceState(signal.source_id)" class="warning">
      {{ health.sourceState(signal.source_id) }}
    </p>
    <div class="sample" v-if="reading">
      <MeasurementValue :reading="reading" :signal="signal" expandable />　<small
        >{{ qualities[reading.quality] ?? reading.quality }} ·
        {{ new Date(observedAt(reading) * 1000).toLocaleString() }}</small
      >
      <RouterLink
        v-if="reading.capture_id"
        :to="{ name: 'experiments', query: { capture: reading.capture_id } }"
      >
        查看采集批次
      </RouterLink>
    </div>
    <p class="empty" v-else>尚未采样</p>
  </section>
</template>
