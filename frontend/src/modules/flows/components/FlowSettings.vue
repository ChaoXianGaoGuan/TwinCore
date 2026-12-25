<script setup lang="ts">
import { computed, ref } from 'vue'
import Panel from '../../../shared/components/Panel.vue'
import { useTwin } from '../../../shared/stores/useTwin'
import { clone, portKey } from '../graph'
import type { Pipeline, Trigger } from '../types'

const props = defineProps<{ pipe: Pipeline }>()
const emit = defineEmits<{
  close: []
  apply: [data: Pick<Pipeline, 'name' | 'description' | 'trigger' | 'id'>]
}>()
const draft = ref(clone(props.pipe))
const t = computed(() => draft.value.trigger)
const dataset = props.pipe.nodes.some((n) => n.op === 'dataset')
const twin = useTwin()
const error = ref('')
const sources = [...new Set(Object.values(twin.data!.signals).map((s) => s.source_id))]
const captures = [
  ...new Set(
    props.pipe.nodes
      .map((n) => n.params.capture_kind)
      .filter((kind) => typeof kind === 'string' && kind.trim()),
  ),
]
function save() {
  const { id, name, description } = draft.value
  if (!name.trim()) {
    error.value = '请填写流程名称。'
    return
  }
  if (!portKey.test(id)) {
    error.value = '流程 ID 需以英文字母开头，限字母、数字、下划线及短横线。'
    return
  }
  const input = t.value
  const trigger: Trigger = { kind: input.kind }
  if (input.kind === 'capture') {
    if (!portKey.test(input.source_id || '') || !input.capture_kind?.trim()) {
      error.value = '请填写有效的来源 ID 和批次类型。'
      return
    }
    Object.assign(trigger, { source_id: input.source_id, capture_kind: input.capture_kind })
  }
  if (input.kind === 'interval') trigger.seconds = input.seconds
  emit('apply', { id, name: name.trim(), description, trigger })
}
</script>
<template>
  <Panel title="流程设置" action="应用设置" :error="error" @close="emit('close')" @submit="save">
    <label>流程名称<input required v-model="draft.name" maxlength="120" /></label>
    <label
      >流程 ID<input required v-model.trim="draft.id" maxlength="64" :disabled="draft.version > 0"
    /></label>
    <label
      >用途说明<textarea
        v-model="draft.description"
        maxlength="2000"
        placeholder="可填写输入要求、运行建议或输出用途"
      />
    </label>
    <h3>触发方式</h3>
    <label
      >运行条件<select v-model="t.kind">
        <option value="manual">仅手动运行</option>
        <option value="interval" :disabled="dataset">定时触发</option>
        <option value="capture" :disabled="dataset">批次采集后触发</option>
      </select></label
    >
    <label v-if="t.kind === 'interval'"
      >运行间隔（秒）
      <input type="number" v-model.number="t.seconds" required min="1" max="86400" step="any" />
    </label>
    <template v-if="t.kind === 'capture'">
      <label
        >采集来源 ID<input
          v-model.trim="t.source_id"
          list="flow-triggers"
          placeholder="如 optics"
          required
          maxlength="64"
      /></label>
      <datalist id="flow-triggers">
        <option v-for="source in sources" :key="source" :value="source" />
      </datalist>
      <label
        >批次类型<input
          v-model.trim="t.capture_kind"
          list="flow-kinds"
          placeholder="如 fast_loop"
          required
          maxlength="120"
      /></label>
      <datalist id="flow-kinds">
        <option v-for="kind in captures" :key="kind" :value="kind" />
      </datalist>
    </template>
    <p class="flow-info">
      {{ dataset ? '训练数据集必须手动运行。' : '发布后调度处于暂停状态，需要在画布中显式启用。' }}
    </p>
  </Panel>
</template>
