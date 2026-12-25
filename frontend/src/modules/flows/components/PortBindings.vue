<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronUp, ChevronDown, Unlink, ArrowRight } from 'lucide-vue-next'
import { specLabel, defaultSpec } from '../../../shared/dataSpec'
import { useTwin } from '../../../shared/stores/useTwin'
import type { Algorithm, FlowNode, Link, Validation } from '../types'
import {
  columns,
  inputNames,
  flexible,
  labelOf,
  linkKey,
  mayLink,
  modelOf,
  NEW_PORT,
  outputNames,
  renamePort,
} from '../graph'

const props = defineProps<{
  n: FlowNode
  nodes: FlowNode[]
  models: Algorithm[]
  validation?: Validation
}>()
const emit = defineEmits<{
  connect: [id: string, port: string, link?: Link]
  select: [id: string]
}>()
const twin = useTwin()
const note = ref('')
const inputs = computed(() => inputNames(props.n, props.models))
const expected = computed(() => modelOf(props.n, props.models)?.inputs)
const outputs = computed(
  () => props.validation?.ports[props.n.id] || modelOf(props.n, props.models)?.outputs,
)
const choices = computed(() =>
  props.nodes
    .filter(
      (node) =>
        mayLink(props.nodes, node.id, props.n.id) &&
        (node.params.role !== 'label' || props.n.op === 'dataset'),
    )
    .flatMap((node) => {
      const s =
        node.op === 'signal' && typeof node.params.node_id === 'string'
          ? twin.data!.signals[node.params.node_id]
          : null
      return outputNames(node, props.models).map((port) => {
        const spec =
          props.validation?.ports[node.id]?.[port] ??
          modelOf(node, props.models)?.outputs[port] ??
          (s ? defaultSpec(s) : undefined)
        return {
          key: linkKey({ node: node.id, port }),
          link: { node: node.id, port },
          title: [labelOf(node), node.op === 'model' ? port : '', specLabel(spec)]
            .filter(Boolean)
            .join(' · '),
        }
      })
    }),
)
const byKey = computed(() => new Map(choices.value.map((choice) => [choice.key, choice])))
const expanded = ref('')
// 宽表只为当前操作的下拉框装载完整列表。保留原生控件、当前值和键盘操作。
function options(port: string) {
  if (inputs.value.length * choices.value.length <= 1024 || expanded.value === port)
    return choices.value
  const selected = byKey.value.get(linkKey(props.n.inputs[port]))
  return selected ? [selected] : []
}
function set(port: string, event: Event) {
  const select = event.target as HTMLSelectElement
  emit('connect', props.n.id, port, byKey.value.get(select.value)?.link)
  select.value = linkKey(props.n.inputs[port])
}
function rename(port: string, event: Event) {
  const input = event.target as HTMLInputElement
  note.value = ''
  try {
    renamePort(props.n, port, input.value.trim())
  } catch (e) {
    note.value = (e as Error).message
    input.value = port
  }
}
function shift(port: string, offset: number) {
  const list = columns(props.n)
  const i = list.indexOf(port)
  if (i < 0 || i + offset < 0 || i + offset >= list.length) return
  list.splice(i, 1)
  list.splice(i + offset, 0, port)
  props.n.params.columns = list
}
</script>
<template>
  <div v-if="inputs.length" class="stack bindings">
    <h3>{{ n.op === 'dataset' ? '数据列' : n.op === 'formula' ? '变量绑定' : '输入连接' }}</h3>
    <p v-if="note" class="flow-info flow-error" role="alert">{{ note }}</p>
    <div v-for="(port, i) in inputs" :key="port" class="stack pin-setting">
      <div v-if="port !== NEW_PORT" class="flow-line">
        <input
          v-if="n.inputs[port] && flexible(n) && !(n.op === 'action' && port === 'allow')"
          class="flow-field"
          :value="port"
          :aria-label="'重命名 ' + port"
          maxlength="64"
          @change="rename(port, $event)"
        />
        <strong v-else
          >{{ port }}{{ n.op === 'action' && port === 'allow' ? ' · 执行许可' : '' }}</strong
        >
        <template v-if="n.op === 'dataset' && n.inputs[port]">
          <button
            class="icon-btn"
            :aria-label="'上移 ' + port"
            :disabled="i === 0"
            @click="shift(port, -1)"
          >
            <ChevronUp />
          </button>
          <button
            class="icon-btn"
            :aria-label="'下移 ' + port"
            :disabled="i >= inputs.length - 2"
            @click="shift(port, 1)"
          >
            <ChevronDown />
          </button>
        </template>
        <button
          v-if="n.inputs[port]"
          class="icon-btn remove"
          :aria-label="'断开 ' + port"
          title="断开连接"
          @click="emit('connect', n.id, port)"
        >
          <Unlink />
        </button>
      </div>
      <small v-if="expected?.[port]">{{ specLabel(expected[port]) }}</small>
      <select
        :value="linkKey(n.inputs[port])"
        :aria-label="'连接 ' + port"
        @focus="expanded = port"
        @pointerdown="expanded = port"
        @blur="expanded = ''"
        @change="set(port, $event)"
      >
        <option value="">{{ port === NEW_PORT ? '＋ 选择上游添加一项' : '选择上游输出' }}</option>
        <option
          v-if="n.inputs[port] && !byKey.has(linkKey(n.inputs[port]))"
          :value="linkKey(n.inputs[port])"
          disabled
        >
          失效 · {{ linkKey(n.inputs[port]) }}
        </option>
        <option v-for="c in options(port)" :key="c.key" :value="c.key">{{ c.title }}</option>
      </select>
      <button v-if="n.inputs[port]" class="text" @click="emit('select', n.inputs[port].node)">
        {{ linkKey(n.inputs[port]) }}<ArrowRight />
      </button>
    </div>
    <small v-if="flexible(n)">可修改已连接的端口名，使用英文字母开头。</small>
  </div>
  <div class="stack" v-if="outputs && Object.keys(outputs).length">
    <h3>输出端口</h3>
    <div v-for="(spec, id) in outputs" :key="id">
      <code>{{ id }}</code
      ><br /><small>{{ specLabel(spec) }} {{ spec.semantic || '' }}</small>
    </div>
  </div>
</template>
<style scoped>
.bindings {
  overflow-wrap: anywhere;
}
.pin-setting {
  padding: 8px;
  border: 1px solid var(--line);
  border-radius: 7px;
  gap: 6px;
}
.pin-setting .flow-line {
  gap: 3px;
}
.pin-setting .flow-field {
  min-width: 65px;
  padding: 5px 7px;
}
.pin-setting .icon-btn {
  width: 23px;
  height: 23px;
}
.pin-setting .text {
  font:
    12px/1.5 Consolas,
    monospace;
  text-align: left;
  justify-self: start;
  overflow-wrap: anywhere;
}
.pin-setting .flow-line strong {
  flex: 1;
}
</style>
