<script setup lang="ts">
import { observedAt } from '../../../shared/time.ts'
import MeasurementValue from '../../../shared/components/MeasurementValue.vue'
import { storeToRefs } from 'pinia'
import { useAlarms } from '../../../shared/stores/useAlarms'
import EntityTree from '../../../shared/components/EntityTree.vue'
import { branchPoints } from '../../../shared/entityTree'
import { computed, ref, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  TriangleAlert,
  Activity,
  Clock3,
  LayoutGrid,
  List,
  Plus,
  PanelLeft,
  Search,
} from 'lucide-vue-next'
import { useHealth } from '../../../shared/stores/useHealth'
import { activeRules, pointDisplay } from '../pointDisplay'
import { useTwin } from '../../../shared/stores/useTwin'
import { histories } from '../../../shared/model'
import { isScalar } from '../../../shared/dataSpec'
import { dateTime, clock } from '../../../shared/format'
import type { Alarm } from '../../../shared/alarms'
import { readViews } from '../monitor'
import { useLiveSeries } from '../useLiveSeries'
import LiveChart from '../components/LiveChart.vue'
import SignalInspector from '../components/SignalInspector.vue'
import Panel from '../../../shared/components/Panel.vue'
import NodePanel from '../../../shared/components/NodePanel.vue'
import Trend from '../components/Trend.vue'
import { useAnalysis } from '../useAnalysis'
import History from './History.vue'
const health = useHealth()
const twin = useTwin(),
  route = useRoute(),
  router = useRouter()
const history = computed(() => route.name === 'history')
const index = computed(() => twin.index!),
  data = computed(() => twin.data!)
const nodes = computed(() => [...index.value.nodes.values()])
const points = computed(() =>
  nodes.value.filter((n) => Object.hasOwn(data.value.signals, n.node_id)),
)
const ids = computed(() => points.value.map((p) => p.node_id))
const name = (id: string) => (index.value.rows.has(id) ? index.value.label(id) : id)
const parent = (id: string) => {
  const groupId = index.value.nodes.get(id)?.group_id
  return groupId ? index.value.label(groupId, true) : '未分组'
}
const path = (id: string) => index.value.label(id, true)
const scope = ref(''),
  selected = ref(''),
  table = ref(false),
  search = ref(''),
  mobile = ref(false),
  only = ref(false)
const sample = ref(''),
  expanded = ref(false),
  pin = ref(false),
  curve = ref(''),
  stamp = ref<number>()
const storeKey = 'twincore.views.' + data.value.model_id
function storedViews() {
  try {
    return localStorage.getItem(storeKey)
  } catch {
    return null
  }
}
const views = ref(readViews(storedViews()))
const view = ref(-1),
  edit = ref<number>(),
  title = ref(''),
  members = ref<string[]>([]),
  problem = ref('')
const confirmDelete = ref(false)
const custom = computed(() => views.value[view.value])
const { active, alarmError } = storeToRefs(useAlarms())
const alarms = computed(() => {
  const map = new Map<string, Alarm[]>()
  for (const a of active.value)
    if (a.node_id) map.set(a.node_id, [...(map.get(a.node_id) ?? []), a])
  return map
})
const branches = computed(() => branchPoints(index.value, ids.value))
const historyPanel = ref<InstanceType<typeof History>>()
async function locatePoint(id: string) {
  mobile.value = false
  await nextTick()
  historyPanel.value?.focus(id)
}
const group = computed(() =>
  custom.value
    ? custom.value.ids.filter((id) => ids.value.includes(id))
    : scope.value
      ? (branches.value.get(scope.value) ?? [])
      : ids.value,
)
const alertIds = computed(() => group.value.filter((id) => alarms.value.has(id)))
const shown = computed(() =>
  (only.value ? alertIds : group).value.filter((id) =>
    (path(id) + ' ' + id).toLowerCase().includes(search.value.trim().toLowerCase()),
  ),
)
watch(shown, (list) => {
  if (list.length && !list.includes(selected.value)) choose(list[0])
})
function choose(id: string) {
  selected.value = id
  if (!pin.value) curve.value = id
  stamp.value = undefined
}
function selectGroup(id = '', v = -1) {
  scope.value = id
  view.value = v
  search.value = ''
  only.value = false
  mobile.value = false
  choose(group.value[0] ?? '')
}
function openView(i: number) {
  confirmDelete.value = false
  edit.value = i
  problem.value = ''
  title.value = views.value[i]?.name ?? ''
  members.value = [...(views.value[i]?.ids ?? group.value)].filter((k) => ids.value.includes(k))
}
function saveView(remove = false) {
  const i = edit.value!
  const next = [...views.value]
  if (remove && !confirmDelete.value) {
    confirmDelete.value = true
    return
  }
  if (remove) next.splice(i, 1)
  else {
    if (!title.value.trim() || !members.value.length) {
      problem.value = '请填写名称并选择测点'
      return
    }
    if (next.some((v, k) => k !== i && v.name === title.value.trim())) {
      problem.value = '视图名称已存在'
      return
    }
    next[i] = { name: title.value.trim(), ids: members.value }
  }
  try {
    localStorage.setItem(storeKey, JSON.stringify(next))
  } catch {
    problem.value = '浏览器无法保存视图'
    return
  }
  views.value = next
  edit.value = undefined
  selectGroup('', remove ? -1 : i)
}
watch(
  ids,
  (list) => {
    if (!list.includes(sample.value)) sample.value = ''
    if (!branches.value.has(scope.value)) scope.value = ''
    if (!group.value.includes(selected.value)) choose(group.value[0] ?? '')
    if (!list.includes(curve.value)) {
      pin.value = false
      curve.value = selected.value
    }
  },
  { immediate: true },
)
watch(
  () => route.query.id,
  (id) => {
    if (!history.value && typeof id === 'string') selectGroup(branches.value.has(id) ? id : '')
  },
  { immediate: true },
)
watch(
  history,
  (h) => {
    mobile.value = false
    expanded.value = false
  },
  { immediate: true },
)
const scalar = computed(() => ids.value.filter((k) => isScalar(data.value.signals[k])))
const {
  state: analysis,
  generation,
  compare,
  snapshot,
  ready,
  problem: analysisError,
  analyze,
  reset,
} = useAnalysis(data.value.model_id, scalar, selected)
const current = computed(() => index.value.nodes.get(selected.value))
const signal = computed(() => data.value.signals[selected.value])
const reading = computed(() => twin.readings.get(selected.value))
const { now, spark, series, loadError } = useLiveSeries(curve, history, group)
function setCurve(id: string) {
  curve.value = id
  pin.value = false
  stamp.value = undefined
  expanded.value = false
}
function show(id: string) {
  if (!scalar.value.includes(id)) return
  curve.value = id
  pin.value = false
  expanded.value = true
}
const inspector = ref<InstanceType<typeof SignalInspector>>()
const rulesByPoint = computed(
  () => new Map([...alarms.value].map(([id, items]) => [id, activeRules(items, data.value.rules)])),
)
const displays = computed(
  () =>
    new Map(
      shown.value.map((id) => [
        id,
        pointDisplay(
          twin.readings.get(id)?.quality,
          data.value.signals[id].value_type === 'waveform',
          rulesByPoint.value.get(id) ?? [],
        ),
      ]),
    ),
)
const state = (id: string) => displays.value.get(id)!
async function inspectRules(id: string) {
  choose(id)
  await nextTick()
  inspector.value?.focusRules()
}
</script>
<template>
  <main class="monitor">
    <div v-if="mobile" class="shade" @click="mobile = false" />
    <EntityTree
      :key="history ? 'history-' + generation : 'live'"
      :class="{ visible: mobile }"
      :index="index"
      :signals="data.signals"
      :focus="history ? analysis.selected : scope"
      :candidates="history ? scalar : ids"
      :compare="history"
      v-model:checked="compare"
      @pick="selectGroup"
      @locate="locatePoint"
    >
      <template #header>
        <strong>{{ history ? '对比测点' : '监控范围' }}</strong>
        <button class="text" @click="history ? (compare = []) : selectGroup()">
          {{ history ? '清空' : '全部测点' }}
        </button>
      </template>
      <template v-if="!history">
        <h3>自定义视图</h3>
        <button
          class="type-choice"
          v-for="(v, i) in views"
          :key="i"
          :class="{ picked: i === view }"
          @click="selectGroup('', i)"
        >
          <LayoutGrid />{{ v.name
          }}<small>{{ v.ids.filter((id) => ids.includes(id)).length }}</small>
        </button>
      </template>
      <template #footer>
        {{ history ? '已选 ' + compare.length + ' 个测点' : '共 ' + ids.length + ' 个测点' }}
        <button v-if="mobile" class="text" @click="mobile = false">完成</button>
      </template>
    </EntityTree>
    <div class="workspace">
      <div class="tabs">
        <button class="toggle" aria-label="打开监控侧栏" @click="mobile = true">
          <PanelLeft />
        </button>
        <button :class="{ active: !history }" @click="router.push('/live')">
          <Activity />实时监控
        </button>
        <button :class="{ active: history }" @click="router.push('/history')">
          <Clock3 />历史分析
        </button>
      </div>
      <section class="welcome" v-if="!ids.length && !history">
        <Activity />
        <h1>暂无测点</h1>
        <button class="btn primary" @click="router.push('/instances')">前往实例管理</button>
      </section>
      <div v-if="history && analysisError" class="warning">
        {{ analysisError }} <button class="btn" @click="reset">新建分析</button>
      </div>
      <History
        ref="historyPanel"
        v-if="history && ready"
        :key="generation"
        :state="analysis"
        :snapshot="snapshot"
        @live="(id) => router.push({ name: 'live', query: { id } })"
      />
      <div v-if="!history && ids.length" class="monitor-body">
        <div class="pad">
          <div class="lineup">
            <h1>{{ custom?.name || (scope ? name(scope) : '全部测点') }}</h1>
            <b>{{ group.length }} 个测点</b><span class="spacer" />
            <button v-if="custom" class="btn" @click="openView(view)">编辑视图</button>
            <button class="btn primary" @click="openView(views.length)"><Plus />新建视图</button>
          </div>
          <div class="lineup">
            <div class="switcher">
              <button :class="{ on: !only }" @click="only = false">全部 {{ group.length }}</button
              ><button :class="{ on: only }" @click="only = true">
                告警 {{ alertIds.length }}
              </button>
            </div>
            <div class="search">
              <Search /><input placeholder="搜索测点或设备" v-model="search" />
            </div>
            <span class="spacer" />
            <div class="switcher">
              <button :class="{ on: !table }" @click="table = false"><LayoutGrid />卡片</button
              ><button :class="{ on: table }" @click="table = true"><List />列表</button>
            </div>
          </div>
          <div class="warning" v-if="alarmError">{{ alarmError }}</div>
          <div
            v-if="twin.connected && !twin.error && health.waiting.length"
            class="source-notice"
            role="status"
          >
            等待 {{ health.waiting.join('、') }} 首次上报，当前显示已保存的读数。
          </div>
          <p class="empty" v-if="!shown.length">当前范围内没有匹配的测点</p>
          <section v-else-if="table" class="card scroll">
            <table>
              <thead>
                <tr>
                  <th>测点</th>
                  <th>所属组合</th>
                  <th>当前值</th>
                  <th>数据质量</th>
                  <th>规则告警</th>
                  <th>历史保存</th>
                  <th>观测时间</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="id in shown"
                  :key="id"
                  :class="{ highlight: id === selected }"
                  @click="choose(id)"
                  @dblclick="show(id)"
                >
                  <td>
                    <button class="text">{{ index.shortLabel(id) }}</button>
                  </td>
                  <td>{{ parent(id) }}</td>
                  <td>
                    <MeasurementValue :reading="twin.readings.get(id)" :signal="data.signals[id]" />
                  </td>
                  <td>{{ state(id).badge || (twin.readings.has(id) ? '有效' : '未采样') }}</td>
                  <td>
                    <button
                      v-if="state(id).summary"
                      class="rule-summary"
                      @click.stop="inspectRules(id)"
                      @dblclick.stop
                    >
                      <TriangleAlert :size="15" />{{ state(id).summary }}</button
                    ><span v-else>—</span>
                  </td>
                  <td>{{ histories[data.signals[id].history.mode] }}</td>
                  <td>
                    {{ twin.readings.get(id) ? clock(observedAt(twin.readings.get(id)!)) : '—' }}
                  </td>
                </tr>
              </tbody>
            </table>
          </section>
          <div v-else class="gallery">
            <article
              class="card meter-card"
              v-for="id in shown"
              :key="id"
              :class="[{ chosen: selected === id }, state(id).tone]"
              :title="path(id)"
              @click="choose(id)"
              @dblclick="show(id)"
            >
              <div class="meter-heading">
                <button class="meter-name" :aria-pressed="selected === id" @click.stop="choose(id)">
                  {{ index.shortLabel(id) }}
                </button>
                <span v-if="state(id).badge" class="badge">{{ state(id).badge }}</span>
              </div>
              <small class="meter-path">{{ parent(id) }}</small>
              <div class="metric">
                <MeasurementValue :reading="twin.readings.get(id)" :signal="data.signals[id]" />
              </div>
              <small v-if="data.signals[id].value_type === 'array'">选中后查看原始数组</small>
              <Trend
                v-else
                mini
                :rows="spark(id)"
                :start="now - 900"
                :end="now"
                :label="name(id)"
              />
              <button
                v-if="state(id).summary"
                class="rule-summary"
                @click.stop="inspectRules(id)"
                @dblclick.stop
              >
                <TriangleAlert :size="15" />{{ state(id).summary }}
              </button>
              <div class="meter-times" v-if="data.signals[id].value_type !== 'waveform'">
                <template v-if="twin.readings.has(id)">
                  <small v-if="twin.readings.get(id)!.source_at != null">
                    测量 {{ dateTime(twin.readings.get(id)!.source_at!) }}
                  </small>
                  <small
                    v-if="
                      twin.readings.get(id)!.source_at == null ||
                      twin.readings.get(id)!.quality !== 'good'
                    "
                  >
                    采集 {{ dateTime(twin.readings.get(id)!.collected_at) }}
                  </small>
                </template>
                <small v-else>等待首次采样</small>
              </div>
            </article>
          </div>
          <div class="lineup">
            <small>单击查看详情 · 双击展开曲线</small><span class="spacer" /><button
              class="text"
              :disabled="!group.some((k) => scalar.includes(k))"
              title="仅分析标量测点，跳过波形目录和数组"
              @click="analyze(group)"
            >
              分析整个范围
            </button>
          </div>
          <LiveChart
            v-if="curve && scalar.includes(curve)"
            v-model:pin="pin"
            v-model:expanded="expanded"
            v-model:stamp="stamp"
            :signal="data.signals[curve]"
            :label="name(curve)"
            :series="series"
            :now="now"
            :load-error="loadError"
            @close="setCurve('')"
          />
        </div>
        <SignalInspector
          v-if="current && signal"
          :current="current"
          :parent-name="parent(selected)"
          :reading="reading"
          :signal="signal"
          ref="inspector"
          :rules="rulesByPoint.get(selected) ?? []"
          @sample="sample = selected"
          @curve="setCurve(selected)"
          @analyze="analyze([selected])"
        />
      </div>
    </div>
    <NodePanel
      v-if="sample && index.nodes.has(sample)"
      mode="sample"
      :focus="index.nodes.get(sample)"
      @close="sample = ''"
      @done="sample = ''"
    />
    <Panel
      v-if="edit !== undefined"
      title="自定义视图"
      action="保存视图"
      :error="problem"
      @close="edit = undefined"
      @submit="saveView()"
    >
      <label>视图名称<input v-model="title" required maxlength="60" /></label>
      <p class="hint">仅保存在本浏览器，按模型区分。</p>
      <label v-for="id in ids" :key="id" class="compare-row"
        ><input type="checkbox" v-model="members" :value="id" />{{ path(id) }}</label
      >
      <template #actions
        ><button v-if="views[edit]" class="remove" type="button" @click="saveView(true)">
          {{ confirmDelete ? '确认删除视图' : '删除视图' }}
        </button></template
      >
    </Panel>
  </main>
</template>
