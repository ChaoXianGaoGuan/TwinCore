<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import NumberDisplayFields from '../../../shared/components/NumberDisplayFields.vue'
import type { NumberDisplay, Reading, Signal, Snapshot } from '../../../shared/model'
import { useTwin } from '../../../shared/stores/useTwin'
import { nodePatch, nodePath } from '../../../shared/api/nodes'

const props = defineProps<{ id: string; signal: Signal; reading?: Reading }>()
const store = useTwin()
const base = shallowRef<Snapshot>()
const draft = ref<NumberDisplay>({ mode: 'auto' })
const error = ref('')

// 只在展开时取快照，实时读数更新预览时保留用户正在编辑的位数。
function open() {
  base.value = store.data!
  draft.value = { ...(props.signal.display ?? { mode: 'auto' }) }
  error.value = ''
}

async function save() {
  if (!base.value || store.busy) return
  try {
    const node = base.value.nodes.find((item) => item.node_id === props.id)
    if (!node) throw Error('当前测点已失效，请重新选择。')
    const changes = nodePatch(base.value, node, { display: draft.value })
    if (changes) await store.mutate(base.value, nodePath(props.id), 'PATCH', changes)
    base.value = undefined
    if (changes) store.tell('显示设置已保存')
  } catch (e) {
    error.value = (e as Error).message
  }
}
</script>

<template>
  <button v-if="!base" class="text" @click="open">显示设置</button>
  <form v-else class="display-settings" aria-label="显示设置" @submit.prevent="save">
    <h3>显示设置</h3>
    <NumberDisplayFields v-model="draft" :raw="reading?.value" :unit="signal.unit" />
    <small v-if="error" role="alert">{{ error }}</small>
    <div class="actions">
      <button type="button" class="btn" :disabled="store.busy" @click="base = undefined">
        取消
      </button>
      <button class="btn primary" :disabled="store.busy">保存显示设置</button>
    </div>
  </form>
</template>

<style scoped>
.display-settings {
  min-height: 0;
  gap: 10px;
}
.display-settings :deep(.fields) {
  display: grid;
  grid-template-columns: 1fr;
  gap: 10px;
}
.display-settings :deep(label) {
  margin: 0;
}
.display-settings :deep(input) {
  width: 100%;
  margin-top: 8px;
  padding: 9px;
  border: 1px solid #c7d7e0;
  border-radius: 6px;
}
.actions {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 8px;
}
</style>
