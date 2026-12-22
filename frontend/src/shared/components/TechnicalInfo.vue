<script setup lang="ts">
import { ref } from 'vue'
defineProps<{ fields: Record<string, string | undefined | null>; label?: string }>()
const status = ref('')
async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    status.value = '已复制'
  } catch {
    status.value = '无法访问剪贴板，请选中文字复制'
  }
}
</script>
<template>
  <details class="technical" @toggle="status = ''">
    <summary>{{ label || '技术信息' }}</summary>
    <template v-for="(text, key) in fields" :key="key">
      <div v-if="text != null">
        <small>{{ key }}</small> <code>{{ text }}</code>
        <button type="button" class="text" :aria-label="'复制' + key" @click="copy(text)">
          复制
        </button>
      </div>
    </template>
    <span role="status">{{ status }}</span>
  </details>
</template>
<style scoped>
.technical {
  font-size: 12px;
  min-width: 0;
  color: var(--muted);
  font-weight: 400;
  line-height: 1.8;
  text-align: left;
}
summary {
  cursor: pointer;
}
code {
  user-select: all;
  overflow-wrap: anywhere;
  color: var(--ink);
}
button {
  margin-left: 6px;
  font-size: 12px;
}
</style>
