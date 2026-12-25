<script setup lang="ts">
import { computed, ref } from 'vue'
import { Plus } from 'lucide-vue-next'
import NodePanel from '../../../shared/components/NodePanel.vue'
import { defaultSpec, origins, specLabel } from '../../../shared/dataSpec'
import type { DataSpec } from '../../../shared/model'
import { useTwin } from '../../../shared/stores/useTwin'
import type { FlowNode } from '../types'
import { operations } from '../graph'

const props = defineProps<{ n: FlowNode; inbound?: DataSpec }>()
const twin = useTwin()
const creating = ref(false)
const p = computed(() => props.n.params)
const op = computed(() => props.n.op)
const methods = { mean: '平均值', min: '最小值', max: '最大值' }
const s = computed(() => twin.data!.signals[p.value.node_id || ''])
const signals = computed(() =>
  Object.entries(twin.data!.signals).filter(
    ([, signal]) =>
      signal.value_type !== 'waveform' &&
      (op.value === 'signal' || (signal.source_id === 'pipeline' && signal.origin !== 'truth')),
  ),
)
const hasType = computed(() =>
  [...twin.index!.types.values()].some((t) => t.capabilities.timeseries_signal !== 'disabled'),
)

function bindSignal(id: string) {
  creating.value = false
  const node = props.n,
    config = twin.data!.signals[id]
  const previous = twin.index!.shortLabel(p.value.node_id || '')
  if (!node.name || node.name === operations[node.op] || node.name === previous)
    node.name = twin.index!.shortLabel(id) || operations[node.op]
  p.value.node_id = id
  if (config && node.op === 'signal') {
    if (config.origin === 'truth') p.value.role = 'label'
    if (config.value_type !== 'number') p.value.aggregation = 'last'
  }
}

function setMaxAge(e: Event) {
  const input = e.target as HTMLInputElement
  if (!input.value) delete p.value.max_age_s
  else p.value.max_age_s = input.valueAsNumber
}
function setKind(e: Event) {
  const value = (e.target as HTMLInputElement).value.trim()
  if (value) p.value.capture_kind = value
  else delete p.value.capture_kind
}
function configureSource(independent: boolean) {
  p.value.independent = independent
  if (independent) {
    delete p.value.capture_kind
    delete p.value.same_capture
    p.value.max_age_s ??= 5
  }
}
</script>
<template>
  <label
    >{{ op === 'signal' ? '输入测点' : '写入目标' }}
    <select :value="p.node_id" @change="bindSignal(($event.target as HTMLSelectElement).value)">
      <option disabled value="">选择测点</option>
      <option v-if="p.node_id && !s" disabled :value="p.node_id">已失效 · {{ p.node_id }}</option>
      <option v-for="[id, config] of signals" :key="id" :value="id">
        {{ twin.index!.label(id, true) }} · {{ specLabel(defaultSpec(config)) }}
      </option>
    </select>
  </label>
  <div v-if="s">
    <small>{{ p.node_id }} · {{ specLabel(defaultSpec(s)) }}</small
    ><br />
    <small
      >{{ s.origin ? origins[s.origin] : '' }} · {{ s.source_id }}
      {{ s.data_spec?.semantic }}</small
    >
  </div>
  <template v-if="op === 'signal'">
    <label
      >训练用途
      <select
        :value="p.role || 'feature'"
        :disabled="s?.origin === 'truth'"
        @change="p.role = ($event.target as HTMLSelectElement).value as 'feature' | 'label'"
      >
        <option value="feature">特征或计算输入</option>
        <option value="label">历史训练标签</option>
      </select>
    </label>
    <small v-if="p.role === 'label'">标签只允许直接连接数据集。仿真真值不能用作模型输入。</small>
    <label
      >历史分桶聚合
      <select
        :value="p.aggregation || 'last'"
        :disabled="p.same_capture"
        @change="p.aggregation = ($event.target as HTMLSelectElement).value"
      >
        <option value="last">末值</option>
        <option
          v-for="k in ['mean', 'min', 'max'] as const"
          :key="k"
          :value="k"
          :disabled="!!s && s.value_type !== 'number'"
        >
          {{ methods[k] }}
        </option>
      </select>
    </label>
    <label class="check"
      ><input
        type="checkbox"
        :checked="p.independent"
        @change="configureSource(($event.target as HTMLInputElement).checked)"
      />独立采样 · 无批次</label
    >
    <label v-if="!p.independent"
      >限定批次类型
      <input
        :value="p.capture_kind"
        class="flow-field"
        placeholder="可选，如 fast_loop"
        @input="setKind"
      />
    </label>
    <template v-if="!p.independent">
      <label class="check">
        <input
          type="checkbox"
          v-model="p.same_capture"
          :disabled="!p.same_capture && (!p.capture_kind || (p.aggregation || 'last') !== 'last')"
        />要求同批采集
      </label>
      <small v-if="p.same_capture && !p.capture_kind" role="alert">
        请填写批次类型，或取消同批要求。
      </small>
      <small v-else-if="p.same_capture">
        已勾选的测点按来源和批次类型分组，每组须来自同一采集批次。
      </small>
      <small v-else>按时间对齐允许跨批次。指定批次类型并选择末值后可要求同批。</small>
    </template>
    <label
      >最大有效时间（秒）<input
        class="flow-field"
        :value="p.max_age_s"
        type="number"
        step="any"
        min="0.000001"
        :placeholder="p.independent ? '请指明时效' : '可选'"
        @input="setMaxAge"
    /></label>
    <small v-if="p.independent">只读取未绑定批次的独立观测，必须限定有效时间。</small>
  </template>
  <template v-else>
    <button v-if="hasType" class="text" @click="creating = true"><Plus />新建并绑定计算测点</button>
    <small v-else>请先在类型管理中启用时序能力。</small>
    <small>实时运行时写入来源为 pipeline 的测点。试运行和历史计算不写入。</small>
  </template>

  <NodePanel
    v-if="creating"
    mode="new"
    computed-signal
    :computed-spec="inbound"
    @done="bindSignal"
    @close="creating = false"
  />
</template>
