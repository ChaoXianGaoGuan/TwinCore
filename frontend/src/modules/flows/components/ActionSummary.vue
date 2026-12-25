<script setup lang="ts">
import { computed } from 'vue'
import { ArrowUpRight } from 'lucide-vue-next'
import { dateTime } from '../../../shared/format'
import { display } from '../requests'
import type { Operation } from '../types'
const props = defineProps<{ op: Operation }>()
const verification = computed(() => props.op.result?.verification)
// 回读相符只说明参数一致。复测无效或状态未知时，不能据此把整次操作标为成功。
const verified = computed(
  () => props.op.status === 'applied' && verification.value?.valid !== false,
)
const fields = computed(() => {
  const cells: { key: string; label: string; value: unknown }[] = []
  for (const [key, val] of Object.entries(props.op.parameters ?? {})) {
    const name = key === 'power_scale' ? '功率倍率' : key
    cells.push({ key: 'request.' + key, label: '建议 · ' + name, value: val })
  }
  for (const [key, val] of Object.entries(props.op.result?.readback ?? {})) {
    const name = key === 'power_scale' ? '功率倍率' : key
    cells.push({ key: 'actual.' + key, label: '回读 · ' + name, value: val })
  }
  for (const [key, val] of Object.entries(verification.value || {})) {
    if (['capture_id', 'valid', 'readback_matches', 'virtual_time_s'].includes(key)) continue
    const name = key === 'pd_before' ? '操作前 PD' : key === 'pd_after' ? '复测 PD' : key
    cells.push({ key: 'verification.' + key, label: name, value: val })
  }
  return cells
})
function short(v: unknown) {
  if (typeof v === 'number') return String(Number(v.toPrecision(7)))
  if (typeof v === 'object' && v && 'shape' in v && Array.isArray(v.shape))
    return '数组 [' + v.shape.join(' × ') + ']'
  const text = display(v)
  return text.length > 120 ? text.slice(0, 117) + '…' : text
}
</script>
<template>
  <div class="stack">
    <div class="values">
      <div v-for="cell in fields" :key="cell.key">
        <small>{{ cell.label }}</small>
        <b :title="typeof cell.value === 'number' ? String(cell.value) : undefined">{{
          short(cell.value)
        }}</b>
      </div>
    </div>
    <div class="flow-line">
      <small v-if="op.status === 'pending' && op.expires_at"
        >确认截止 {{ dateTime(op.expires_at) }}</small
      >
      <span
        class="tag"
        v-if="typeof verification?.readback_matches === 'boolean'"
        :data-tone="verification.readback_matches ? (verified ? 'ok' : 'warn') : 'failed'"
      >
        {{ verification.readback_matches ? '回读一致' : '回读不一致' }}
      </span>
      <span
        class="tag"
        v-if="typeof verification?.valid === 'boolean'"
        :data-tone="verification.valid ? 'ok' : 'failed'"
      >
        {{ verification.valid ? '复测有效' : '复测无效' }}
      </span>
      <small v-if="verification?.valid === false">无法根据本次复测判断操作效果。</small>
      <span class="spacer" />
      <RouterLink
        v-if="op.context?.capture_id"
        :to="{
          name: 'experiments',
          query: { session: op.context.session_id, capture: op.context.capture_id },
        }"
      >
        输入批次 <ArrowUpRight />
      </RouterLink>
      <RouterLink
        v-if="verification?.capture_id"
        :to="{
          name: 'experiments',
          query: { session: op.context?.session_id, capture: verification.capture_id },
        }"
      >
        查看复测批次 <ArrowUpRight />
      </RouterLink>
    </div>
    <details>
      <summary>完整参数与执行回执</summary>
      <pre>{{ JSON.stringify({ parameters: op.parameters, result: op.result }, null, 2) }}</pre>
    </details>
  </div>
</template>
<style scoped>
.values {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(148px, 100%), 1fr));
  gap: 10px;
}
.values > div {
  min-width: 0;
  background: var(--faint);
  border-radius: 7px;
  padding: 8px 12px;
}
.values b {
  display: block;
  color: var(--navy);
  font-size: 17px;
  font-variant-numeric: tabular-nums;
}
.flow-line,
summary {
  font-size: 13px;
}
</style>
