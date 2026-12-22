<script setup lang="ts">
import TechnicalInfo from '../../../shared/components/TechnicalInfo.vue'
import MeasurementValue from '../../../shared/components/MeasurementValue.vue'
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Search, Plus } from 'lucide-vue-next'
import { useTwin } from '../../../shared/stores/useTwin'
import { useAlarms } from '../../../shared/stores/useAlarms'
import { trial } from '../alerts'
import { condition, operations } from '../../../shared/alarms'
import { kinds } from '../../../shared/format'
import type { Rule } from '../../../shared/model'
import { request } from '../../../shared/api/api'
import Panel from '../../../shared/components/Panel.vue'
import { useHealth } from '../../../shared/stores/useHealth'
const health = useHealth()
const props = defineProps<{ ids: string[] }>()
const emit = defineEmits<{ reset: [] }>()
const twin = useTwin(),
  alarms = useAlarms(),
  router = useRouter(),
  route = useRoute()
const picked = ref(String(route.query.rule ?? '')),
  query = ref(''),
  enabled = ref('')
const path = (id: string) => {
  const n = twin.index!.nodes.get(id)
  return n
    ? twin
        .index!.path(n)
        .map((x) => x.name)
        .join(' / ')
    : id
}

const list = computed(() =>
  Object.values(twin.data!.rules).filter(
    (r) =>
      props.ids.includes(r.node_id) &&
      (!enabled.value || String(r.enabled) === enabled.value) &&
      (r.name + ' ' + path(r.node_id)).toLowerCase().includes(query.value.trim().toLowerCase()),
  ),
)
const current = computed(() => list.value.find((r) => r.rule_id === picked.value) ?? list.value[0])
function observationIssue(id: string) {
  if (!twin.connected || twin.error) return '同步中断'
  return health.sourceState(twin.data!.signals[id].source_id)
}
const formal = computed(() => alarms.active.some((a) => a.rule_id === current.value?.rule_id))
const mode = ref<'new' | 'edit' | 'delete' | 'toggle'>()
const draft = ref<Rule>(),
  original = ref<Rule>(),
  busy = ref(false),
  error = ref('')
const signal = computed(() => draft.value && twin.data!.signals[draft.value.node_id])
const input = ref('')
function init() {
  if (!draft.value || !signal.value) return
  const type = signal.value.value_type
  draft.value.operator = type === 'number' ? 'gt' : 'eq'
  input.value = type === 'boolean' ? 'true' : ''
}
function open(action: NonNullable<typeof mode.value>) {
  error.value = ''
  original.value = action === 'new' ? undefined : current.value
  draft.value = original.value
    ? { ...original.value }
    : {
        rule_id: 'rule_' + crypto.randomUUID(),
        name: '',
        node_id: props.ids[0],
        threshold: 0,
        operator: 'gt',
        enabled: true,
      }
  if (original.value) input.value = String(original.value.threshold)
  else init()
  if (action === 'toggle') draft.value.enabled = !draft.value.enabled
  mode.value = action
}
const title = computed(() =>
  mode.value === 'new'
    ? '新建规则'
    : mode.value === 'edit'
      ? '编辑规则'
      : mode.value === 'delete'
        ? '删除规则'
        : draft.value?.enabled
          ? '启用规则'
          : '停用规则',
)
const stale = computed(
  () =>
    !!draft.value &&
    (!signal.value ||
      JSON.stringify(original.value) !== JSON.stringify(twin.data!.rules[draft.value.rule_id])),
)
function reset() {
  query.value = ''
  enabled.value = ''
  emit('reset')
}
async function save() {
  const r = draft.value
  if (!r || busy.value || !signal.value || stale.value) return
  if (mode.value === 'new' || mode.value === 'edit') {
    r.name = r.name.trim()
    if (!r.name || !input.value.trim()) {
      error.value = '请填写规则名称和阈值'
      return
    }
    const type = signal.value.value_type
    r.threshold =
      type === 'boolean'
        ? input.value === 'true'
        : type === 'number'
          ? Number(input.value)
          : input.value
    if (type === 'number' && !Number.isFinite(r.threshold)) {
      error.value = '请输入有效数值'
      return
    }
  }
  busy.value = true
  try {
    const key = 'rules/' + encodeURIComponent(r.rule_id)
    const fresh = await request<Record<string, Rule>>('rules')
    if (JSON.stringify(fresh[r.rule_id]) !== JSON.stringify(original.value))
      throw Error('规则已变化，请重新打开')
    await twin.mutate(
      twin.data!,
      key,
      mode.value === 'delete' ? 'DELETE' : 'PUT',
      mode.value === 'delete' ? undefined : r,
    )
    picked.value = r.rule_id
    enabled.value = ''
    query.value = ''
    twin.tell(title.value + '成功')
    mode.value = undefined
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <div class="monitor-body">
    <div class="pad">
      <div class="lineup">
        <h1>告警规则</h1>
        <b>{{ list.length }}</b
        ><span class="spacer" /><button
          class="btn primary"
          :disabled="!ids.length"
          @click="open('new')"
        >
          <Plus />新建规则
        </button>
      </div>
      <div class="lineup">
        <div class="search">
          <Search /><input placeholder="搜索规则、设备或测点" v-model="query" />
        </div>
        <select aria-label="启用状态" v-model="enabled">
          <option value="">全部状态</option>
          <option value="true">已启用</option>
          <option value="false">已停用</option></select
        ><button class="text" @click="reset">重置</button>
      </div>
      <section class="card scroll">
        <table>
          <thead>
            <tr>
              <th>规则名称</th>
              <th>测点</th>
              <th>触发条件</th>
              <th>状态</th>
              <th>当前试算</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="r in list"
              :key="r.rule_id"
              :class="{ highlight: r === current }"
              @click="picked = r.rule_id"
            >
              <td>
                <button class="text">{{ r.name }}</button>
              </td>
              <td :title="path(r.node_id)">{{ twin.index!.label(r.node_id) }}</td>
              <td>{{ condition(r) }}</td>
              <td>{{ r.enabled ? '已启用' : '已停用' }}</td>
              <td>{{ observationIssue(r.node_id) || trial(r, twin.readings.get(r.node_id)) }}</td>
            </tr>
          </tbody>
        </table>
        <p class="empty" v-if="!list.length">
          {{ ids.length ? '当前范围内没有匹配的规则。' : '请先在实例管理中创建标量测点。' }}
        </p>
      </section>
      <p class="hint">
        试算仅比较最新有效读数。修改或停用规则会关闭原活动事件，新规则从下一条有效观测开始判断。
      </p>
    </div>
    <aside class="inspection" v-if="current">
      <div class="bar">
        <h2>规则检查器</h2>
        <span class="badge">{{ current.enabled ? '启用' : '停用' }}</span>
      </div>
      <section>
        <h2>{{ current.name }}</h2>
        <TechnicalInfo :key="current.rule_id" :fields="{ '规则 ID': current.rule_id, '测点 ID': current.node_id }" />
        <small>{{ path(current.node_id) }}</small>
        <dl>
          <dt>触发条件</dt>
          <dd>{{ condition(current) }}</dd>
          <dt>最新读数</dt>
          <dd>
            <MeasurementValue
              :reading="twin.readings.get(current.node_id)"
              :signal="twin.data!.signals[current.node_id]"
              expandable
            />
          </dd>
          <dt>当前试算</dt>
          <dd>
            {{
              observationIssue(current.node_id) ||
              trial(current, twin.readings.get(current.node_id))
            }}
          </dd>
          <dt>正式告警</dt>
          <dd>
            {{
              alarms.alarmError
                ? '读取失败'
                : formal
                  ? '活动'
                  : observationIssue(current.node_id) || health.uncertain(current.node_id)
                    ? '判定未知'
                    : '无活动事件'
            }}
          </dd>
        </dl>
        <button class="btn primary" @click="open('edit')">编辑规则</button>
        <button class="btn" @click="open('toggle')">
          {{ current.enabled ? '停用规则' : '启用规则' }}
        </button>
        <button class="btn remove" @click="open('delete')">删除规则</button>
      </section>
      <section>
        <button
          class="text"
          @click="router.push({ name: 'alerts', query: { rule: current.rule_id } })"
        >
          查看告警记录</button
        ><button
          class="text"
          @click="router.push({ name: 'live', query: { id: current.node_id } })"
        >
          实时监控
        </button>
      </section>
    </aside>
    <Panel
      v-if="mode && draft"
      :title="title"
      :action="mode === 'delete' ? '确认删除' : mode === 'toggle' ? '确认操作' : '保存规则'"
      :busy="busy || twin.busy"
      :disabled="stale"
      :danger="mode === 'delete'"
      :error="stale ? '测点或规则已变化，请关闭后重新打开。' : error"
      @close="mode = undefined"
      @submit="save"
    >
      <template v-if="mode === 'new' || mode === 'edit'">
        <label>规则名称<input v-model="draft.name" required maxlength="120" /></label>
        <label
          >监测对象<select v-model="draft.node_id" :disabled="!!original" @change="init">
            <option v-for="id in ids" :value="id" :key="id">
              {{ twin.index!.label(id, true) }}
            </option>
          </select></label
        >
        <p class="hint" v-if="signal">
          {{ kinds[signal.value_type] }} · 最新读数
          <MeasurementValue :reading="twin.readings.get(draft.node_id)" :signal="signal" />
        </p>
        <label
          >比较方式<select v-model="draft.operator">
            <option
              v-for="(label, k) in operations"
              :value="k"
              :disabled="signal?.value_type !== 'number' && k !== 'eq' && k !== 'ne'"
            >
              {{ label }}
            </option>
          </select></label
        >
        <label
          >阈值<select v-if="signal?.value_type === 'boolean'" v-model="input">
            <option value="true">真</option>
            <option value="false">假</option>
          </select>
          <input
            v-else
            :value="input"
            @input="input = ($event.target as HTMLInputElement).value"
            :type="signal?.value_type === 'number' ? 'number' : 'text'"
            step="any"
            required
        /></label>
        <label class="check"><input type="checkbox" v-model="draft.enabled" />启用规则</label>
      </template>
      <template v-else
        ><h2>{{ draft.name }}</h2>
        <p>{{ path(draft.node_id) }} · {{ condition(draft) }}</p></template
      >
      <p class="hint">
        {{
          mode === 'delete'
            ? '删除后保留历史告警及首次触发快照。'
            : '启用的规则从下一次有效观测开始判断。'
        }}{{ original?.enabled ? '变更或删除会关闭此规则的活动告警。' : '' }}
      </p>
    </Panel>
  </div>
</template>
