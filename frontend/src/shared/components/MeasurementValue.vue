<script setup lang="ts">
import { computed, defineAsyncComponent, ref } from 'vue'
import { value } from '../format'
import { valueUnit } from '../dataSpec'
import type { Reading, Signal } from '../model'
import TechnicalInfo from './TechnicalInfo.vue'
const ArrayPreview = defineAsyncComponent(() => import('./ArrayPreview.vue'))
const expanded = ref(false)
const props = defineProps<{
  reading?: Pick<Reading, 'value'> | null
  signal?: Signal
  expandable?: boolean
  exact?: boolean
}>()
const raw = computed(() => props.reading?.value)
const formatted = computed(() =>
  props.exact && typeof raw.value === 'number'
    ? String(raw.value)
    : value(props.reading ?? undefined, props.signal?.display),
)
</script>
<template>
  <span
    class="measurement"
    :class="{
      long: formatted.length + (signal?.unit.length ?? 0) > 13,
      numeric: typeof raw === 'number',
    }"
    :title="raw == null ? undefined : typeof raw === 'object' ? raw.resource_id : String(raw)"
  >
    {{ formatted
    }}<span class="unit" v-if="raw != null && valueUnit(signal?.unit)"
      > {{ valueUnit(signal?.unit) }}</span
    >
  </span>
  <details
    v-if="expandable && raw && typeof raw === 'object'"
    class="source-array"
    @toggle="expanded = ($event.target as HTMLDetailsElement).open"
  >
    <summary>查看原始数组</summary>
    <ArrayPreview v-if="expanded" :resource="raw" :spec="signal?.data_spec" />
  </details>
  <TechnicalInfo
    v-else-if="expandable && raw != null"
    label="查看原始值"
    :fields="{ 原始值: String(raw) }"
  />
</template>
<style scoped>
.measurement {
  overflow-wrap: anywhere;
  font-variant-numeric: tabular-nums;
}
.measurement.numeric {
  display: inline-block;
  vertical-align: middle;
  white-space: nowrap;
  max-width: 100%;
  overflow-x: auto;
  overflow-wrap: normal;
}
.unit {
  font-size: 0.8em;
  font-weight: 400;
}
.source-array {
  width: 100%;
  min-width: 0;
  font-size: 13px;
  color: var(--ink);
}
.source-array summary {
  cursor: pointer;
  color: var(--teal);
  font-weight: 500;
  margin: 6px 0;
}
.long.numeric {
  font-size: min(1em, 14px);
}
</style>
