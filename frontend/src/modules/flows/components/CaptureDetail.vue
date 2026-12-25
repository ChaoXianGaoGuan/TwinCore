<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useTwin } from '../../../shared/stores/useTwin'
import { observedAt } from '../../../shared/time'
import { dateTime, qualities, value } from '../../../shared/format'
import { origins, specLabel, valueUnit } from '../../../shared/dataSpec'
import type { ArrayResource } from '../../../shared/model'
import ArrayPreview from '../../../shared/components/ArrayPreview.vue'
import TechnicalInfo from '../../../shared/components/TechnicalInfo.vue'
import type { Capture } from '../types'
const props = defineProps<{ capture: Capture }>()
const twin = useTwin()
const chosen = ref('')
const items = computed(() =>
  Object.entries(props.capture.samples).map(([id, sample]) => ({
    id,
    sample,
    signal: props.capture.signals[id],
    resource:
      sample.value && typeof sample.value === 'object'
        ? (sample.value as ArrayResource)
        : undefined,
  })),
)
const arrays = computed(() => items.value.filter((s) => s.resource))
const current = computed(() => items.value.find((s) => s.id === chosen.value))
function first() {
  const firstImage = arrays.value.find((s) => s.signal.data_spec?.semantic === 'image')
  chosen.value = (firstImage ?? arrays.value[0] ?? items.value[0])?.id || ''
}
watch(
  () => props.capture.capture_id,
  () => {
    if (!items.value.find((s) => s.id === chosen.value)) first()
  },
  { immediate: true },
)
</script>
<template>
  <section class="card">
    <div class="bar">
      <h2>{{ capture.kind }}</h2>
      <small
        >{{ capture.sample_count }} 条观测 · {{ dateTime(capture.started_at) }} ·
        {{ Math.round((capture.ended_at - capture.started_at) * 1000) }} ms</small
      >
    </div>
    <div class="section-pad stack">
      <TechnicalInfo
        label="批次标识"
        :fields="{
          采集批次: capture.capture_id,
          实验会话: capture.session_id,
          采集来源: capture.source_id,
        }"
      />
      <details v-if="Object.keys(capture.context || {}).length">
        <summary>采集上下文</summary>
        <pre>{{ JSON.stringify(capture.context, null, 2) }}</pre>
      </details>
      <div class="flow-line" v-if="arrays.length">
        <button
          v-for="a in arrays"
          :key="a.id"
          @click="chosen = a.id"
          class="array-choice"
          :aria-pressed="chosen === a.id"
        >
          {{ a.signal.name }}
        </button>
      </div>
      <div class="reading" v-if="current">
        <div class="flow-line">
          <strong>{{ current.signal.name }}</strong>
          <span
            class="tag"
            :data-tone="current.signal.origin === 'truth' ? 'warn' : ''"
            v-if="current.signal.origin"
            >{{ origins[current.signal.origin] }}</span
          >
          <span class="spacer" />
          <RouterLink
            v-if="twin.index!.nodes.has(chosen)"
            :to="{ name: 'instances', query: { id: chosen } }"
            >查看实例</RouterLink
          >
        </div>
        <small
          >{{ specLabel(current.signal.data_spec) }} · {{ dateTime(observedAt(current.sample)) }} ·
          {{ qualities[current.sample.quality] }}</small
        >
        <ArrayPreview
          v-if="current.resource"
          :resource="current.resource"
          :spec="current.signal.data_spec"
        />
        <p v-else>{{ value(current.sample) }} {{ valueUnit(current.signal.data_spec?.unit) }}</p>
        <TechnicalInfo
          :fields="{
            测点: chosen,
            观测: current.sample.observation_id,
            资源: current.resource?.resource_id,
          }"
        />
      </div>
    </div>
    <div class="scroll">
      <table class="flow-table">
        <thead>
          <tr>
            <th>测点</th>
            <th>观测值</th>
            <th>来源</th>
            <th>质量</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="s in items" :key="s.id" :class="{ chosen: s.id === chosen }">
            <td>
              <button class="text" @click="chosen = s.id">{{ s.signal.name }}</button>
            </td>
            <td>{{ value(s.sample) }} {{ valueUnit(s.signal.data_spec?.unit) }}</td>
            <td>
              <span v-if="s.signal.origin" :class="{ truth: s.signal.origin === 'truth' }">{{
                origins[s.signal.origin]
              }}</span>
            </td>
            <td>{{ qualities[s.sample.quality] }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
<style scoped>
.array-choice {
  padding: 6px 10px;
  border: 1px solid var(--line);
  border-radius: 6px;
  font-size: 13px;
}
.array-choice[aria-pressed='true'] {
  background: var(--soft);
  border-color: #9bd2c9;
  color: var(--teal);
  font-weight: 600;
}
.reading {
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: var(--faint);
  display: grid;
  gap: 8px;
  min-width: 0;
}
.reading > :deep(.array-preview) {
  max-width: 480px;
  justify-self: center;
}
.truth {
  color: var(--amber);
}
</style>
