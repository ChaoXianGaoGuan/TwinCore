<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { X } from 'lucide-vue-next'
import ExecutionReport from './ExecutionReport.vue'
import type { Run } from '../types'
import { modes, runStates } from '../requests'
defineProps<{ result: Run; labels: Record<string, string> }>()
defineEmits<{ close: []; repeat: [] }>()
const element = ref<HTMLDialogElement>()
onMounted(() => element.value?.showModal())
</script>
<template>
  <dialog
    ref="element"
    class="preview-report"
    aria-label="试运行结果"
    @cancel.prevent="$emit('close')"
  >
    <div class="bar">
      <h2>试运行结果</h2>
      <span class="tag" :data-tone="result.status">{{ runStates[result.status] || '试算' }}</span>
      <small>{{ modes[result.mode] }} · {{ result.row_count }} 行</small>
      <button class="icon-btn" aria-label="关闭试运行结果" @click="$emit('close')"><X /></button>
    </div>
    <div class="scroll">
      <p class="flow-info">本次试算不会保存数据集、写入测点或发起仿真操作。</p>
      <ExecutionReport :run="result" :labels="labels" preview />
    </div>
    <div class="report-foot">
      <button class="btn" @click="$emit('repeat')">调整参数</button>
      <button class="btn primary" @click="$emit('close')">返回画布</button>
    </div>
  </dialog>
</template>
<style scoped>
.preview-report {
  width: min(920px, 96vw);
  max-height: 91dvh;
  padding: 0;
  margin: auto;
  background: white;
  border: none;
  border-radius: 12px;
  box-shadow: 0 15px 55px #16374a33;
  color: var(--ink);
}
.preview-report[open] {
  display: flex;
  flex-direction: column;
}
.preview-report .scroll {
  padding: 12px;
  background: var(--bg);
}
.preview-report .scroll > .flow-info {
  margin-bottom: 12px;
}
.report-foot {
  display: flex;
  justify-content: end;
  gap: 10px;
  padding: 12px 16px;
  border-top: 1px solid var(--line);
}
</style>
