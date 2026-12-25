<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { NumberDisplay } from '../model'
import { formatNumber } from '../format'

const props = defineProps<{ raw?: unknown; unit: string }>()
const display = defineModel<NumberDisplay>({ required: true })
const displayMode = ref<NumberDisplay['mode']>(display.value?.mode ?? 'auto')
const digits = ref(display.value?.digits ?? 3)
watch(displayMode, (mode) => {
  if (mode !== 'fixed' && digits.value === 0) digits.value = 1
})
watch([displayMode, digits], ([mode, digits]) => {
  display.value = mode === 'auto' ? { mode } : { mode, digits }
})
const previewNumber = computed(() => {
  const raw = props.raw
  if (
    displayMode.value !== 'auto' &&
    (!Number.isInteger(digits.value) ||
      digits.value > 15 ||
      digits.value < (displayMode.value === 'fixed' ? 0 : 1))
  )
    return '请检查位数'
  if (typeof raw === 'number') return formatNumber(raw, display.value)
  return '示例 ' + formatNumber(99.28374619, display.value)
})
</script>
<template>
  <div class="fields">
    <label
      >显示方式<select v-model="displayMode">
        <option value="auto">自动</option>
        <option value="fixed">固定小数位</option>
        <option value="significant">有效数字</option>
        <option value="scientific">科学计数法</option>
      </select></label
    >
    <label v-if="displayMode !== 'auto'"
      >{{ displayMode === 'fixed' ? '小数位数' : '有效数字位数' }}
      <input
        v-model.number="digits"
        type="number"
        required
        :min="displayMode === 'fixed' ? 0 : 1"
        max="15"
        step="1"
      />
    </label>
  </div>
  <small>显示预览　{{ previewNumber }} {{ unit }} · 仅影响显示</small>
</template>
