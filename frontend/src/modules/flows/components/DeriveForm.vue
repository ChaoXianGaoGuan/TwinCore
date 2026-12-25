<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import Panel from '../../../shared/components/Panel.vue'
import { request } from '../../../shared/api/api'
import { specLabel } from '../../../shared/dataSpec'
import { key, useCommand, useEndpoint } from '../requests'
import { bindings, CONSTANT, deriveRequest, type Binding } from '../derivation'
import type { Algorithms, DatasetDetail, Derivation } from '../types'
import { displayVersion } from '../graph'

const props = defineProps<{ item: DatasetDetail }>()
const emit = defineEmits<{ close: []; open: [result: Derivation] }>()
const { data, error, loading } = useEndpoint<Algorithms>('algorithms')
const { pending, failure, submit } = useCommand()
const selected = ref('')
const sameCapture = computed(() =>
  props.item.manifest.pipeline?.nodes.some((n) => n.op === 'signal' && n.params.same_capture),
)
const model = computed(() =>
  data.value?.items.find((a) => a.id + '/' + a.version === selected.value),
)
const rows = ref<Binding[]>([])
watch(model, (algorithm) => {
  failure.value = ''
  rows.value = algorithm ? bindings(algorithm, props.item.manifest) : []
})
function generate() {
  submit(async () => {
    if (!model.value) return
    const payload = deriveRequest(model.value, props.item.manifest, rows.value)
    const result = await request<Derivation>(
      'datasets/' + key(props.item.id) + '/derive',
      'POST',
      payload,
    )
    emit('open', result)
  })
}
</script>
<template>
  <Panel
    title="复用特征接入算法"
    action="生成并打开草稿"
    :error="error || failure"
    :busy="pending"
    :disabled="loading || !model"
    @submit="generate"
    @close="emit('close')"
  >
    <h2>{{ item.name }}</h2>
    <p class="flow-info">
      复用本次训练的数据来源和处理节点。仅生成手动流程草稿，不调用算法，也不写入测点。
    </p>
    <p v-if="sameCapture" class="hint">
      训练图含同批采集条件。选中特征会保留原有条件，请在画布核对来源和批次类型。
    </p>
    <label
      >算法版本<select v-model="selected" required>
        <option disabled value="">
          {{ loading ? '读取中…' : data?.items.length ? '选择已注册的算法版本' : '尚未注册算法' }}
        </option>
        <option
          v-for="a of data?.items"
          :key="a.id + '/' + a.version"
          :value="a.id + '/' + a.version"
        >
          {{ a.name }} · {{ displayVersion(a.version) }}
        </option>
      </select></label
    >
    <RouterLink v-if="data && !data.items.length" :to="{ name: 'algorithms' }" class="text"
      >前往注册算法</RouterLink
    >
    <template v-if="model">
      <h3>输入映射</h3>
      <p class="hint">同名特征已自动匹配。可改选特征或填写标量常量，训练标签不可作为输入。</p>
      <div class="prop-row" v-for="row of rows" :key="row.name">
        <strong>{{ row.name }}</strong> <small>{{ specLabel(row.spec) }}</small>
        <label
          >输入来源
          <select v-model="row.column" :aria-label="row.name + ' 输入来源'" required>
            <option disabled value="">选择数据集特征</option>
            <option v-for="col of item.manifest.features" :key="col" :value="col">
              {{ col }} · {{ specLabel(item.manifest.field_specs[col]) }}
            </option>
            <option v-if="!row.spec.shape.length" :value="CONSTANT">常量</option>
          </select>
        </label>
        <label v-if="row.column === CONSTANT"
          >常量值
          <select
            v-if="row.spec.dtype === 'bool'"
            v-model="row.literal"
            :aria-label="row.name + ' 常量值'"
          >
            <option>true</option>
            <option>false</option>
          </select>
          <input
            v-else
            :aria-label="row.name + ' 常量值'"
            :value="row.literal"
            @input="row.literal = ($event.target as HTMLInputElement).value"
            :type="row.spec.dtype === 'string' ? 'text' : 'number'"
            step="any"
            required
          />
        </label>
      </div>
    </template>
  </Panel>
</template>
