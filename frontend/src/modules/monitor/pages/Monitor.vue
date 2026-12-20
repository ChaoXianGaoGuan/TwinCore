<script setup lang="ts">
import { storeToRefs } from 'pinia'
import { useAlarms } from '../../alarms/useAlarms'
import { computed, ref, shallowRef, watch, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Activity,
  Clock3,
  LayoutGrid,
  List,
  Plus,
  PanelLeft,
  Search,
  Pin,
  Maximize2,
  X,
  ChevronRight,
} from 'lucide-vue-next'
import { useTwin } from '../../../shared/stores/useTwin'
import { request } from '../../../shared/api/api'
import { histories, type Reading } from '../../../shared/model'
import {
  readViews,
  dateTime,
  clock,
  atTime,
  kinds,
  value,
  qualities,
  type Page,
  type Alarm,
} from '../monitor'
import Panel from '../../../shared/components/Panel.vue'
import NodePanel from '../../model/components/NodePanel.vue'
import Trend from '../components/Trend.vue'
import History from './History.vue'
const twin = useTwin(),
  route = useRoute(),
  router = useRouter()
const history = computed(() => route.name === 'history')
const archived = computed(() =>
  history.value && route.query.event && typeof route.query.id === 'string' ? route.query.id : null,
)
const index = computed(() => twin.index!),
  data = computed(() => twin.data!)
const nodes = computed(() => [...index.value.nodes.values()])
const points = computed(() => nodes.value.filter((n) => Object.hasOwn(data.value.signals, n.node_id)))
const ids = computed(() => points.value.map((p) => p.node_id))
const name = (id: string) => index.value.nodes.get(id)?.name ?? id
const parent = (id: string) => name(index.value.nodes.get(id)?.parent_id ?? '根实例')
const path = (id: string) =>
  index.value
    .path(index.value.nodes.get(id)!)
    .map((n) => n.name)
    .join(' / ')
const scope = ref(''),
  selected = ref(''),
  table = ref(false),
  search = ref(''),
  filter = ref(''),
  mobile = ref(false),
  only = ref(false)
const compare = ref<string[]>([]),
  sample = ref(''),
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
  for (const a of active.value) if (a.node_id) map.set(a.node_id, [...(map.get(a.node_id) ?? []), a])
  return map
})
const branches = computed(() => {
  const result = new Map<string, string[]>()
  for (const p of points.value)
    for (const n of index.value.path(p)) {
      let a = result.get(n.node_id)
      if (!a) {
        a = []
        result.set(n.node_id, a)
      }
      a.push(p.node_id)
    }
  return result
})
const tree = computed(() => {
  const stack = [...(index.value.children.get(null) ?? [])].reverse(),
    out = []
  while (stack.length) {
    const n = stack.pop()!
    if (!branches.value.has(n.node_id)) continue
    if (n.name.includes(filter.value)) out.push({ id: n.node_id, depth: index.value.path(n).length - 1 })
    stack.push(...[...(index.value.children.get(n.node_id) ?? [])].reverse())
  }
  return out
})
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
    if (compare.value.some((id) => id !== archived.value && !list.includes(id)))
      compare.value = compare.value.filter((id) => id === archived.value || list.includes(id))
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
    filter.value = ''
    mobile.value = false
    expanded.value = false
    if (h && !compare.value.length && selected.value) compare.value = [selected.value]
  },
  { immediate: true },
)
const analysisKey = ref(0)

watch(
  () => route.query.event,
  (event) => {
    if (!event) {
      analysisKey.value++
      compare.value = compare.value.filter((id) => ids.value.includes(id))
      return
    }
    const key = route.query.id
    if (history.value && typeof event === 'string' && typeof key === 'string' && key) {
      compare.value = [key]
      analysisKey.value++
    }
  },
  { immediate: true },
)
function analyze(list: string[]) {
  analysisKey.value++
  compare.value = [...list]
  router.push('/history')
}
const current = computed(() => index.value.nodes.get(selected.value))
const signal = computed(() => data.value.signals[selected.value])
const reading = computed(() => twin.readings.get(selected.value))
const now = ref(Date.now() / 1000)
const timer = setInterval(() => {
  if (!history.value) now.value = Date.now() / 1000
}, 3000)
onUnmounted(() => clearInterval(timer))
// 实时缓冲独立于历史策略。仅缓存本次页面收到的实际观测。
const live = shallowRef(new Map<string, Reading[]>())
watch(
  () => twin.readings,
  (readings) => {
    const next = new Map(live.value)
    for (const id of next.keys()) if (!readings.has(id)) next.delete(id)
    for (const [id, r] of readings) {
      const last = next.get(id) ?? []
      if (
        last.at(-1)?.collected_at === r.collected_at &&
        last.at(-1)?.value === r.value &&
        last.at(-1)?.quality === r.quality
      )
        continue
      next.set(id, [...last.filter((v) => v.collected_at >= Date.now() / 1000 - 900), r].slice(-1000))
    }
    live.value = next
    now.value = Date.now() / 1000
  },
  { immediate: true },
)
const saved = shallowRef<Reading[]>([]),
  loadError = ref('')
watch(
  [curve, history, data],
  async ([id, h], _, clean) => {
    let stale = false
    clean(() => (stale = true))
    saved.value = []
    loadError.value = ''
    if (!id || h) return
    try {
      const res = await request<Page<Reading>>(
        'signals/' +
          encodeURIComponent(id) +
          '/history/range?start=' +
          (now.value - 900) +
          '&end=' +
          (now.value + 1),
      )
      if (!stale) {
        saved.value = res.items
        if (res.truncated) loadError.value = '历史仅显示最近 10000 条'
      }
    } catch {
      if (!stale) loadError.value = '历史读取失败，仅显示实时观测'
    }
  },
  { immediate: true },
)
const recent = (id: string) =>
  (live.value.get(id) ?? []).filter(
    (r) => r.collected_at >= now.value - 900 && r.collected_at <= now.value,
  )
// 卡片仅预取少量近期历史，避免一次展示大模型时逐点拉取整段曲线。
const previews = shallowRef(new Map<string, Reading[]>())
watch(
  [group, history],
  async ([keys, h], _, clean) => {
    let cancelled = false
    clean(() => (cancelled = true))
    if (h) return
    const jobs = keys.slice(0, 12)
    const result = new Map<string, Reading[]>()
    async function work() {
      while (jobs.length && !cancelled) {
        const key = jobs.shift()!
        try {
          const samples = await request<Reading[]>(
            'signals/' + encodeURIComponent(key) + '/history?limit=120',
          )
          result.set(key, samples)
        } catch {
          /* 缩略图失败时仍可查看实时值和主图。 */
        }
      }
    }
    await Promise.all([work(), work()])
    if (!cancelled) previews.value = result
  },
  { immediate: true },
)
function spark(id: string) {
  const current = recent(id)
  const previous = (previews.value.get(id) ?? []).filter(
    (r) => r.collected_at >= now.value - 900 && r.collected_at < (current[0]?.collected_at ?? now.value),
  )
  return [...previous, ...current].sort((a, b) => a.collected_at - b.collected_at)
}
const series = computed(() => {
  const rows = saved.value.filter(
    (r) => r.collected_at >= now.value - 900 && r.collected_at <= now.value,
  )
  const seen = new Set(rows.map((r) => JSON.stringify([r.collected_at, r.value, r.quality])))
  return rows
    .concat(
      recent(curve.value).filter((r) => !seen.has(JSON.stringify([r.collected_at, r.value, r.quality]))),
    )
    .sort((a, b) => a.collected_at - b.collected_at)
})
watch(history, () => (now.value = Date.now() / 1000))
function setCurve(id: string) {
  curve.value = id
  pin.value = false
  stamp.value = undefined
  expanded.value = false
}
function show(id: string) {
  curve.value = id
  pin.value = false
  expanded.value = true
}
function state(id: string) {
  const r = twin.readings.get(id)
  return alarmError.value
    ? '告警未知'
    : alarms.value.has(id)
      ? '活动告警'
      : !r
        ? '未采样'
        : r.quality === 'good'
          ? '正常'
          : qualities[r.quality]
}
</script>
<template>
  <main class="monitor">
    <div v-if="mobile" class="shade" @click="mobile = false" />
    <aside class="tree" :class="{ visible: mobile }">
      <div class="bar">
        <strong>{{ history ? '对比测点' : '监控范围' }}</strong
        ><button class="text" @click="history ? (compare = []) : selectGroup()">
          {{ history ? '清空' : '全部测点' }}
        </button>
      </div>
      <div class="search"><Search /><input v-model="filter" placeholder="搜索实体或测点" /></div>
      <nav>
        <template v-if="history"
          ><label
            class="compare-row"
            v-for="id in ids.filter((i) => path(i).includes(filter))"
            :key="id"
            :title="path(id) + ' · ' + id"
            ><input type="checkbox" v-model="compare" :value="id" /><span
              >{{ name(id) }}<small>{{ parent(id) }}</small></span
            ></label
          ></template
        >
        <template v-else>
          <h3>按实体浏览</h3>
          <button
            class="type-choice"
            v-for="n in tree"
            :key="n.id"
            :style="{ paddingLeft: 8 + 12 * n.depth + 'px' }"
            :class="{ picked: n.id === scope }"
            :title="path(n.id)"
            @click="selectGroup(n.id)"
          >
            <Activity v-if="ids.includes(n.id)" /><ChevronRight v-else />{{ name(n.id)
            }}<small>{{ branches.get(n.id)?.length }}</small>
          </button>
          <h3>自定义视图</h3>
          <button
            class="type-choice"
            v-for="(v, i) in views"
            :key="i"
            :class="{ picked: i === view }"
            @click="selectGroup('', i)"
          >
            <LayoutGrid />{{ v.name }}<small>{{ v.ids.filter((id) => ids.includes(id)).length }}</small>
          </button>
        </template>
      </nav>
      <div class="tree-foot">
        {{ history ? '已选 ' + compare.length + ' 个测点' : '共 ' + ids.length + ' 个测点'
        }}<button v-if="mobile" class="text" @click="mobile = false">完成</button>
      </div>
    </aside>
    <div class="workspace">
      <div class="tabs">
        <button class="toggle" aria-label="打开监控侧栏" @click="mobile = true"><PanelLeft /></button>
        <button :class="{ active: !history }" @click="router.push('/live')"><Activity />实时监控</button>
        <button :class="{ active: history }" @click="router.push('/history')"><Clock3 />历史分析</button>
      </div>
      <section class="welcome" v-if="!ids.length && !archived">
        <Activity />
        <h1>暂无测点</h1>
        <button class="btn primary" @click="router.push('/instances')">前往实例管理</button>
      </section>
      <History
        v-show="history"
        v-if="(ids.length || archived) && (history || compare.length)"
        :key="analysisKey"
        :visible="history"
        :ids="compare"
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
              ><button :class="{ on: only }" @click="only = true">告警 {{ alertIds.length }}</button>
            </div>
            <div class="search"><Search /><input placeholder="搜索测点或设备" v-model="search" /></div>
            <span class="spacer" />
            <div class="switcher">
              <button :class="{ on: !table }" @click="table = false"><LayoutGrid />卡片</button
              ><button :class="{ on: table }" @click="table = true"><List />列表</button>
            </div>
          </div>
          <div class="warning" v-if="alarmError">{{ alarmError }}</div>
          <div class="warning" v-if="!twin.connected || twin.error">同步已中断，显示上次读数。</div>
          <p class="empty" v-if="!shown.length">当前范围内没有匹配的测点</p>
          <section v-else-if="table" class="card scroll">
            <table>
              <thead>
                <tr>
                  <th>测点</th>
                  <th>所属实体</th>
                  <th>当前值</th>
                  <th>状态</th>
                  <th>历史保存</th>
                  <th>采集时间</th>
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
                    <button class="text">{{ name(id) }}</button>
                  </td>
                  <td>{{ parent(id) }}</td>
                  <td>{{ value(twin.readings.get(id)) }} {{ data.signals[id].unit }}</td>
                  <td>{{ state(id) }}</td>
                  <td>{{ histories[data.signals[id].history.mode] }}</td>
                  <td>{{ twin.readings.get(id) ? clock(twin.readings.get(id)!.collected_at) : '—' }}</td>
                </tr>
              </tbody>
            </table>
          </section>
          <div v-else class="gallery">
            <button
              class="card meter-card"
              v-for="id in shown"
              :key="id"
              :class="{ chosen: selected === id, hot: alarms.has(id) }"
              @click="choose(id)"
              @dblclick="show(id)"
              :title="path(id) + ' · ' + id"
            >
              <div class="lineup">
                <strong>{{ name(id) }}</strong
                ><span class="spacer" /><span class="badge">{{ state(id) }}</span>
              </div>
              <small>{{ parent(id) }}</small>
              <div class="metric">
                {{ value(twin.readings.get(id)) }} <small>{{ data.signals[id].unit }}</small>
              </div>
              <Trend mini :rows="spark(id)" :start="now - 900" :end="now" :label="name(id)" />
              <small>{{
                twin.readings.get(id) ? dateTime(twin.readings.get(id)!.collected_at) : '等待首次采样'
              }}</small>
            </button>
          </div>
          <div class="lineup">
            <small>单击查看详情 · 双击展开曲线</small><span class="spacer" /><button
              class="text"
              :disabled="!group.length"
              @click="analyze(group)"
            >
              分析整个范围
            </button>
          </div>
          <section v-if="curve && data.signals[curve]" class="card chartbox" :class="{ expanded }">
            <div class="bar">
              <h2>{{ name(curve) }} · 最近 15 分钟</h2>
              <button class="text" @click="pin = !pin"><Pin />{{ pin ? '已固定' : '固定' }}</button
              ><button class="text" @click="expanded = !expanded">
                <Maximize2 />{{ expanded ? '还原' : '展开' }}</button
              ><button aria-label="关闭曲线" @click="setCurve('')">
                <X />
              </button>
            </div>
            <div class="inset">
              <Trend
                :rows="series"
                :start="now - 900"
                :end="now"
                :label="name(curve)"
                :stamp="stamp"
                @locate="stamp = $event"
              />
              <small
                >{{ loadError || '历史记录与本页实时观测' }} · {{ series.length }} 条
                {{ stamp ? clock(stamp) + ' ' + value(atTime(series, stamp)) : '' }}</small
              >
            </div>
          </section>
        </div>
        <aside class="inspection" v-if="current && signal">
          <div class="bar"><h2>测点检查器</h2></div>
          <section>
            <h2>{{ current.name }}</h2>
            <small>{{ parent(selected) }}</small>
            <div class="metric">
              {{ value(reading) }} <small>{{ signal.unit }}</small>
            </div>
            <div v-if="signal.value_type === 'waveform'" class="hint">波形仅支持目录发现</div>
            <div class="warning" v-if="data.source_errors[signal.source_id]">
              {{ data.source_errors[signal.source_id] }}
            </div>
            <div v-for="a in alarms.get(selected)" :key="a.id" class="warning">
              {{ a.message }} · {{ a.acknowledged ? '已确认' : '待确认' }}
            </div>
          </section>
          <section>
            <dl>
              <dt>数据类型</dt>
              <dd>{{ kinds[signal.value_type] }}</dd>
              <dt>采样来源</dt>
              <dd>{{ signal.source_id === 'manual' ? '手工录入' : signal.source_id }}</dd>
              <dt>数据质量</dt>
              <dd>{{ reading ? qualities[reading.quality] : '—' }}</dd>
              <dt>采集时间</dt>
              <dd>{{ reading ? dateTime(reading.collected_at) : '—' }}</dd>
              <dt>历史保存</dt>
              <dd>{{ histories[signal.history.mode] }}</dd>
            </dl>
            <button
              v-if="signal.source_id === 'manual' && signal.value_type !== 'waveform'"
              class="btn primary"
              @click="sample = selected"
            >
              录入观测值
            </button>
            <button class="btn" @click="setCurve(selected)">查看实时曲线</button>
            <button class="btn" @click="analyze([selected])">分析当前测点</button>
            <button class="text" @click="router.push({ name: 'instances', query: { id: selected } })">
              查看实例
            </button>
            <button class="text" @click="router.push({ name: 'rules', query: { node: selected } })">
              告警规则
            </button>
            <button class="text" @click="router.push({ name: 'alerts', query: { node: selected } })">
              告警记录
            </button>
          </section>
        </aside>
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
