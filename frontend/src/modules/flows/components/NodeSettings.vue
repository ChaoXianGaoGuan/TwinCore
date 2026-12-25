<script setup lang="ts">
import { computed, ref } from 'vue'
import { Plus, X, Trash2, Copy } from 'lucide-vue-next'
import { useTwin } from '../../../shared/stores/useTwin'
import { defaultSpec, origins, specLabel } from '../../../shared/dataSpec'
import NodePanel from '../../../shared/components/NodePanel.vue'
import type { Algorithm, FlowNode, Link, Validation, Run } from '../types'
import { color, displayVersion, operations, modelOf } from '../graph'
import { icons } from '../icons'
import PortBindings from './PortBindings.vue'

const props = defineProps<{
  n: FlowNode
  nodes: FlowNode[]
  models: Algorithm[]
  validation?: Validation
  result?: Run
  readonly?: boolean
  simulation?: boolean
}>()
const emit = defineEmits<{
  close: []
  remove: [id: string]
  duplicate: [id: string]
  select: [id: string]
  connect: [id: string, port: string, link?: Link]
}>()
const twin = useTwin(),
  creating = ref(false)
const p = computed(() => props.n.params)
const op = computed(() => props.n.op)
const model = computed(() => modelOf(props.n, props.models))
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
const properties = computed(() =>
  twin.data!.nodes.flatMap((node) => {
    const defined = twin.index!.types.get(node.type_id)?.properties ?? []
    const entries = defined.filter(
      (prop) => twin.data!.property_values[node.node_id]?.[prop.property_id] != null,
    )
    return entries.length ? [{ node, entries }] : []
  }),
)
const selectedProperties = computed(
  () => properties.value.find((row) => row.node.node_id === p.value.node_id)?.entries,
)
const inbound = computed(() => {
  const link = props.n.inputs.x
  if (!link) return
  const src = props.nodes.find((n) => n.id === link.node),
    spec = props.validation?.ports[link.node]?.[link.port]
  if (spec) return spec
  if (!src) return
  if (src.op === 'signal' && src.params.node_id) {
    const config = twin.data!.signals[src.params.node_id]
    if (config) return defaultSpec(config)
  }
  return modelOf(src, props.models)?.outputs[link.port]
})
const constantType = ref(typeof p.value.value)
const methods = { mean: '平均值', min: '最小值', max: '最大值', sum: '求和', std: '标准差' }
const units =
  'W mW µW kW A mA µA V mV s ms µs ns min h K ℃ °C °F m cm mm µm nm Hz kHz MHz GHz 1 % rad ° Pa kPa bar'.split(
    ' ',
  )
const automatic = computed(() => p.value.mode === 'automatic')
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
function selectModel(value: string) {
  const selected = props.models.find((m) => m.id + '/' + m.version === value)
  if (!selected || selected === model.value) return
  const node = props.n
  if (node.name === operations.model || node.name === model.value?.name) node.name = selected.name
  node.params = { model_id: selected.id, version: selected.version }
  // 保留旧端口，便于人工作出重新绑定或断开选择，避免无声丢线。
}
function setNumber(name: 'max_age_s' | 'min' | 'max', e: Event) {
  const input = e.target as HTMLInputElement
  if (!input.value) delete p.value[name]
  else p.value[name] = input.valueAsNumber
}
function setKind(e: Event) {
  const value = (e.target as HTMLInputElement).value.trim()
  if (value) p.value.capture_kind = value
  else delete p.value.capture_kind
}
function setIndices(e: Event) {
  const raw = (e.target as HTMLInputElement).value.trim()
  p.value.indices = raw
    ? raw.split(/[,，\s]+/g).map((x) => (Number.isSafeInteger(Number(x)) ? Number(x) : -1))
    : []
}
function configureSource(independent: boolean) {
  p.value.independent = independent
  if (independent) {
    delete p.value.capture_kind
    p.value.max_age_s ??= 5
  }
}
</script>
<template>
  <div class="node-settings">
    <div class="flow-line settings-title" :style="{ color: color(op) }">
      <component :is="icons[op]" :size="17" />
      <h3>{{ operations[op] }}</h3>
      <span class="spacer" />
      <button
        v-if="!readonly && !['action', 'dataset'].includes(op)"
        class="icon-btn"
        aria-label="复制节点"
        title="复制节点"
        @click="emit('duplicate', n.id)"
      >
        <Copy />
      </button>
      <button
        v-if="!readonly"
        class="icon-btn remove"
        aria-label="删除节点"
        title="删除节点"
        @click="emit('remove', n.id)"
      >
        <Trash2 />
      </button>
      <button class="icon-btn" aria-label="关闭节点设置" @click="emit('close')"><X /></button>
    </div>
    <div class="scroll">
      <fieldset class="compact" :disabled="readonly">
        <label>节点名称<input class="flow-field" v-model.trim="n.name" maxlength="120" /></label>
        <small class="node-key">ID · {{ n.id }}</small>
        <template v-if="op === 'signal' || op === 'write'">
          <label
            >{{ op === 'signal' ? '输入测点' : '写入目标' }}
            <select
              :value="p.node_id"
              @change="bindSignal(($event.target as HTMLSelectElement).value)"
            >
              <option disabled value="">选择测点</option>
              <option v-if="p.node_id && !s" disabled :value="p.node_id">
                已失效 · {{ p.node_id }}
              </option>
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
            <small v-if="p.role === 'label'"
              >标签只允许直接连接数据集。仿真真值不能用作模型输入。</small
            >
            <label
              >历史分桶聚合
              <select
                :value="p.aggregation || 'last'"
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
            <label
              >最大有效时间（秒）<input
                class="flow-field"
                :value="p.max_age_s"
                type="number"
                step="any"
                min="0.000001"
                :placeholder="p.independent ? '请指明时效' : '可选'"
                @input="setNumber('max_age_s', $event)"
            /></label>
            <small v-if="p.independent">只读取未绑定批次的独立观测，必须限定有效时间。</small>
          </template>
          <template v-else>
            <button v-if="hasType" class="text" @click="creating = true">
              <Plus />新建并绑定计算测点
            </button>
            <small v-else>请先在类型管理中启用时序能力。</small>
            <small>实时运行时写入来源为 pipeline 的测点。试运行和历史计算不写入。</small>
          </template>
        </template>
        <template v-else-if="op === 'property'">
          <label
            >实例<select v-model="p.node_id" @change="p.property_id = ''">
              <option disabled value="">选择有静态属性的实例</option>
              <option v-for="{ node } of properties" :key="node.node_id" :value="node.node_id">
                {{ twin.index!.label(node.node_id, true) }}
              </option>
            </select></label
          >
          <label
            >静态属性<select v-model="p.property_id">
              <option disabled value="">选择已填写属性</option>
              <option
                v-for="prop of selectedProperties"
                :key="prop.property_id"
                :value="prop.property_id"
              >
                {{ prop.name }} {{ prop.unit }}
              </option>
            </select></label
          >
          <small>按执行时的当前属性取值。</small>
        </template>
        <template v-else-if="op === 'constant'">
          <label
            >常量类型<select
              v-model="constantType"
              :disabled="!!p.data_spec"
              @change="
                p.value = constantType === 'number' ? 0 : constantType === 'boolean' ? true : ''
              "
            >
              <option value="number">数值</option>
              <option value="boolean">布尔</option>
              <option value="string">文本</option>
            </select></label
          >
          <label
            >常量值
            <input
              v-if="constantType === 'number'"
              class="flow-field"
              type="number"
              step="any"
              v-model.number="p.value"
            />
            <input
              v-else-if="constantType === 'string'"
              class="flow-field"
              type="text"
              v-model="p.value"
            />
            <select v-else v-model="p.value">
              <option :value="true">是</option>
              <option :value="false">否</option>
            </select>
          </label>
          <small v-if="p.data_spec"
            >来自算法声明 · {{ specLabel(p.data_spec) }} {{ p.data_spec.semantic }}</small
          >
        </template>
        <template v-else-if="op === 'convert'">
          <label
            >目标单位<input
              class="flow-field"
              v-model.trim="p.unit"
              list="flow-units"
              placeholder="如 K、mW、ms"
          /></label>
          <datalist id="flow-units"><option v-for="u of units" :key="u" :value="u" /></datalist>
          <small>上游单位 {{ inbound?.unit || '待校验' }} · 只支持同量纲数值。</small>
        </template>
        <template v-else-if="op === 'filter'">
          <label
            >下限<input
              class="flow-field"
              :value="p.min"
              type="number"
              step="any"
              placeholder="可留空"
              @input="setNumber('min', $event)"
          /></label>
          <label
            >上限<input
              class="flow-field"
              :value="p.max"
              type="number"
              step="any"
              placeholder="可留空"
              @input="setNumber('max', $event)"
          /></label>
          <small>闭区间外的值记为缺失，至少设置一个边界。</small>
        </template>
        <template v-else-if="op === 'formula'">
          <label
            >表达式<textarea class="flow-field" v-model="p.expression" maxlength="512" />
          </label>
          <small
            >按下方变量名连接输入。支持四则运算、abs、sqrt、min、max 和最外层的一次比较，例如 a &gt;
            0。</small
          >
        </template>
        <template v-else-if="op === 'stats' || op === 'window'">
          <label v-if="op === 'window'"
            >窗口长度（样本数）<input
              class="flow-field"
              type="number"
              min="1"
              max="10000"
              v-model.number="p.size"
          /></label>
          <label
            >统计方法<select v-model="p.method">
              <option v-for="(name, id) in methods" :key="id" :value="id">{{ name }}</option>
              <option v-if="op === 'window'" value="stack">堆叠成时间序列</option>
            </select></label
          >
          <small v-if="op === 'window'">含当前行，实时模式请直接连接有历史记录的数值测点。</small>
        </template>
        <template v-else-if="op === 'index'">
          <label
            >各轴索引<input
              class="flow-field"
              :value="p.indices?.join(', ')"
              @change="setIndices"
              placeholder="0, 0"
          /></label>
          <small>从 0 开始，按维度顺序填写，用逗号分隔。{{ specLabel(inbound) }}</small>
        </template>
        <template v-else-if="op === 'model'">
          <label
            >算法版本<select
              :value="model ? model.id + '/' + model.version : ''"
              @change="selectModel(($event.target as HTMLSelectElement).value)"
            >
              <option disabled value="">
                {{ models.length ? '选择算法版本' : '请先注册算法' }}
              </option>
              <option
                v-for="a of models"
                :key="a.id + '/' + a.version"
                :value="a.id + '/' + a.version"
              >
                {{ a.name }} · {{ displayVersion(a.version) }}
              </option>
            </select></label
          >
          <small v-if="model">{{ model.id }} · {{ model.description || model.endpoint }}</small>
          <small v-else-if="p.model_id"
            >无法找到 {{ p.model_id }} {{ displayVersion(p.version || '') }}</small
          >
        </template>
        <template v-else-if="op === 'dataset'">
          <label
            >数据集名称<input class="flow-field" v-model.trim="p.name" maxlength="120"
          /></label>
          <small
            >每个输入是一列，timestamp
            自动生成。数组作为文件随数据包导出。请用手动触发、历史批处理。</small
          >
        </template>
        <template v-else-if="op === 'action'">
          <label
            >操作名<input class="flow-field" v-model.trim="p.operation" placeholder="如 set_power"
          /></label>
          <label
            >仿真执行方式<select
              :value="p.mode || 'review'"
              @change="
                p.mode = ($event.target as HTMLSelectElement).value as 'review' | 'automatic'
              "
            >
              <option value="review">人工确认</option>
              <option value="automatic">自动 · 需许可</option>
            </select></label
          >
          <p class="flow-info" :class="{ 'flow-warn': automatic }">
            {{ simulation ? '仅作用于隔离仿真机。' : '当前只记录建议。' }}
            {{
              automatic
                ? '必须连接布尔量 allow，只有许可为真且输入有效、新鲜时才可执行。'
                : '请在运行记录中核对参数。'
            }}
          </p>
        </template>
        <label v-if="op === 'formula' || op === 'constant'"
          >输出单位<input
            class="flow-field"
            v-model.trim="p.unit"
            :disabled="!!p.data_spec"
            maxlength="80"
            placeholder="可留空"
        /></label>
        <PortBindings
          :n="n"
          :nodes="nodes"
          :models="models"
          :validation="validation"
          @select="emit('select', $event)"
          @connect="(...args) => emit('connect', ...args)"
        />
        <div v-if="result?.outputs?.[n.id]">
          <h3>试运行 · 最后一行</h3>
          <pre>{{ JSON.stringify(result.outputs[n.id], null, 2) }}</pre>
        </div>
      </fieldset>
    </div>
    <NodePanel
      v-if="creating"
      mode="new"
      computed-signal
      :computed-spec="inbound"
      @done="bindSignal"
      @close="creating = false"
    />
  </div>
</template>
<style scoped>
.node-settings {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  background: white;
  border-left: 1px solid var(--line);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.node-settings .settings-title {
  padding: 8px 10px 8px 14px;
  gap: 5px;
  border-bottom: 1px solid var(--line);
}
.settings-title .icon-btn {
  width: 24px;
}
.node-settings fieldset {
  padding: 14px;
  margin: 0;
  border: none;
  min-width: 0;
}
.node-settings .scroll {
  flex: 1;
}
.node-settings small {
  display: block;
  font-size: 12px;
}
.node-settings .node-key {
  margin-top: 4px;
  font-family: Consolas, monospace;
}
.node-settings .check {
  display: flex;
  gap: 5px;
  align-items: center;
}
</style>
