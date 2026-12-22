<script setup lang="ts">
import { computed, ref, watch, onMounted } from 'vue'
import { request } from '../api/api'
import { useTwin } from '../stores/useTwin'
import { histories, parents, propertyPayload, type Entity, type Signal } from '../model.ts'
import { formatNumber } from '../format'
import type { NumberDisplay } from '../model'
import Panel from './Panel.vue'
const props = defineProps<{
  mode: 'new' | 'edit' | 'sample' | 'delete'
  focus?: Entity
  preset?: string
}>()
const emit = defineEmits<{ close: []; done: [id: string] }>()
const store = useTwin()
const base = store.data!,
  index = store.index!,
  old = props.mode === 'edit' ? props.focus : undefined
const id = props.focus?.node_id ?? ''
const path = 'nodes/' + encodeURIComponent(id)
const title = { new: '新建实例', edit: '编辑实例', sample: '录入观测值', delete: '删除预览' }
const action = { new: '创建实例', edit: '保存实例', sample: '提交观测', delete: '确认删除' }
const name = ref(old?.name ?? '')
const types = Array.from(index.types.values())
const typeId = ref(old?.type_id ?? props.preset ?? types[0].type_id)
const type = computed(() => index.types.get(typeId.value)!)
const candidates = computed(() => parents(index, typeId.value, old))
const parent = ref(old ? old.parent_id : id || null)
const existing = Object.hasOwn(base.signals, id) ? base.signals[id] : undefined
const signal = old ? existing : undefined
const values = ref<Record<string, unknown>>({ ...(old ? base.property_values[id] : {}) })
const enabled = ref(false),
  connection = ref(false)
const kind = ref<Signal['value_type']>(signal?.value_type ?? 'number')
const unit = ref(signal?.unit ?? '')
const displayMode = ref<NumberDisplay['mode']>(signal?.display?.mode ?? 'auto')
const digits = ref(signal?.display?.digits ?? 3)
watch(displayMode, (mode) => {
  if (mode !== 'fixed' && digits.value === 0) digits.value = 1
})
const display = computed<NumberDisplay>(() =>
  displayMode.value === 'auto'
    ? { mode: 'auto' }
    : { mode: displayMode.value, digits: digits.value },
)
const previewNumber = computed(() => {
  const raw = old ? store.readings.get(id)?.value : undefined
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
const historyMode = ref(signal?.history.mode ?? 'all')
const seconds = ref(signal?.history.interval_seconds ?? 5)
const reading = ref<string | number | boolean>(''),
  quality = ref('good')
const error = ref('')
const pending = ref(false)
const preview = ref<{ structure_revision: number; ids: string[]; relations: string[] }>()
const affectedRules = computed(() =>
  Object.values(base.rules).filter((r) => preview.value?.ids.includes(r.node_id)),
)
const stale = computed(
  () =>
    store.data?.model_id !== base.model_id ||
    store.data.structure_revision !== base.structure_revision,
)
watch(
  type,
  (t, prior) => {
    if (prior) values.value = {}
    enabled.value = !!signal || t.capabilities.timeseries_signal === 'required'
    connection.value =
      (!!old && Object.hasOwn(base.connections, id)) ||
      t.capabilities.connection_status === 'required'
    if (!old) parent.value = candidates.value.some((x) => x.node_id === id) ? id : null
  },
  { immediate: true },
)
onMounted(async () => {
  if (props.mode !== 'delete') return
  pending.value = true
  try {
    preview.value = await request(path + '/delete-preview')
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    pending.value = false
  }
})
async function submit() {
  if (store.busy || pending.value || stale.value) return
  error.value = ''
  try {
    if (props.mode === 'delete') {
      if (!preview.value) return
      await store.mutate(base, path + '?revision=' + preview.value.structure_revision, 'DELETE')
      store.tell('已删除 ' + preview.value.ids.length + ' 个实例')
      emit('done', props.focus?.parent_id ?? '')
      return
    }
    if (props.mode === 'sample') {
      if (reading.value === '') throw Error('请填写观测值')
      const value = existing?.value_type === 'number' ? Number(reading.value) : reading.value
      await store.mutate(base, path + '/property', 'POST', { value, quality: quality.value })
      store.tell('实时观测已接收')
      emit('done', id)
      return
    }
    const payload: Record<string, unknown> = {
      name: name.value.trim(),
      parent_id: parent.value,
      properties: propertyPayload(type.value, values.value),
    }
    if (!payload.name) throw Error('请填写实例名称')
    if (!old) payload.type_id = typeId.value
    if (connection.value !== Boolean(old && Object.hasOwn(base.connections, id)))
      payload.connection = connection.value
    if (enabled.value) {
      const config = {
        value_type: kind.value,
        unit: kind.value === 'number' ? unit.value.trim() : '',
      }
      if (!old) Object.assign(payload, config)
      else if (!signal) payload.signal = config
      if (kind.value === 'number') payload.display = display.value
      payload.history =
        historyMode.value === 'interval'
          ? { mode: 'interval', interval_seconds: seconds.value }
          : { mode: historyMode.value }
    } else if (signal) payload.signal = false
    const saved = await store.mutate<Entity>(
      base,
      old ? path : 'nodes',
      old ? 'PATCH' : 'POST',
      payload,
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
    :title="title[mode]"
    :action="action[mode]"
    :danger="mode === 'delete'"
    :busy="store.busy || pending"
    :error="stale ? '结构已变化，请关闭后重新打开。' : error"
    :disabled="stale || (mode === 'delete' && !preview)"
    @close="emit('close')"
    @submit="submit"
  >
    <template v-if="mode === 'delete'">
      <h2>{{ focus?.name }}</h2>
      <p class="hint">将删除整棵子树并解除相关连线。外部实例、历史记录和告警快照保留。</p>
      <template v-if="preview">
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
          >所属实体<select v-model="parent">
            <option :value="null">无 · 根实例</option>
            <option v-for="n in candidates" :value="n.node_id" :key="n.node_id">
              {{ index.label(n.node_id, true) }}
            </option>
          </select></label
        >
      </div>
      <p v-if="old && parent !== old.parent_id" class="hint">
        保存后下级实例将一同移动，业务关系保持不变。
      </p>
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
          :disabled="type.capabilities.timeseries_signal !== 'optional'"
        />时序数据</label
      >
      <template v-if="enabled">
        <div class="fields">
          <label
            >测点数据类型<select v-model="kind" :disabled="!!signal">
              <option value="number">数值</option>
              <option value="boolean">布尔</option>
              <option value="string">文本</option>
              <option v-if="kind === 'waveform'" value="waveform">波形</option>
            </select></label
          >
          <label v-if="kind === 'number'"
            >单位<input v-model="unit" :disabled="!!signal" placeholder="可留空"
          /></label>
        </div>
        <template v-if="kind === 'number'">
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
            signal ? '已有测点保留原数据类型、单位和来源。' : '保存后可在测点快照中录入第一条观测。'
          }}
        </p>
      </template>
    </template>
  </Panel>
</template>
