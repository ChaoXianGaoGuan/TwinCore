<script setup lang="ts">
import { computed, ref } from 'vue'
import { Plus, Trash2 } from 'lucide-vue-next'
import Panel from '../../../shared/components/Panel.vue'
import { request } from '../../../shared/api/api'
import { useTwin } from '../../../shared/stores/useTwin'
import {
  formats,
  policies,
  type EntityType,
  type Kind,
  type Property,
  type Schema,
} from '../../../shared/model'
const props = defineProps<{
  mode: 'new' | 'edit' | 'copy' | 'delete'
  id?: string
  relation: boolean
}>()
const emit = defineEmits<{ close: []; done: [id: string] }>()
const twin = useTwin()
const base = twin.data!,
  index = twin.index!
const create = props.mode === 'new' || props.mode === 'copy'
const remove = props.mode === 'delete'
const prefix = { new: '新建', edit: '编辑', copy: '复制', delete: '删除' }[props.mode]
const title = prefix + (props.relation ? '关系类型' : '实体类型')
const id = props.mode === 'new' ? '' : props.id!
const source = index.types.get(id),
  link = index.kinds.get(id)
const key = (prefix: string) => prefix + '_' + crypto.randomUUID().slice(0, 12)
const entity = ref<EntityType>(
  structuredClone(
    !props.relation && source
      ? source
      : {
          type_id: '',
          name: '',
          description: '',
          properties: [],
          allowed_children: null,
          capabilities: { timeseries_signal: 'disabled', connection_status: 'disabled' },
        },
  ),
)
const relation = ref<Kind>(
  structuredClone(
    props.relation && link
      ? link
      : {
          relation_type_id: '',
          name: '',
          inverse_name: '',
          directed: true,
          source_types: [],
          target_types: [],
        },
  ),
)
const label = props.relation ? relation : entity
const identifier = ref(create ? key(props.relation ? 'rel' : 'type') : id)
if (props.mode === 'copy') label.value.name += ' 副本'
const options = computed(() => {
  const list = base.template.entity_types.map((t) => ({ id: t.type_id, name: t.name }))
  if (create && !props.relation) list.push({ id: identifier.value, name: '当前类型' })
  return list
})
const scope = ref(
  entity.value.allowed_children === null
    ? 'any'
    : entity.value.allowed_children.length
      ? 'limited'
      : 'leaf',
)
const children = ref(entity.value.allowed_children ?? [])
const endpoints = ['source_types', 'target_types'] as const
const instances = base.nodes.filter((n) => !create && !props.relation && n.type_id === id)
const edges = index.edges.filter((e) => !create && props.relation && e.relation_type_id === id)
const uses = props.relation ? edges.length : instances.length
const refs = props.relation
  ? []
  : [
      ...base.template.entity_types
        .filter((t) => t.type_id !== id && t.allowed_children?.includes(id))
        .map((t) => '上级类型 · ' + t.name),
      ...base.template.relation_types
        .filter((k) => [...k.source_types, ...k.target_types].includes(id))
        .map((k) => '关系类型 · ' + k.name),
    ]
function locked(p: Property) {
  return instances.some((n) => Object.hasOwn(base.property_values[n.node_id] ?? {}, p.property_id))
}
function add() {
  entity.value.properties.push({
    property_id: key('p'),
    name: '',
    value_type: 'text',
    unit: '',
    choices: [],
    required: false,
  })
}
const error = ref(''),
  pending = ref(false)
const stale = computed(
  () =>
    twin.data?.model_id !== base.model_id ||
    twin.data.structure_revision !== base.structure_revision,
)
type Preview = {
  conflicts: string[]
  confirmation: string
  removed: { property_id: string; name: string; ids: string[]; instances: number }[]
}
const review = ref<Preview>()
let draft: Schema
function prepare() {
  const schema = structuredClone(base.template)
  const stable = identifier.value.trim()
  if (!label.value.name.trim()) throw Error('请填写类型名称')
  if (props.relation) {
    const types = schema.relation_types
    if (create && index.kinds.has(stable)) throw Error('关系类型标识已存在')
    const item = { ...relation.value, relation_type_id: stable, name: relation.value.name.trim() }
    if (types.some((t) => t.relation_type_id !== stable && t.name === item.name))
      throw Error('关系类型名称已存在')
    if (create) types.push(item)
    else
      types.splice(
        types.findIndex((k) => k.relation_type_id === id),
        1,
        ...(remove ? [] : [item]),
      )
  } else {
    const types = schema.entity_types
    if (create && index.types.has(stable)) throw Error('实体类型标识已存在')
    if (!remove && scope.value === 'limited' && !children.value.length)
      throw Error('请勾选允许的下级类型')
    const item = {
      ...entity.value,
      type_id: stable,
      name: entity.value.name.trim(),
      allowed_children: scope.value === 'any' ? null : scope.value === 'leaf' ? [] : children.value,
      properties: entity.value.properties.map((p) => ({
        ...p,
        name: p.name.trim(),
        unit: p.value_type === 'number' ? p.unit.trim() : '',
        choices: p.value_type === 'enum' ? p.choices.map((v) => v.trim()).filter(Boolean) : [],
      })),
    }
    if (types.some((t) => t.type_id !== stable && t.name === item.name))
      throw Error('实体类型名称已存在')
    if (create) types.push(item)
    else
      types.splice(
        types.findIndex((t) => t.type_id === id),
        1,
        ...(remove ? [] : [item]),
      )
  }
  return schema
}
async function submit() {
  error.value = ''
  pending.value = true
  try {
    if (!review.value) {
      draft = prepare()
      const result = await request<Preview>('schema/validate', 'POST', draft)
      if (result.conflicts.length) throw Error(result.conflicts.join('；'))
      review.value = result
      return
    }
    await twin.mutate(
      base,
      'schema?confirmation=' + encodeURIComponent(review.value.confirmation),
      'PUT',
      draft,
    )
    twin.tell(title + '成功')
    emit('done', remove ? '' : identifier.value)
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    pending.value = false
  }
}
</script>
<template>
  <Panel
    :title="review ? '确认模板变更' : title"
    :busy="pending || twin.busy"
    :danger="remove || !!review?.removed.length"
    :disabled="stale || (remove && !!(uses || refs.length))"
    :error="stale ? '模型已发生变化，请关闭后重新编辑。' : error"
    :action="review ? (remove ? '确认删除' : '确认保存') : '预览变更'"
    @close="emit('close')"
    @submit="submit"
  >
    <template v-if="review">
      <h2>{{ title }} · {{ label.name }}</h2>
      <p class="hint">
        后端校验通过。当前引用此类型的{{
          relation.directed && props.relation ? '有向关系' : props.relation ? '关系' : '实例'
        }}共 {{ uses }} 个。
      </p>
      <div v-for="p in review.removed" :key="p.property_id" class="warning">
        删除属性「{{ p.name }}」会移除 {{ p.ids.length }} 个已填写值（共
        {{ p.instances }} 个实例）。
        <div v-for="key in p.ids" :key="key">{{ index.label(key, true) }}</div>
      </div>
      <dl v-if="!remove && !props.relation">
        <dt>属性</dt>
        <dd>{{ entity.properties.map((p) => p.name).join('、') || '无' }}</dd>
        <dt>时序数据</dt>
        <dd>{{ policies[entity.capabilities.timeseries_signal] }}</dd>
        <dt>连接状态</dt>
        <dd>{{ policies[entity.capabilities.connection_status] }}</dd>
      </dl>
      <p
        v-if="!props.relation && !remove && entity.capabilities.timeseries_signal === 'required'"
        class="hint"
      >
        已有实例缺少时序能力时会补齐为无单位数值测点。
      </p>
      <p v-if="props.relation && !remove">
        {{ relation.directed ? '有向' : '无向' }} · 反向名称 {{ relation.inverse_name || '未设置' }}
      </p>
    </template>
    <template v-else-if="remove">
      <h2>{{ label.name }}</h2>
      <div v-if="uses || refs.length" class="warning">类型仍被引用，请先处理以下引用后再删除。</div>
      <p v-else class="hint">此类型暂无引用，删除前将由后端再次校验。</p>
      <p v-for="text in refs">{{ text }}</p>
      <p v-for="n in instances" :key="n.node_id">{{ index.label(n.node_id, true) }}</p>
      <p v-for="e in edges" :key="e.relation_id">
        {{ index.nodes.get(e.source_id)?.name }} {{ relation.directed ? '→' : '—' }}
        {{ index.nodes.get(e.target_id)?.name }}
      </p>
    </template>
    <template v-else>
      <label>类型名称<input required v-model.trim="label.name" maxlength="120" /></label>
      <label
        >类型标识<input
          v-model.trim="identifier"
          required
          :disabled="!create"
          pattern="[a-zA-Z][a-zA-Z0-9_\-]{0,63}"
          title="英文字母开头，仅用字母、数字、下划线和短横线，最多 64 位"
      /></label>
      <template v-if="props.relation">
        <div class="fields">
          <label
            >方向性<select v-model="relation.directed">
              <option :value="true">有向</option>
              <option :value="false">无向</option>
            </select></label
          >
          <label
            >反向名称<input v-model.trim="relation.inverse_name" placeholder="例如 承载"
          /></label>
        </div>
        <p class="hint">不勾选表示不限类型。无向关系允许交换两端，反向不可重复建立。</p>
        <fieldset v-for="side in endpoints" :key="side">
          <legend>{{ side === 'source_types' ? '允许的起点类型' : '允许的终点类型' }}</legend>
          <div class="choices">
            <label v-for="t in options" :key="t.id" class="check"
              ><input type="checkbox" :value="t.id" v-model="relation[side]" />{{ t.name }}</label
            >
            <small v-if="!options.length">暂无实体类型</small>
          </div>
        </fieldset>
      </template>
      <template v-else>
        <label>类型描述<input v-model="entity.description" /></label>
        <div class="fields">
          <label
            >时序数据<select v-model="entity.capabilities.timeseries_signal">
              <option v-for="(v, k) in policies" :value="k">{{ v }}</option>
            </select></label
          >
          <label
            >连接状态<select v-model="entity.capabilities.connection_status">
              <option v-for="(v, k) in policies" :value="k">{{ v }}</option>
            </select></label
          >
        </div>
        <label
          >允许的下级类型<select v-model="scope">
            <option value="any">不限</option>
            <option value="leaf">不允许下级</option>
            <option value="limited">指定类型</option>
          </select></label
        >
        <div class="choices" v-if="scope === 'limited'">
          <label v-for="t in options" :key="t.id" class="check"
            ><input type="checkbox" v-model="children" :value="t.id" />{{ t.name }}</label
          >
        </div>
        <div class="bar propbar">
          <h2>属性定义</h2>
          <button type="button" class="text" @click="add"><Plus />添加属性</button>
        </div>
        <p class="hint" v-if="instances.length">
          已有值时锁定类型与单位。新增必填项请先设为可选，补齐实例值后再改为必填。
        </p>
        <div v-for="(p, i) in entity.properties" :key="p.property_id" class="prop-row">
          <div class="fields">
            <label>属性名称<input v-model.trim="p.name" required maxlength="120" /></label>
            <label
              >数据类型<select v-model="p.value_type" :disabled="locked(p)">
                <option v-for="(v, k) in formats" :value="k">{{ v }}</option>
              </select></label
            >
          </div>
          <label v-if="p.value_type === 'number'"
            >单位<input v-model="p.unit" :disabled="locked(p)"
          /></label>
          <label v-if="p.value_type === 'enum'"
            >枚举选项（逗号分隔）<input
              :value="p.choices.join(',')"
              required
              @input="p.choices = ($event.target as HTMLInputElement).value.split(/[,，]/)"
          /></label>
          <div class="ops">
            <label class="check"><input type="checkbox" v-model="p.required" />必填</label>
            <div class="spacer" />
            <button type="button" class="remove" @click="entity.properties.splice(i, 1)">
              <Trash2 />移除属性
            </button>
          </div>
        </div>
      </template>
    </template>
    <template #actions
      ><button
        type="button"
        v-if="review"
        :disabled="pending"
        class="text"
        @click="review = undefined"
      >
        返回修改
      </button></template
    >
  </Panel>
</template>
