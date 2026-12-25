<script setup lang="ts">
import { computed, ref, watch, onMounted } from 'vue'
import { request } from '../api/api'
import { deletionPath, nodePatch, nodePath, versionedPath, type DeletePreview } from '../api/nodes'
import { useTwin } from '../stores/useTwin'
import { histories, propertyPayload, type Entity, type Signal } from '../model.ts'
import NumberDisplayFields from './NumberDisplayFields.vue'
import type { DataSpec, NumberDisplay } from '../model'
import Panel from './Panel.vue'
import SpecEditor from './SpecEditor.vue'
import { specFields, parseSpec, specLabel, origins } from '../dataSpec'
const props = defineProps<{
  mode: 'new' | 'edit' | 'sample' | 'delete'
  focus?: Entity
  preset?: string
  groupId?: string
  measure?: boolean
  computedSignal?: boolean
  computedSpec?: DataSpec
}>()
const emit = defineEmits<{ close: []; done: [id: string] }>()
const store = useTwin()
const base = store.data!,
  index = store.index!,
  old = props.mode === 'edit' ? props.focus : undefined
const id = props.focus?.node_id ?? ''
const title = { new: '新建实例', edit: '编辑实例', sample: '录入观测值', delete: '删除预览' }
const action = { new: '创建实例', edit: '保存实例', sample: '提交观测', delete: '确认删除' }
const name = ref(old?.name ?? '')
const types = Array.from(index.types.values()).filter(
  (t) =>
    (!props.measure && !props.computedSignal) || t.capabilities.timeseries_signal !== 'disabled',
)
const typeId = ref(old?.type_id ?? props.preset ?? types[0].type_id)
const type = computed(() => index.types.get(typeId.value)!)
const candidates = computed(() => [...index.groups.values()])
const measurement = ref('')
const choices = computed(() =>
  [...index.kinds.values()].filter(
    (k) =>
      k.semantic === 'measurement' &&
      (!k.source_types.length || k.source_types.includes(typeId.value)) &&
      (!k.target_types.length || k.target_types.includes(props.focus?.type_id ?? '')),
  ),
)
const parent = ref(props.groupId ?? props.focus?.group_id ?? null)
const existing = Object.hasOwn(base.signals, id) ? base.signals[id] : undefined
const signal = old ? existing : undefined
const values = ref<Record<string, unknown>>({ ...(old ? base.property_values[id] : {}) })
const enabled = ref(false),
  connection = ref(false)
const initialType = props.computedSpec?.shape.length
  ? 'array'
  : props.computedSpec?.dtype === 'bool'
    ? 'boolean'
    : props.computedSpec?.dtype === 'string'
      ? 'string'
      : 'number'
const kind = ref<Signal['value_type']>(signal?.value_type ?? initialType)
const source = ref<'manual' | 'pipeline' | 'external'>(props.computedSignal ? 'pipeline' : 'manual')
const sourceId = ref('')
const origin = ref<NonNullable<Signal['origin']>>('instrument')
const arraySpec = ref(specFields(signal?.data_spec ?? props.computedSpec))
watch(kind, (k) => {
  if (!signal && k === 'array' && source.value === 'manual') source.value = 'external'
})
const unit = ref(signal?.unit ?? props.computedSpec?.unit ?? '')
const display = ref<NumberDisplay>(signal?.display ?? { mode: 'auto' })
const historyMode = ref(signal?.history.mode ?? 'all')
const seconds = ref(signal?.history.interval_seconds ?? 5)
const reading = ref<string | number | boolean>(''),
  quality = ref('good')
const error = ref('')
const pending = ref(false)
const points = ref<string[]>([])
const preview = ref<DeletePreview & { path: string }>()
const affectedRules = computed(() =>
  Object.values(base.rules).filter((r) => preview.value?.ids.includes(r.node_id)),
)
const removed = computed(() => props.mode === 'edit' && (!old || !store.index?.nodes.has(id)))
const stale = computed(
  () =>
    removed.value ||
    store.data?.model_id !== base.model_id ||
    store.data.structure_revision !== base.structure_revision,
)
const problem = computed(() => {
  if (removed.value) return '实例已被删除，编辑内容仅供核对和复制。关闭面板后将更新所选实例。'
  if (stale.value) return '模型已变化，本次修改未保存。请先核对本地内容，再关闭并重新打开。'
  return error.value
})
watch(
  type,
  (t, prior) => {
    if (prior) values.value = {}
    enabled.value = !!signal || t.capabilities.timeseries_signal === 'required'
    connection.value =
      (!!old && Object.hasOwn(base.connections, id)) ||
      t.capabilities.connection_status === 'required'
    if (props.measure || props.computedSignal) enabled.value = true
    measurement.value = choices.value.length === 1 ? choices.value[0].relation_type_id : ''
  },
  { immediate: true },
)
watch(points, loadPreview)
onMounted(loadPreview)
async function loadPreview() {
  if (props.mode !== 'delete') return
  pending.value = true
  error.value = ''
  try {
    const query = new URLSearchParams()
    for (const point of points.value) query.append('points', point)
    const data = await request<DeletePreview>(nodePath(id, 'delete-preview', query))
    preview.value = { ...data, path: deletionPath(base, data, id, query) }
  } catch (e) {
    preview.value = undefined
    error.value = (e as Error).message
  } finally {
    pending.value = false
  }
}
async function submit() {
  if (store.busy || pending.value || stale.value) return
  error.value = ''
  try {
    if (props.mode === 'delete') {
      if (!preview.value) return
      await store.mutate(base, preview.value.path, 'DELETE')
      store.tell('已删除 ' + preview.value.ids.length + ' 个实例')
      emit('done', props.focus?.group_id ?? '')
      return
    }
    if (props.mode === 'sample') {
      if (reading.value === '') throw Error('请填写观测值')
      const value = existing?.value_type === 'number' ? Number(reading.value) : reading.value
      await store.mutate(base, nodePath(id, 'property'), 'POST', { value, quality: quality.value })
      store.tell('实时观测已接收')
      emit('done', id)
      return
    }
    const payload: Record<string, unknown> = {
      name: name.value.trim(),
      group_id: parent.value,
      properties: propertyPayload(type.value, values.value),
    }
    if (!payload.name) throw Error('请填写实例名称')
    if (props.measure) {
      if (!enabled.value || !measurement.value) throw Error('请启用时序能力并选择监测关系')
      payload.target_id = id
      payload.measurement_type = measurement.value
    }
    if (!old) payload.type_id = typeId.value
    if (connection.value !== Boolean(old && Object.hasOwn(base.connections, id)))
      payload.connection = connection.value
    if (enabled.value) {
      const channel = source.value === 'external' ? sourceId.value.trim() : source.value
      const config: Record<string, unknown> = {
        value_type: kind.value,
        unit: kind.value === 'number' ? unit.value.trim() : '',
      }
      if (!old) {
        if (source.value === 'external' && (!channel || ['manual', 'pipeline'].includes(channel)))
          throw Error('请选择有效的独立来源 ID')
        if (source.value !== 'manual')
          Object.assign(config, {
            source_id: channel,
            origin: source.value === 'pipeline' ? 'estimate' : origin.value,
          })
        if (kind.value === 'array') {
          config.data_spec = parseSpec(arraySpec.value, true)
          config.unit = arraySpec.value.unit.trim()
        }
      }
      if (!old) Object.assign(payload, config)
      else if (!signal) payload.signal = config
      if (kind.value === 'number') payload.display = display.value
      payload.history =
        historyMode.value === 'interval'
          ? { mode: 'interval', interval_seconds: seconds.value }
          : { mode: historyMode.value }
    } else if (signal) payload.signal = false
    const changes = old ? nodePatch(base, old, payload) : payload
    if (!changes) {
      emit('close')
      return
    }
    const saved = await store.mutate<Entity>(
      base,
      old ? nodePath(id) : versionedPath('nodes', base),
      old ? 'PATCH' : 'POST',
      changes,
    )
    store.tell(old ? '实例已保存' : '实例已创建')
    emit('done', saved.node_id)
  } catch (e) {
    error.value = (e as Error).message
  }
}
</script>
<template>
  <Panel
    :title="computedSignal ? '新建计算测点' : measure ? '新建关联测点' : title[mode]"
    :action="action[mode]"
    :danger="mode === 'delete'"
    :busy="store.busy || pending"
    :error="problem"
    :disabled="stale || (mode === 'delete' && !preview)"
    @close="emit('close')"
    @submit="submit"
  >
    <template v-if="mode === 'delete'">
      <h2>{{ focus?.name }}</h2>
      <p class="hint">仅删除下列实例并解除相关连线，历史记录与告警快照保留。</p>
      <template v-if="preview">
        <h3 v-if="preview.points.length">同时删除关联测点（默认保留）</h3>
        <label v-for="key in preview.points" :key="key" class="check">
          <input type="checkbox" :value="key" v-model="points" :disabled="pending" />
          {{ index.label(key, true) }}
          <strong v-if="preview.shared.includes(key)">共享测点 · 也会解除其他监测关系</strong>
        </label>
        <h3>实例 · {{ preview.ids.length }}</h3>
        <div v-for="key in preview.ids" :key="key">
          {{ index.label(key, true) }}
        </div>
        <h3>解除关系 · {{ preview.relations.length }}</h3>
        <template v-for="rid in preview.relations" :key="rid"
          ><div v-if="base.relations[rid]">
            {{ index.label(base.relations[rid].source_id) }} ·
            {{ index.kinds.get(base.relations[rid].relation_type_id)?.name }} ·
            {{ index.label(base.relations[rid].target_id) }}
          </div></template
        >
        <h3>删除规则 · {{ affectedRules.length }}</h3>
        <div v-for="r in affectedRules">{{ r.name }}</div>
      </template>
    </template>
    <template v-else-if="mode === 'sample' && existing">
      <h2>{{ focus?.name }}</h2>
      <label
        >观测值 {{ existing.unit }}
        <select v-if="existing.value_type === 'boolean'" v-model="reading" required>
          <option value="" disabled>请选择</option>
          <option :value="true">true</option>
          <option :value="false">false</option>
        </select>
        <input
          v-else
          v-model="reading"
          :type="existing.value_type === 'number' ? 'number' : 'text'"
          required
          step="any"
        />
      </label>
      <label
        >数据质量<select v-model="quality">
          <option value="good">有效</option>
          <option value="bad">异常</option>
          <option value="stale">过期</option>
        </select></label
      >
      <p class="hint">提交后更新实时值，历史保存和告警分别处理。</p>
    </template>
    <template v-else-if="mode === 'new' || mode === 'edit'">
      <label
        >实例名称<input v-model="name" required maxlength="120" placeholder="例如 反射镜 M1"
      /></label>
      <div class="fields">
        <label
          >实体类型<select v-model="typeId" :disabled="!!old">
            <option v-for="t in types" :value="t.type_id" :key="t.type_id">{{ t.name }}</option>
          </select></label
        >
        <label
          >所属组合<select v-model="parent">
            <option :value="null">无 · 根实例</option>
            <option v-for="n in candidates" :value="n.group_id" :key="n.group_id">
              {{ index.label(n.group_id, true) }}
            </option>
          </select></label
        >
      </div>
      <label v-if="measure"
        >监测 {{ focus?.name }}
        <select v-model="measurement" required>
          <option disabled value="">
            {{ choices.length ? '请选择监测关系' : '请先在关系类型中新建适用的监测关系' }}
          </option>
          <option v-for="k in choices" :key="k.relation_type_id" :value="k.relation_type_id">
            {{ k.name }}
          </option>
        </select>
      </label>
      <p v-if="old && parent !== old.group_id" class="hint">只移动当前实例，业务关系保持不变。</p>
      <h3 v-if="type.properties.length">静态属性</h3>
      <label v-for="p in type.properties" :key="p.property_id"
        >{{ p.name }}{{ p.unit ? ' · ' + p.unit : '' }}{{ p.required ? ' *' : '' }}
        <select
          v-if="p.value_type === 'boolean' || p.value_type === 'enum'"
          v-model="values[p.property_id]"
          :required="p.required"
        >
          <option value="">未填写</option>
          <template v-if="p.value_type === 'boolean'"
            ><option :value="true">是</option>
            <option :value="false">否</option></template
          >
          <option v-else v-for="choice in p.choices" :value="choice" :key="choice">
            {{ choice }}
          </option>
        </select>
        <input
          v-else
          v-model="values[p.property_id]"
          :type="p.value_type"
          step="any"
          :required="p.required"
        />
      </label>
      <h3>实例能力</h3>
      <label class="check"
        ><input
          type="checkbox"
          v-model="connection"
          :disabled="type.capabilities.connection_status !== 'optional'"
        />连接状态</label
      >
      <label class="check"
        ><input
          type="checkbox"
          v-model="enabled"
          :disabled="
            measure || computedSignal || type.capabilities.timeseries_signal !== 'optional'
          "
        />时序数据</label
      >
      <template v-if="enabled">
        <label v-if="!old"
          >采样来源
          <select v-model="source" :disabled="computedSignal">
            <option value="manual" :disabled="kind === 'array'">手工录入</option>
            <option value="pipeline">流程计算</option>
            <option value="external">外部采集</option>
          </select>
        </label>
        <div class="fields" v-if="!old && source === 'external'">
          <label
            >来源 ID<input v-model="sourceId" required placeholder="与连接器一致" maxlength="64"
          /></label>
          <label
            >产生方式<select v-model="origin">
              <option v-for="(label, k) in origins" :key="k" :value="k">{{ label }}</option>
            </select></label
          >
        </div>
        <div class="fields">
          <label
            >测点数据类型<select v-model="kind" :disabled="!!signal">
              <option value="number">数值</option>
              <option value="boolean">布尔</option>
              <option value="string">文本</option>
              <option v-if="!old || kind === 'array'" value="array">数组或图像</option>
              <option v-if="kind === 'waveform'" value="waveform">波形</option>
            </select></label
          >
          <label v-if="kind === 'number'"
            >单位<input v-model="unit" :disabled="!!signal" placeholder="可留空"
          /></label>
        </div>
        <SpecEditor v-if="!old && kind === 'array'" v-model="arraySpec" array />
        <p v-if="signal?.data_spec" class="hint">
          {{ specLabel(signal.data_spec) }} · {{ signal.source_id }}
        </p>
        <NumberDisplayFields
          v-if="kind === 'number'"
          v-model="display"
          :raw="old ? store.readings.get(id)?.value : undefined"
          :unit="unit"
        />
        <label
          >历史保存策略<select v-model="historyMode">
            <option v-for="(label, key) in histories" :value="key">{{ label }}</option>
          </select></label
        >
        <label v-if="historyMode === 'interval'"
          >最小间隔（秒）<input
            v-model.number="seconds"
            type="number"
            step="any"
            min="0.000001"
            required
        /></label>
        <p class="hint">
          {{
            signal
              ? '已有测点保留原数据类型、单位和来源。'
              : source === 'pipeline'
                ? '在流程编排中添加写入测点，绑定到此实例。'
                : source === 'external'
                  ? '通过相同来源 ID 的采集程序写入。'
                  : '保存后可在测点快照中录入第一条观测。'
          }}
        </p>
      </template>
    </template>
  </Panel>
</template>
