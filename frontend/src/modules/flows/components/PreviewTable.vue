<script setup lang="ts">
import { computed } from 'vue'
import { Table2 } from 'lucide-vue-next'
import { display } from '../requests'
import { specLabel, unitLabel } from '../../../shared/dataSpec'
import { dateTime } from '../../../shared/format'
import type { DataSpec } from '../../../shared/model'
import type { DatasetDetail, Preview } from '../types'
const props = defineProps<{
  data: Preview
  labels?: Record<string, string>
  manifest?: DatasetDetail['manifest']
}>()
const quality = computed(() => Object.entries(props.data.quality || {}))
function field(col: string) {
  if (!props.manifest) return ''
  if (col === 'timestamp') return '时间 · 秒'
  const spec = props.manifest.field_specs?.[col]
  const role = props.manifest.labels?.includes(col)
    ? '标签'
    : props.manifest.features?.includes(col)
      ? '特征'
      : ''
  return [role, unitLabel(spec?.unit)].filter(Boolean).join(' · ')
}
function preview(value: unknown, column: string) {
  if (typeof value === 'number' && column === 'timestamp') {
    const ms = new Date(value * 1000).getMilliseconds()
    return dateTime(value) + '.' + String(ms).padStart(3, '0')
  }
  if (typeof value === 'number') return String(Number(value.toPrecision(9)))
  if (
    typeof value === 'string' &&
    value.startsWith('arrays/') &&
    value.endsWith('.npy') &&
    value.length > 28
  )
    return value.slice(0, 13) + '…' + value.slice(-10)
  if (
    value &&
    typeof value === 'object' &&
    'dtype' in value &&
    'shape' in value &&
    Array.isArray(value.shape)
  )
    return specLabel(value as DataSpec)
  return display(value)
}
</script>
<template>
  <section v-if="data.columns?.length" class="card">
    <div class="bar">
      <Table2 :size="17" />
      <h2>数据预览</h2>
      <small
        >显示 {{ data.rows.length }} / {{ data.row_count }} 行 · {{ data.columns.length }} 列</small
      >
    </div>
    <div class="scroll frame" v-if="data.rows.length">
      <table class="flow-table">
        <thead>
          <tr>
            <th v-for="col in data.columns" :key="col">
              {{ col }}
              <small
                v-if="field(col)"
                :class="{ label: manifest?.labels?.includes(col) }"
                :title="specLabel(manifest?.field_specs?.[col])"
                >{{ field(col) }}</small
              >
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, i) in data.rows" :key="i">
            <td
              v-for="(cell, j) in row"
              :key="j"
              :class="{ missing: cell == null }"
              :title="display(cell)"
            >
              {{ preview(cell, data.columns[j]) }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else class="empty">没有符合本次条件的数据行。</p>
    <small class="preview-note" v-if="data.rows.length"
      >时间按浏览器本地时区显示，悬停查看原值。CSV 使用 Unix 秒。</small
    >
  </section>
  <section v-if="quality.length" class="card">
    <div class="bar">
      <h2>数据质量</h2>
      <small>按节点统计</small>
    </div>
    <div class="scroll">
      <table class="flow-table">
        <thead>
          <tr>
            <th>节点</th>
            <th>总数</th>
            <th>缺失</th>
            <th>已填充</th>
            <th>无效</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="[id, q] in quality" :key="id">
            <td>{{ labels?.[id] || id }}</td>
            <td>{{ q.total }}</td>
            <td :class="{ flag: q.missing }">{{ q.missing }}</td>
            <td>{{ q.filled }}</td>
            <td :class="{ flag: q.invalid }">{{ q.invalid }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
<style scoped>
.frame {
  max-height: 360px;
}
.preview-note {
  display: block;
  padding: 8px 15px;
  font-size: 12px;
}
.frame th {
  position: sticky;
  top: 0;
  z-index: 1;
}
.frame th small {
  display: block;
  font-size: 12px;
  font-weight: 400;
}
.frame th small.label {
  color: var(--amber);
}
.frame td {
  white-space: nowrap;
  max-width: none;
}
.frame td:first-child,
.frame th:first-child {
  position: sticky;
  left: 0;
}
.frame td:first-child {
  background: #f9fbfc;
}
.frame th:first-child {
  z-index: 2;
}
.flag,
.missing {
  color: var(--amber);
  background: #fff8e9;
}
</style>
