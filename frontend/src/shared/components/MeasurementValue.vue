<script setup lang="ts">
import { computed } from 'vue'
import { value } from '../format'
import type { Reading, Signal } from '../model'
import TechnicalInfo from './TechnicalInfo.vue'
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
    :title="raw == null ? undefined : String(raw)"
  >
    {{ formatted }}<span class="unit" v-if="raw != null && signal?.unit"> {{ signal.unit }}</span>
  </span>
  <TechnicalInfo
    v-if="expandable && raw != null"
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
.long.numeric {
  font-size: min(1em, 14px);
}
</style>
